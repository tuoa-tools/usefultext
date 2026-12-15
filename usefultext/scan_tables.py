"""Tables on scanned pages: find the drawn grid in the picture, and read each
cell on its own where the OCR ran two together.

OCR returns runs of text, and a run can cross a cell edge ("2,150,00024-hour
service"). On a page with a grid the edges are known, so the cells either side
of a crossed edge are cut out and read again. Coordinates are converted to
points, so tables.py treats a scan exactly as it does a page with text.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from PIL import Image

from . import ocr
from .ocr import OcrRegion
from .pipeline import read_upright, render_pdf_page
from .preprocess import rotate
from .redactions import UNREAD, hidden
from .settings import Settings
from .tables import Box, Table, Word, between_tables, lined_tables, visible_bars

SCAN_DPI = 250
MAX_SKEW = 5.0  # degrees


def _line_masks(gray: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """White-on-black masks of the long horizontal and vertical lines."""
    import cv2

    ink = cv2.adaptiveThreshold(
        gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 31, 12
    )
    # Longer than any letter stroke: about 0.3 inch across, 0.2 inch down.
    across = cv2.getStructuringElement(cv2.MORPH_RECT, (int(SCAN_DPI * 0.3), 1))
    down = cv2.getStructuringElement(cv2.MORPH_RECT, (1, int(SCAN_DPI * 0.2)))
    # A scanned line wavers by a pixel or two: thicken before looking for length.
    h = cv2.morphologyEx(cv2.dilate(ink, np.ones((3, 1), np.uint8)), cv2.MORPH_OPEN, across)
    v = cv2.morphologyEx(cv2.dilate(ink, np.ones((1, 3), np.uint8)), cv2.MORPH_OPEN, down)
    return h, v


def skew(img: Image.Image) -> float:
    """Degrees the page's drawn lines slope; 0 if there are too few to tell."""
    import cv2

    edges = cv2.Canny(np.asarray(img.convert("L")), 50, 150)
    length = img.width // 5
    found = cv2.HoughLinesP(edges, 1, np.pi / 1800, 200, minLineLength=length, maxLineGap=10)
    if found is None:
        return 0.0
    lines = found.reshape(-1, 4).astype(float)
    angles = np.degrees(np.arctan2(lines[:, 3] - lines[:, 1], lines[:, 2] - lines[:, 0]))
    angles = angles[np.abs(angles) <= MAX_SKEW]
    return float(np.median(angles)) if len(angles) >= 3 else 0.0


def find_grids(img: Image.Image) -> list[tuple[Box, list[Box]]]:
    """(outline, cell boxes) of each drawn grid, in pixels, top to bottom."""
    import cv2

    h, v = _line_masks(np.asarray(img.convert("L")))
    mask = cv2.dilate(h | v, np.ones((5, 5), np.uint8))
    contours, tree = cv2.findContours(mask, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    if tree is None:
        return []
    grids: dict[int, list[Box]] = {}
    smallest = SCAN_DPI * 0.06
    for contour, (_, _, _, parent) in zip(contours, tree[0], strict=True):
        if parent < 0:
            continue
        x, y, w, height = cv2.boundingRect(contour)
        if w >= smallest and height >= smallest:
            grids.setdefault(int(parent), []).append((x, y, x + w, y + height))
    out = []
    for parent, cells in grids.items():
        if len(cells) >= 4:
            x, y, w, height = cv2.boundingRect(contours[parent])
            out.append(((x, y, x + w, y + height), cells))
    return sorted(out, key=lambda g: (g[0][1], g[0][0]))


def _overlap(region: OcrRegion, box: Box) -> float:
    """Share of the region's box inside the cell."""
    x0, y0, x1, y1 = region.bbox
    w = min(x1, box[2]) - max(x0, box[0])
    h = min(y1, box[3]) - max(y0, box[1])
    return max(w, 0) * max(h, 0) / max((x1 - x0) * (y1 - y0), 1e-6)


def _read_cells(img: Image.Image, boxes: dict[int, Box]) -> dict[int, list[OcrRegion]]:
    """Read cells apart from each other: they are cut out and laid on white
    sheets with space around them, so many are read in one go."""
    side, margin = 1800, 45
    found: dict[int, list[OcrRegion]] = {i: [] for i in boxes}
    sheets: list[list[tuple[int, int, int]]] = [[]]  # (cell, x, y) on each sheet
    x = y = margin
    shelf = 0
    for i, box in boxes.items():
        w, h = round(box[2]) - round(box[0]), round(box[3]) - round(box[1])
        if x + w + margin > side and x > margin:
            x, y, shelf = margin, y + shelf + margin, 0
        if y + h + margin > side and sheets[-1]:
            sheets.append([])
            x, y, shelf = margin, margin, 0
        sheets[-1].append((i, x, y))
        x, shelf = x + w + margin, max(shelf, h)
    for sheet in sheets:
        crops = [(i, x, y, img.crop(tuple(round(v) for v in boxes[i]))) for i, x, y in sheet]
        width = max([side] + [x + c.width + margin for _, x, _, c in crops])
        height = max(y + c.height + margin for _, _, y, c in crops)
        canvas = Image.new("RGB", (width, height), "white")
        for _, x, y, crop in crops:
            canvas.paste(crop, (x, y))
        for r in ocr.ocr_image(canvas, use_cls=False, box_thresh=0.4).regions:
            for i, x, y, crop in crops:
                if x <= r.cx <= x + crop.width and y <= r.cy <= y + crop.height:
                    dx, dy = round(boxes[i][0]) - x, round(boxes[i][1]) - y
                    quad = [[px + dx, py + dy] for px, py in r.quad]
                    found[i].append(OcrRegion(r.text, r.conf, quad))
                    break
    return found


def split_at_cells(
    img: Image.Image, regions: list[OcrRegion], cells: list[Box]
) -> tuple[list[OcrRegion], bool]:
    """The regions with none running over a cell edge. The second value is
    True if a cell had to keep a run that could not be read apart."""
    again: set[int] = set()
    crossing: list[OcrRegion] = []
    for r in regions:
        touched = [i for i, box in enumerate(cells) if _overlap(r, box) > 0.08]
        if len(touched) > 1:
            again.update(touched)
            crossing.append(r)
    if not again:
        return regions, False
    redo = _read_cells(img, {i: cells[i] for i in sorted(again)})
    stuck = [r for r in crossing if not any(redo[i] for i in again if _overlap(r, cells[i]) > 0.08)]
    kept = [
        r
        for r in regions
        if not any(r is c for c in crossing) and not any(_overlap(r, cells[i]) > 0.5 for i in again)
    ]
    return kept + [r for found in redo.values() for r in found] + stuck, bool(stuck)


def _has_ink(gray: np.ndarray, box: Box) -> bool:
    """Whether anything is written in a cell. Solid black isn't: it's a redaction."""
    edge = round(SCAN_DPI * 0.02)  # clear of the cell's own lines
    x0, y0, x1, y1 = (round(v) for v in box)
    part = gray[y0 + edge : y1 - edge, x0 + edge : x1 - edge]
    if part.size == 0:
        return False
    paper = float(np.median(part))
    marks = np.abs(part.astype(float) - paper) > 70
    return paper > 110 and int(marks.sum()) > SCAN_DPI * 0.12


def _read_enlarged(img: Image.Image, box: Box) -> list[OcrRegion]:
    """One cell at twice and three times its size, for a short entry the
    detector passes over."""
    edge = round(SCAN_DPI * 0.02)
    x0, y0, x1, y1 = (round(v) for v in box)
    crop = img.crop((x0 + edge, y0 + edge, x1 - edge, y1 - edge))
    for zoom in (2, 3):
        big = crop.resize((crop.width * zoom, crop.height * zoom), Image.Resampling.LANCZOS)
        found = _read_cells(big, {0: (0, 0, big.width, big.height)})[0]
        if found:
            return [
                OcrRegion(
                    r.text,
                    r.conf,
                    [[x / zoom + x0 + edge, y / zoom + y0 + edge] for x, y in r.quad],
                )
                for r in found
            ]
    return []


def read_empty_cells(
    img: Image.Image, regions: list[OcrRegion], cells: list[Box]
) -> tuple[list[OcrRegion], int]:
    """A cell with ink but no text must not be reported as blank: read it again
    alone, and if that fails say it is not readable. Also how many were not."""
    gray = np.asarray(img.convert("L"))
    out, unread = list(regions), 0
    for box in cells:
        x0, y0, x1, y1 = box
        if any(x0 <= r.cx <= x1 and y0 <= r.cy <= y1 for r in regions) or not _has_ink(gray, box):
            continue
        found = _read_cells(img, {0: box})[0] or _read_enlarged(img, box)
        if not found:
            unread += 1
            found = [OcrRegion(UNREAD, 0.0, [[x0, y0], [x1, y0], [x1, y1], [x0, y1]])]
        out += found
    return out, unread


@dataclass
class ScanPage:
    tables: list[Table]
    outside: list[Word]
    width: float  # points
    quality: float  # mean OCR confidence: the engine's certainty, not accuracy
    bars: int = 0
    dropped: int = 0  # runs the OCR saw but could not read
    unread: int = 0  # cells with something in them that gave no text
    stuck: bool = False  # text could not be separated at a cell edge
    image: Image.Image | None = None  # the page as read: upright and straightened
    scale: float = 1.0  # its pixels per point


def read_scan(path, index: int, settings: Settings | None = None) -> ScanPage:
    """Read one scanned PDF page."""
    settings = settings or Settings(max_long_edge=4000)
    img = render_pdf_page(path, index, SCAN_DPI, 16_000_000)
    k = (img.width / page_width(path, index)) if img.width else 1.0
    result, turn, _, _ = read_upright(img, settings)
    img = rotate(img, turn)
    slope = skew(img)
    if abs(slope) > 0.15:
        img = img.rotate(slope, Image.Resampling.BICUBIC, fillcolor="white")
        result = ocr.ocr_image(img, use_cls=True, box_thresh=settings.det_box_thresh)

    regions, stuck, unread = result.regions, False, 0
    grids = find_grids(img)
    for _, cells in grids:
        regions, left_over = split_at_cells(img, regions, cells)
        regions, n = read_empty_cells(img, regions, cells)
        stuck, unread = stuck or left_over, unread + n

    def points(box) -> Box:
        return tuple(v / k for v in box)

    gray = np.asarray(img.convert("L"))
    words = [Word(*points(r.bbox), r.text) for r in regions]
    # The engine sometimes "reads" a black bar.
    words = [w for w in words if not hidden(gray, k, (w.x0, w.y0, w.x1, w.y1))]
    # The black border a scanner leaves round a page is not a redaction.
    w, h = img.width / k, img.height / k
    bars = [
        b
        for b in visible_bars(gray, k, words)
        if b[0] > 3 and b[1] > 3 and b[2] < w - 3 and b[3] < h - 3
    ]
    lined, rest = lined_tables(
        [(points(o), [points(c) for c in cs]) for o, cs in grids], words, bars
    )
    tables, outside = between_tables(lined, rest, w, 0.8)
    quality = sum(r.conf for r in regions) / len(regions) if regions else 0.0
    return ScanPage(
        tables, outside, w, quality, len(bars), result.dropped_regions, unread, stuck, img, k
    )


def page_width(path, index: int) -> float:
    import pymupdf

    with pymupdf.open(path) as doc:
        return doc[index].rect.width
