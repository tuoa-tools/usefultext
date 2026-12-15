"""One page of a PDF as lines of text: its own characters where it has them,
OCR where it is a scan, and tables one row to a line.

The only words added are "Row 1:" and so on, "blank" for an empty cell, "as
above" where a merged cell covers the row, "over 2 columns" for a heading that
groups columns, "[redacted]" for a black bar and "[not readable]" for a cell
with marks in it that gave no text. Nothing is carried over from another page.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import groupby
from math import sqrt
from pathlib import Path

from .layout import layout_page
from .ocr import OcrRegion
from .redactions import REDACTED
from .settings import Settings
from .tables import (
    CELL_GAP,
    Box,
    Table,
    Word,
    _line_height,
    _segments,
    find_tables,
    open_page,
    text_rows,
    text_turns,
)

MIN_CHARS = 10  # fewer than this is a page number on a scan, not a page of text


@dataclass
class PageLine:
    text: str
    bbox: Box  # points, on the upright page
    heading: bool = False
    para_break_before: bool = False
    row: bool = False  # a row of a table
    column: int = 0


@dataclass
class PdfPage:
    lines: list[PageLine] = field(default_factory=list)
    check: list[str] = field(default_factory=list)  # why a person should look
    method: str = "pdf"  # "pdf" = the PDF's own text | "scan" = OCR
    quality: float = 1.0  # the OCR engine's certainty; 1.0 when it wasn't needed
    dropped: int = 0
    image: object = None  # PIL image, upright
    scale: float = 1.0  # its pixels per point


def picture_cover(page) -> tuple[int, float]:
    """(pictures of at least 2% of the page, the largest one's share of it)."""
    area = abs(page.rect.width * page.rect.height) or 1.0
    shares = []
    for info in page.get_image_info():
        x0, y0, x1, y1 = info["bbox"]
        shares.append(abs((x1 - x0) * (y1 - y0)) / area)
    return sum(s >= 0.02 for s in shares), max(shares, default=0.0)


# --------------------------------------------------------------------------- #
# Words
# --------------------------------------------------------------------------- #
def stopped(text: str) -> str:
    """Ends in punctuation, so a screen reader pauses there."""
    return text if not text or text[-1] in ".!?:;" else text + "."


def _once(text: str) -> str:
    """Neighbouring black bars are one redaction to a listener."""
    double = f"{REDACTED} {REDACTED}"
    while double in text:
        text = text.replace(double, REDACTED)
    return text


def row_text(table: Table, r: int) -> str:
    """One row as a sentence; "" if every position in it lies under a merged cell."""
    parts: list[str] = []
    above: set = set()
    for c, cell in enumerate(table.rows[r]):
        if (r, c) in table.merged:
            owner = table.merged[(r, c)]
            # Beside its own cell, or in a hole: nothing to say. Under a cell
            # from a row above: say so, once.
            if owner is None or owner[0] == r or owner in above:
                continue
            above.add(owner)
            parts.append("as above" if table.rows[owner[0]][owner[1]] else "blank")
        elif not cell:
            parts.append("blank")
        else:
            n = _groups(table, r, c)
            parts.append(f"{_once(cell)} (over {n} columns)" if n > 1 else _once(cell))
    spoken: list[str] = []
    for part, run in groupby(parts):
        n = len(list(run))
        if part == "blank" and n == len(parts):
            spoken.append("blank")
        elif part == "blank" and n > 2:
            spoken.append(f"{n} blank cells")
        else:
            spoken += [part] * n
    return f"Row {r + 1}: " + stopped("; ".join(spoken)) if spoken else ""


def _groups(table: Table, r: int, c: int) -> int:
    """How many filled cells in the next row a merged cell stands over, when it
    is a heading for some of the columns: in the first row, beside a heading
    that is itself two rows deep. Merged cells elsewhere are only layout."""
    if r or not any(owner and owner[0] == 0 for (k, _), owner in table.merged.items() if k == 1):
        return 1
    under = [k for k in range(table.n_columns) if table.merged.get((r, k)) == (r, c)]
    if not under or len(under) + 1 == table.n_columns or r + 1 >= len(table.rows):
        return 1
    return sum(bool(table.rows[r + 1][k]) for k in [c, *under])


def table_lines(table: Table) -> list[PageLine]:
    out = []
    for r in range(len(table.rows)):
        text = row_text(table, r)
        if text:
            out.append(PageLine(text, table.row_box(r), para_break_before=not out, row=True))
    return out


def prose_lines(words: list[Word], settings: Settings, whole: bool = False) -> list[PageLine]:
    """Lines in reading order, with columns, headings and paragraph breaks. With
    `whole`, each word is already a run of text (an OCR region)."""
    if not words:
        return []
    runs = words
    if not whole:
        rows = text_rows(words, _line_height(words))
        runs = [s for row in rows for s in _segments(row, 1.5 * CELL_GAP)]
    regions = [
        OcrRegion(s.text, 1.0, [[s.x0, s.y0], [s.x1, s.y0], [s.x1, s.y1], [s.x0, s.y1]])
        for s in runs
    ]
    lines = layout_page(
        regions,
        columns=settings.columns,
        band_factor=settings.line_band_factor,
        heading_height_ratio=settings.heading_height_ratio,
        heading_max_chars=settings.heading_max_chars,
        heading_max_width_ratio=settings.heading_max_width_ratio,
        paragraph_gap_factor=settings.paragraph_gap_factor,
        column_min_gap=settings.column_min_gap,
        column_min_lines=settings.column_min_lines,
        column_max_cross=settings.column_max_cross,
    )
    return [
        PageLine(
            _once(ln.text),
            (ln.x0, ln.y0, ln.x1, ln.y1),
            ln.heading,
            ln.para_break_before,
            column=ln.column,
        )
        for ln in lines
    ]


def page_lines(
    tables: list[Table], outside: list[Word], settings: Settings | None = None, whole: bool = False
) -> list[PageLine]:
    """The whole page in reading order."""
    settings = settings or Settings()
    bands: dict[int, list[Word]] = {}
    for w in outside:
        bands.setdefault(sum(w.cy > (t.bbox[1] + t.bbox[3]) / 2 for t in tables), []).append(w)
    out: list[PageLine] = []
    for i in range(len(tables) + 1):
        prose = prose_lines(bands.get(i, []), settings, whole)
        if prose and out:
            prose[0].para_break_before = True
        out += prose
        if i < len(tables):
            out += table_lines(tables[i])
    return out


def flat_text(lines) -> str:
    """Lines as one run of text, for alt text: paragraphs joined up, and a pause
    after each paragraph and each row. Takes PageLine or corrections.TextLine."""
    parts: list[str] = []
    after_row = False
    for line in lines:
        if not line.text:
            continue
        if not parts or line.para_break_before or line.heading or line.row or after_row:
            parts.append(line.text)
        else:
            parts[-1] += " " + line.text
        after_row = line.row
    return " ".join(stopped(_once(p)) for p in parts)


# --------------------------------------------------------------------------- #
# The page
# --------------------------------------------------------------------------- #
def read_pdf_page(
    path: Path | str, index: int, settings: Settings | None = None, *, image: bool = False
) -> PdfPage:
    """Read one page. With `image`, include a picture of it, upright."""
    import pymupdf

    settings = settings or Settings()
    with pymupdf.open(path) as doc:
        page = doc[index]
        out = PdfPage()
        pictures, largest = picture_cover(page)
        turns = text_turns(page)
        if any(True for _ in page.widgets()) or any(True for _ in page.annots()):
            out.check.append("has form fields or comments, which are not transcribed")

        if sum(turns.values()) < MIN_CHARS or largest >= 0.8:
            tables = _read_scan(out, path, index, settings)
        else:
            scale = settings.pdf_dpi / 72
            pixels = page.rect.width * page.rect.height * scale**2
            if pixels > settings.pdf_max_pixels:  # oversized pages exist in the wild
                scale *= sqrt(settings.pdf_max_pixels / pixels)
            sheet = open_page(page, scale if image else 0.0)
            out.image, out.scale = sheet.image, scale
            tables, outside = find_tables(sheet)
            out.lines = page_lines(tables, outside, settings)
            if sheet.hidden:
                out.check.append(
                    f"{sheet.hidden} word(s) left out: in the PDF but not visible on the page"
                )
            if sheet.bars:
                out.check.append("has black bars: check each is marked [redacted]")
            if pictures:
                out.check.append("has a picture, which is not described")
            if len(turns) > 1:
                out.check.append("some text runs in another direction")
            if any(
                ch == "\ufffd" or 0xE000 <= ord(ch) <= 0xF8FF for ln in out.lines for ch in ln.text
            ):
                out.check.append("some characters have no readable value")
    out.check += sorted({d for t in tables for d in t.doubts} - set(out.check))
    return out


def _read_scan(out: PdfPage, path, index: int, settings: Settings) -> list[Table]:
    from dataclasses import replace

    from .scan_tables import read_scan  # the OCR engine is loaded only when needed

    # Scans are read a little larger than photos: table text is small.
    larger = replace(settings, max_long_edge=max(settings.max_long_edge, 4000))
    scan = read_scan(path, index, larger)
    out.method, out.quality, out.dropped = "scan", scan.quality, scan.dropped
    out.image, out.scale = scan.image, scan.scale
    out.lines = page_lines(scan.tables, scan.outside, settings, whole=True)
    out.check.insert(0, f"scanned: read by OCR (read quality {scan.quality:.2f})")
    if not out.lines:
        out.check.append("nothing could be read")
    if scan.dropped:
        out.check.append(f"{scan.dropped} piece(s) of text could not be read")
    if scan.unread:
        out.check.append(f"{scan.unread} cell(s) marked [not readable]")
    if scan.stuck:
        out.check.append("text runs over a cell edge")
    if scan.bars:
        out.check.append("has black bars: check each is marked [redacted]")
    return scan.tables
