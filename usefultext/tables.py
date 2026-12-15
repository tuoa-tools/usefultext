"""Tables in born-digital PDF pages, read from the PDF's own text.

A PDF exported from a spreadsheet holds the exact characters and where each one
sits, so nothing here uses OCR. Two ways of finding the cells:

- "lines": the page draws a grid. The drawn lines are the cell edges
  (PyMuPDF's finder supplies the grid; the words are put into it here).
- "space": no usable grid. Columns are the strips of white space that run down
  a block of rows; the text between two strips is a cell.

The rule throughout is that nothing is lost and nothing is added. Every word
inside a table belongs to exactly one cell, a blank cell stays a blank cell,
no row is assumed to be a heading, and whatever the geometry leaves in doubt
is named in `Table.doubts` rather than settled silently.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from itertools import pairwise
from statistics import median

from .redactions import REDACTED, black_bars, hidden, on_dark, overlap

# Names for Table.doubts.
CROSSING = "text crosses a cell edge"
CROWDED = "a cell may hold two columns"
LOOSE = "wrapped line or new row unclear"
SPANNING = "text spans columns"
EMPTY_COLUMN = "a column is blank in every row"

MIN_ROWS = 2
CELL_GAP = 0.35  # × font size: a wider gap between words starts a new cell. A space is 0.23–0.28;
# a right-aligned number beside left-aligned text can be as close as 0.4
WRAP_PITCH = 1.5  # × line height: lines closer than this may be one wrapped cell

Box = tuple[float, float, float, float]


@dataclass
class Word:
    x0: float
    y0: float
    x1: float
    y1: float
    text: str

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2

    @property
    def height(self) -> float:
        return self.y1 - self.y0


@dataclass
class Table:
    rows: list[list[str]]
    bbox: Box
    method: str  # "lines" | "space"
    edges: list[float]  # left edge of each column, to match a table over a page break
    # Positions that are not cells → the merged cell over them (None: a hole in the
    # grid). Their text in `rows` is "", but they are not blank cells.
    merged: dict[tuple[int, int], tuple[int, int] | None] = field(default_factory=dict)
    doubts: set[str] = field(default_factory=set)
    row_tops: list[float] = field(default_factory=list)

    def row_box(self, r: int) -> Box:
        """Where a row is on the page."""
        x0, y0, x1, y1 = self.bbox
        if not self.row_tops:
            return self.bbox
        last = r + 1 >= len(self.row_tops)
        return (x0, self.row_tops[r], x1, y1 if last else self.row_tops[r + 1])

    @property
    def n_columns(self) -> int:
        return len(self.rows[0]) if self.rows else 0


# --------------------------------------------------------------------------- #
# Getting the page the right way up
# --------------------------------------------------------------------------- #
def _turn(direction: tuple[float, float]) -> int:
    """Degrees clockwise that make text running in `direction` read left to right."""
    dx, dy = direction
    if abs(dx) >= abs(dy):
        return 0 if dx >= 0 else 180
    return 90 if dy < 0 else 270


def text_turns(page) -> Counter:
    """Characters on the page by the turn their line needs, /Rotate ignored."""
    turns: Counter = Counter()
    for block in page.get_text("dict", flags=0)["blocks"]:
        for line in block.get("lines", []):
            n = sum(len(s["text"].replace(" ", "")) for s in line["spans"])
            if n:
                turns[_turn(line["dir"])] += n
    return turns


def upright(page):
    """The page with most of its text reading left to right.

    /Rotate is cleared (it only says how a viewer shows the page, and would
    swap rows and columns); a page whose text itself runs sideways is redrawn
    turned. The open document is changed in memory only, never saved."""
    import pymupdf

    if page.rotation:
        page.set_rotation(0)
    turns = text_turns(page)
    turn = turns.most_common(1)[0][0] if turns else 0
    if not turn:
        return page
    w, h = page.rect.width, page.rect.height
    if turn in (90, 270):
        w, h = h, w
    out = pymupdf.open()
    new = out.new_page(width=w, height=h)
    new.show_pdf_page(new.rect, page.parent, page.number, rotate=-turn)
    return new


def font_size_ratio(page) -> float:
    """Font size ÷ the height of its text box, which varies from font to font."""
    ratios: list[float] = []
    for block in page.get_text("dict", flags=0)["blocks"]:
        for line in block.get("lines", []):
            for s in line["spans"]:
                height = s["bbox"][3] - s["bbox"][1]
                if s["text"].strip() and height > 0:
                    ratios.append(s["size"] / height)
    return min(median(ratios), 1.0) if ratios else 0.8


RENDER_SCALE = 150 / 72  # pixels per point of the picture words are checked against


@dataclass
class TextPage:
    """A page the right way up, and what can be seen on it."""

    page: object
    words: list[Word]  # visible ones only
    bars: list[Box]  # black bars: redactions
    hidden: int = 0  # words in the file that are covered up or invisible
    image: object = None  # PIL image of it, upright, when asked for


def open_page(page, image_scale: float = 0.0) -> TextPage:
    """The page upright with its visible words. The picture is taken before a
    sideways page is redrawn, because redrawing leaves out annotations, and a
    black box can be one. With `image_scale` (pixels per point), also return a
    colour picture of the page."""
    import numpy as np
    import pymupdf

    page.set_rotation(0)
    turns = text_turns(page)
    turn = turns.most_common(1)[0][0] if turns else 0
    zoom = pymupdf.Matrix(RENDER_SCALE, RENDER_SCALE)
    pix = page.get_pixmap(matrix=zoom, colorspace=pymupdf.csGRAY, alpha=False)
    gray = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, : pix.width]
    gray = np.ascontiguousarray(np.rot90(gray, -turn // 90))
    image = None
    if image_scale:
        from PIL import Image

        pix = page.get_pixmap(matrix=pymupdf.Matrix(image_scale, image_scale), alpha=False)
        image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        if turn:
            image = image.rotate(-turn, expand=True)
    page = upright(page)
    every = [Word(*w[:5]) for w in page.get_text("words") if w[4].strip()]
    words = [w for w in every if not hidden(gray, RENDER_SCALE, (w.x0, w.y0, w.x1, w.y1))]
    bars = visible_bars(gray, RENDER_SCALE, words)
    return TextPage(page, words, bars, len(every) - len(words), image)


def visible_bars(gray, scale: float, words: list[Word]) -> list[Box]:
    """The black bars that are redactions. A dark band with light text on it is
    a heading; the text breaks it into pieces, so a piece beside a light word
    counts as part of the band."""
    light = [w for w in words if on_dark(gray, scale, (w.x0, w.y0, w.x1, w.y1))]

    def needed(bar: Box, w: Word) -> float:
        # A sliver above or below the words only has to touch them.
        return 0.0 if bar[3] - bar[1] < 0.6 * w.height else 0.3 * w.height

    def band(bar: Box) -> bool:
        return any(
            min(w.y1, bar[3]) - max(w.y0, bar[1]) > needed(bar, w)
            and bar[0] - 3 * w.height <= w.x1
            and w.x0 <= bar[2] + 3 * w.height
            for w in light
        )

    return [b for b in black_bars(gray, scale) if not band(b)]


def bar_words(bars: list[Box], height: float) -> list[Word]:
    """Each bar as a word where its first line of text would be."""
    return [Word(x0, y0, x1, min(y1, y0 + height), REDACTED) for x0, y0, x1, y1 in bars]


# --------------------------------------------------------------------------- #
# Shared helpers
# --------------------------------------------------------------------------- #
def _line_height(words: list[Word]) -> float:
    return median(w.height for w in words) or 1.0


def text_rows(words: list[Word], height: float) -> list[list[Word]]:
    """Words grouped into lines of text, top to bottom, each left to right."""
    rows: list[list[Word]] = []
    for w in sorted(words, key=lambda w: w.cy):
        if rows and abs(_row_cy(rows[-1]) - w.cy) < 0.4 * height:
            rows[-1].append(w)
        else:
            rows.append([w])
    for row in rows:
        row.sort(key=lambda w: w.x0)
    return rows


def _row_cy(row: list[Word]) -> float:
    return sum(w.cy for w in row) / len(row)


def _segments(row: list[Word], gap: float, edges: tuple[float, ...] = ()) -> list[Word]:
    """A line's words joined into runs with no wide gap inside them. `gap` is in
    multiples of the words' own height, so a large heading isn't split at its
    spaces. Words either side of one of the `edges` are kept apart however
    close they are."""
    out: list[Word] = []
    for w in row:
        apart = out and any(out[-1].x1 <= e <= w.x0 for e in edges)
        if out and not apart and w.x0 - out[-1].x1 < gap * max(w.height, out[-1].height):
            last = out[-1]
            last.text += " " + w.text
            last.x1, last.y0, last.y1 = max(last.x1, w.x1), min(last.y0, w.y0), max(last.y1, w.y1)
        else:
            out.append(Word(w.x0, w.y0, w.x1, w.y1, w.text))
    return out


def aligned_edges(rows: list[list[Word]]) -> tuple[tuple[float, ...], bool]:
    """Column edges that only alignment gives away: right-aligned figures hard
    up against left-aligned text, closer than a space.

    On at least four lines one word must end, and the next begin, at the same
    two x positions, with no word on any line crossing between them. Words in
    ordinary text can line up too ("Unit 1" over "Unit 2", "12 months" over
    "6 months"), so the left words must differ in where they start and the
    right words in what they say. The second value is True where figures line
    up but those differences are missing: it could be either."""
    pairs: dict[tuple[int, int], list[tuple[Word, Word]]] = {}
    for row in rows:
        for a, b in pairwise(row):
            if 0 < b.x0 - a.x1 < a.height:
                pairs.setdefault((round(a.x1), round(b.x0)), []).append((a, b))
    edges: list[float] = []
    unsure = False
    for found in pairs.values():
        if len(found) < 4:
            continue
        x = (median(a.x1 for a, _ in found) + median(b.x0 for _, b in found)) / 2
        if any(w.x0 < x < w.x1 for row in rows for w in row):
            continue
        starts = [a.x0 for a, _ in found]
        if max(starts) - min(starts) > 1 and len({b.text for _, b in found}) > 1:
            edges.append(x)
        elif all(a.text[-1].isdigit() for a, _ in found):
            unsure = True
    return tuple(edges), unsure


def _joined(words: list[Word]) -> str:
    """A cell's words in reading order, wrapped lines joined with a space."""
    if not words:
        return ""
    return " ".join(w.text for row in text_rows(words, _line_height(words)) for w in row)


# --------------------------------------------------------------------------- #
# Tables with a drawn grid
# --------------------------------------------------------------------------- #
def _grids(page) -> list:
    import pymupdf

    quiet = getattr(pymupdf, "no_recommend_layout", None)
    if quiet:  # it prints an advert for another package on first use
        quiet()
    return page.find_tables(strategy="lines").tables


def lined_tables(
    grids: list[tuple[Box, list[Box]]], words: list[Word], bars: list[Box]
) -> tuple[list[Table], list[Word]]:
    """Tables with a drawn grid, given as (outline, cell boxes), and the words
    outside them, black bars among them."""
    tables: list[Table] = []
    left = list(words)
    bars = list(bars)
    for (x0, y0, x1, y1), cells in grids:
        inside = [w for w in left if x0 <= w.cx <= x1 and y0 <= w.cy <= y1]
        held = [b for b in bars if overlap(b, (x0, y0, x1, y1)) > 0]
        table = fill_grid(cells, inside, (x0, y0, x1, y1), held)
        if table is None:
            continue
        tables.append(table)
        taken = {id(w) for w in inside}
        left = [w for w in left if id(w) not in taken]
        bars = [b for b in bars if b not in held]
    return tables, left + bar_words(bars, _line_height(words) if words else 12.0)


def lay_out(boxes: list[Box], tolerance: float = 3.0) -> tuple[list[list], list, list]:
    """Cell boxes as rows and columns, with the top of each row and the left
    of each column. A position no cell starts at is None: it lies under a
    merged cell (or the grid has a hole there)."""

    def steps(values) -> list[float]:
        out: list[float] = []
        for v in sorted(values):
            if not out or v - out[-1] > tolerance:
                out.append(v)
        return out

    def index(values: list[float], v: float) -> int:
        return min(range(len(values)), key=lambda i: abs(values[i] - v))

    tops, lefts = steps(b[1] for b in boxes), steps(b[0] for b in boxes)
    cells: list[list] = [[None] * len(lefts) for _ in tops]
    for box in boxes:
        cells[index(tops, box[1])][index(lefts, box[0])] = tuple(box)
    return cells, tops, lefts


def without_padding(boxes: list[Box], words: list[Word]) -> list[Box]:
    """The cells with strips of padding taken back into them.

    Word and Excel can draw a shaded cell as several pieces: the part behind
    the text, and a thin strip on each side (or above and below). The finder
    takes each piece for a cell. A strip too thin to hold text, with none in
    it, isn't one: its two edges are made the same edge. If that would squash
    a cell that has text, the cells are left as they were."""
    thin = 0.65 * _line_height(words)

    def empty(box: Box) -> bool:
        return not any(box[0] <= w.cx <= box[2] and box[1] <= w.cy <= box[3] for w in words)

    out = [tuple(box) for box in boxes]
    for lo, hi in ((0, 2), (1, 3)):  # across, then down
        strips = sorted((b[lo], b[hi]) for b in out if b[hi] - b[lo] < thin and empty(b))
        if not strips:
            continue
        groups: list[list[float]] = []
        for a, b in strips:
            if groups and a <= groups[-1][1] + 1:
                groups[-1][1] = max(groups[-1][1], b)
            else:
                groups.append([a, b])
        # The true edge is the one the ordinary cells share; else the middle.
        solid = [v for b in out if b[hi] - b[lo] >= thin for v in (b[lo], b[hi])]
        edges = []
        for a, b in groups:
            near = Counter(round(v, 1) for v in solid if a - 1 <= v <= b + 1)
            top = max(near.values(), default=0)
            best = [v for v, n in near.items() if n == top]
            middle = (a + b) / 2
            edges.append((a, b, min(best, key=lambda v: abs(v - middle), default=middle)))

        def snap(v: float, edges=edges) -> float:
            return next((e for a, b, e in edges if a - 1 <= v <= b + 1), v)

        snapped = []
        for box in out:
            new = list(box)
            new[lo], new[hi] = snap(box[lo]), snap(box[hi])
            if new[hi] - new[lo] > 1:
                snapped.append(tuple(new))
            elif not empty(box):
                return [tuple(b) for b in boxes]
        out = snapped
    return out


def fill_grid(
    boxes: list[Box], words: list[Word], bbox: Box, bars: list[Box] | None = None
) -> Table | None:
    """A table from its cells' boxes and the words inside it; None if the
    boxes are only a frame around text."""
    if not words:
        return None
    cells, tops, lefts = lay_out(without_padding(boxes, words))
    if len(tops) < MIN_ROWS or len(lefts) < 2:
        return None
    placed = [(r, c, box) for r, row in enumerate(cells) for c, box in enumerate(row) if box]
    held: dict[tuple[int, int], list[Word]] = {}
    doubts: set[str] = set()
    for w in words:
        # The cell the word is in; for one that misses them all, the nearest.
        r, c, box = min(placed, key=lambda item: _distance(w, item[2]))
        held.setdefault((r, c), []).append(w)
        if w.x0 < box[0] - 2 or w.x1 > box[2] + 2 or _distance(w, box) > 0:
            doubts.add(CROSSING)  # a spreadsheet lets long text run over the next cell
    height = _line_height(words)
    for bar in bars or []:  # one bar can cover several cells, and each of them is redacted
        for r, c, box in placed:
            if overlap(bar, box) > 0.3 * min(height, box[3] - box[1]) * min(
                bar[2] - bar[0], box[2] - box[0]
            ):
                x0, y0, x1 = max(bar[0], box[0]), max(bar[1], box[1]), min(bar[2], box[2])
                y1 = min(bar[3], box[3], y0 + height)
                held.setdefault((r, c), []).append(Word(x0, y0, x1, y1, REDACTED))
    if len({c for _, c in held}) < 2 or len({r for r, _ in held}) < MIN_ROWS:
        return None

    crowded = 0
    for cell_words in held.values():
        lines = text_rows(cell_words, height)
        crowded += any(len(_segments(line, 1.5)) > 1 for line in lines)
    if crowded >= 2:
        doubts.add(CROWDED)

    rows = [[_joined(held.get((r, c), [])) for c in range(len(lefts))] for r in range(len(tops))]
    if any(not any(row[c] for row in rows) for c in range(len(lefts))):
        doubts.add(EMPTY_COLUMN)  # true of some forms, but also how a misread grid looks
    owners: dict[tuple[int, int], tuple[int, int] | None] = {}
    for r, row in enumerate(cells):
        for c, box in enumerate(row):
            if box is None:
                x, y = lefts[c] + 1.5, tops[r] + 1.5
                over = (
                    (i, j)
                    for i, j, b in placed
                    if b[0] - 1 <= x <= b[2] and b[1] - 1 <= y <= b[3] and (i, j) != (r, c)
                )
                owners[(r, c)] = next(over, None)
    return Table(rows, bbox, "lines", lefts, owners, doubts, tops)


def _distance(w: Word, box) -> float:
    """0 when the word's centre is in the box, else how far outside it is."""
    dx = max(box[0] - w.cx, 0, w.cx - box[2])
    dy = max(box[1] - w.cy, 0, w.cy - box[3])
    return dx + dy


# --------------------------------------------------------------------------- #
# Tables without a grid
# --------------------------------------------------------------------------- #
def spaced_tables(
    words: list[Word], page_width: float, size_ratio: float = 0.8
) -> tuple[list[Table], list[Word]]:
    """Tables laid out with white space only, and the words outside them.
    `size_ratio` is font_size_ratio() of the page."""
    if not words:
        return [], []
    height = _line_height(words)
    rows = text_rows(words, height)
    segs = [_segments(row, CELL_GAP * size_ratio) for row in rows]

    tables: list[Table] = []
    outside: list[Word] = []
    i = done = 0
    while i < len(rows):
        end = _region_end(segs, i, height) if len(segs[i]) > 1 else i
        table = None
        if end - i >= 3:
            edges, unsure = aligned_edges(rows[i:end])
            # The first lines of a wrapped cell can stand above the rest of their row.
            first = i
            while first > done and _hangs_over(rows[first - 1], rows[first], rows[i:end], height):
                first -= 1
            block = [_segments(row, CELL_GAP * size_ratio, edges) for row in rows[first:end]]
            table = _spaced_table(block, height, page_width)
            if table and unsure:
                table.doubts.add(CROWDED)
        if table is None:
            outside += rows[i]
            i += 1
        else:
            if first < i:
                lifted = {id(w) for row in rows[first:i] for w in row}
                outside = [w for w in outside if id(w) not in lifted]
            tables.append(table)
            i = done = end
    return tables, outside


def _hangs_over(line: list[Word], below: list[Word], rows: list[list[Word]], height: float) -> bool:
    """Whether a line just above a table starts where one of its later columns
    does (a title starts at the left margin, or is centred on nothing)."""
    if _row_cy(below) - _row_cy(line) >= WRAP_PITCH * height:
        return False
    x = line[0].x0
    margin = min(row[0].x0 for row in rows)
    return x > margin + height and sum(abs(w.x0 - x) <= 1 for row in rows for w in row) >= 3


def _region_end(segs: list[list[Word]], start: int, height: float) -> int:
    """One past the last line of the block starting at `start`. A line with a
    single run of text stays in only if more of the table follows closely."""
    end = start + 1
    for i in range(start + 1, len(segs)):
        if _row_cy(segs[i]) - _row_cy(segs[i - 1]) > 5 * height:
            break
        if len(segs[i]) > 1:
            end = i + 1
        elif i - end >= 3:
            break
    # A wrapped last cell trails the last full line.
    while (
        end < len(segs)
        and len(segs[end]) == 1
        and _row_cy(segs[end]) - _row_cy(segs[end - 1]) < WRAP_PITCH * height
        and segs[end][0].x0 > segs[start][0].x1
    ):
        end += 1
    return end


def _columns(segs: list[list[Word]], height: float) -> list[tuple[float, float]]:
    """The x-range of each column: where text stands, between strips that at
    most a tenth of the lines cross (a long entry, a heading over two columns)."""
    multi = [row for row in segs if len(row) > 1]
    x0 = min(s.x0 for row in multi for s in row)
    x1 = max(s.x1 for row in multi for s in row)
    step = max(height / 20, 0.25)
    cover = [0] * (int((x1 - x0) / step) + 1)
    for row in multi:
        for s in row:
            for k in range(int((s.x0 - x0) / step), int((s.x1 - x0) / step) + 1):
                cover[min(k, len(cover) - 1)] += 1
    limit = 0.1 * len(multi)
    cols: list[list[float]] = []
    gap = True
    for k, n in enumerate(cover):
        if n <= limit:
            gap = True
            continue
        x = x0 + k * step
        if gap:
            cols.append([x, x + step])
        cols[-1][1] = x + step
        gap = False
    # A column filled on only a few lines is below the limit: add it back.
    for s in sorted((s for row in multi for s in row), key=lambda s: s.x0):
        hit = [c for c in cols if s.x0 < c[1] and s.x1 > c[0]]
        if not hit:
            cols.append([s.x0, s.x1])
            cols.sort()
    return [(a, b) for a, b in cols]


def _spaced_table(segs: list[list[Word]], height: float, page_width: float) -> Table | None:
    multi = [row for row in segs if len(row) > 1]
    if len(multi) < 3:
        return None
    cols = _columns(segs, height)
    if len(cols) < 2:
        return None
    if len(cols) == 2:
        # Two columns of prose look the same but for the width of their lines.
        widths = [median([s.x1 - s.x0 for r in multi for s in r if _overlap(s, c)]) for c in cols]
        if min(widths) > 0.25 * page_width:
            return None

    doubts: set[str] = set()
    lines: list[tuple[float, list[str]]] = []
    for row in segs:
        cells = [""] * len(cols)
        for s in row:
            hits = [k for k, c in enumerate(cols) if _overlap(s, c)]
            if len(hits) > 1:
                doubts.add(SPANNING)
            k = hits[0] if hits else min(range(len(cols)), key=lambda k: abs(s.cx - cols[k][0]))
            cells[k] = f"{cells[k]} {s.text}".strip()
        lines.append((_row_cy(row), cells))
    rows, loose, first_lines = _join_wrapped(lines, height)
    if loose:
        doubts.add(LOOSE)
    if len(rows) < MIN_ROWS:
        return None
    everything = [s for row in segs for s in row]
    bbox = (
        min(s.x0 for s in everything),
        min(s.y0 for s in everything),
        max(s.x1 for s in everything),
        max(s.y1 for s in everything),
    )
    tops = [min(s.y0 for s in segs[i]) for i in first_lines]
    return Table(rows, bbox, "space", [c[0] for c in cols], {}, doubts, tops)


def _overlap(s: Word, col: tuple[float, float]) -> bool:
    return s.x0 < col[1] and s.x1 > col[0]


def _join_wrapped(
    lines: list[tuple[float, list[str]]], height: float
) -> tuple[list[list[str]], bool, list[int]]:
    """Put the lines of wrapped cells back into one row.

    Lines inside a cell sit closer together than rows do, whichever way the
    cells are aligned (a spreadsheet's default is the bottom, so the first
    lines of a wrapped cell come above the rest of its row). Lines are joined
    only on that evidence, and never when both have figures in one column.
    Otherwise they stay apart: text in a row of its own is still right, text
    joined to the wrong row is not. The second value is True if a line that
    may be part of its neighbour was left on its own; the third is the line
    each row starts at."""
    gaps = [b[0] - a[0] for a, b in pairwise(lines)]
    full = [
        gap
        for gap, (_, a), (_, b) in zip(gaps, lines, lines[1:], strict=False)
        if _looks_whole(a) and _looks_whole(b)
    ]
    row_gap = median(full) if len(full) >= 2 else None

    out, starts = [list(lines[0][1])], [0]
    loose = False
    for i, (gap, (_, above), (_, cells)) in enumerate(
        zip(gaps, lines, lines[1:], strict=False), start=1
    ):
        near = gap < WRAP_PITCH * height
        closer = row_gap is not None and gap < row_gap - 0.04 * height
        clash = any(_is_figure(a) and _is_figure(b) for a, b in zip(out[-1], cells, strict=True))
        if near and closer and not clash:
            out[-1] = [f"{a} {b}".strip() for a, b in zip(out[-1], cells, strict=True)]
            continue
        if near and not (_looks_whole(above) and _looks_whole(cells)):
            loose = True
        out.append(list(cells))
        starts.append(i)
    return out, loose, starts


def _looks_whole(cells: list[str]) -> bool:
    """A row in its own right: its first cell filled, and at least half of them."""
    return bool(cells[0]) and 2 * sum(bool(c) for c in cells) >= len(cells)


def _is_figure(text: str) -> bool:
    return any(ch.isdigit() for ch in text) and not any(ch.isalpha() for ch in text)


# --------------------------------------------------------------------------- #
# One page
# --------------------------------------------------------------------------- #
def find_tables(sheet: TextPage) -> tuple[list[Table], list[Word]]:
    """The tables on a page, top to bottom, and the words outside them."""
    page = sheet.page
    grids = [(tuple(g.bbox), list(g.cells)) for g in _grids(page)]
    lined, rest = lined_tables(grids, sheet.words, sheet.bars)
    return between_tables(lined, rest, page.rect.width, font_size_ratio(page))


def between_tables(
    lined: list[Table], rest: list[Word], page_width: float, size_ratio: float
) -> tuple[list[Table], list[Word]]:
    """Add the tables without a grid. White space is judged between the grids,
    never across one."""
    spaced: list[Table] = []
    outside: list[Word] = []
    bounds = sorted({t.bbox[1] for t in lined} | {t.bbox[3] for t in lined})
    bands: dict[int, list[Word]] = {}
    for w in rest:
        bands.setdefault(sum(w.cy > b for b in bounds), []).append(w)
    for band in bands.values():
        found, left = spaced_tables(band, page_width, size_ratio)
        spaced += found
        outside += left
    return sorted(lined + spaced, key=lambda t: (t.bbox[1], t.bbox[0])), outside


def continues(table: Table, previous: Table, tolerance: float = 4.0) -> bool:
    """Whether `table`, first on its page, has the columns of `previous`, the
    last on the page before: one table running over the page break."""
    return table.n_columns == previous.n_columns and all(
        abs(a - b) <= tolerance for a, b in zip(table.edges, previous.edges, strict=True)
    )
