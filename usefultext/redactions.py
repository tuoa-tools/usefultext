"""What can actually be seen on a page: black bars, and words hidden under them.

A black box drawn over text in a PDF does not remove the text. Reading the
text would then publish exactly what someone meant to hide, so every word is
checked against a picture of the page and dropped if it cannot be seen there.
The bars themselves are kept as "[redacted]": leaving them out silently would
make two halves of a sentence read as one.

Only solid dark bars can be recognised. White or grey boxes, pen strokes and
blurred text look like blank paper or a picture, and need a person's eye.
"""

from __future__ import annotations

import numpy as np

REDACTED = "[redacted]"
UNREAD = "[not readable]"
DARK = 90  # grey level at or below which ink counts as solid black
MIN_WIDTH, MIN_HEIGHT = 9.0, 6.0  # points: smaller is a letter, a bullet or a rule

Box = tuple[float, float, float, float]


def hidden(gray: np.ndarray, scale: float, box: Box) -> bool:
    """Whether the word in `box` (points) is covered up, or otherwise cannot be
    seen: nothing but one flat colour there, or solid black over part of it."""
    x0, y0, x1, y1 = (v * scale for v in box)
    inset = (y1 - y0) * 0.15
    part = gray[max(int(y0 + inset), 0) : int(y1 - inset) + 1, max(int(x0), 0) : int(x1) + 1]
    if part.size == 0:
        return True  # off the page
    if int(part.max()) - int(part.min()) < 25:
        return True
    # Covered in part: a run of solid black wider than any gap between light
    # letters on a dark band.
    run = longest = 0
    for black in part.max(axis=0) <= DARK:
        run = run + 1 if black else 0
        longest = max(longest, run)
    return longest > 0.5 * (y1 - y0)


def on_dark(gray: np.ndarray, scale: float, box: Box) -> bool:
    """Whether the word in `box` is light text on a dark background."""
    x0, y0, x1, y1 = (max(int(v * scale), 0) for v in box)
    part = gray[y0 : y1 + 1, x0 : x1 + 1]
    return part.size > 0 and float(np.median(part)) <= DARK + 20


def black_bars(gray: np.ndarray, scale: float) -> list[Box]:
    """Solid dark rectangles, in points, top to bottom."""
    import cv2

    dark = (gray <= DARK).astype(np.uint8)
    kernel = np.ones((max(int(MIN_HEIGHT * scale), 3), max(int(MIN_WIDTH * scale), 3)), np.uint8)
    solid = cv2.morphologyEx(dark, cv2.MORPH_OPEN, kernel)
    count, _, stats, _ = cv2.connectedComponentsWithStats(solid)
    out = []
    for x, y, w, h, area in stats[1:count]:
        if area >= 0.85 * w * h:  # a photo or logo is dark in patches, not in rectangles
            out.append((x / scale, y / scale, (x + w) / scale, (y + h) / scale))
    out = [tuple(float(v) for v in b) for b in out]
    return sorted(out, key=lambda b: (b[1], b[0]))


def overlap(a: Box, b: Box) -> float:
    """The area two boxes share."""
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return max(w, 0.0) * max(h, 0.0)
