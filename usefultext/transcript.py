"""Page transcripts of PDFs, as alt text for pages placed in InDesign.

    python -m usefultext.transcript "folder or file.pdf" --out "output folder"

Every page is read by itself: text with its own characters where the PDF has
them, scans by OCR, tables row by row. Nothing is carried over from another
page. The only words added are "Row 1:" and so on, "blank" for an empty cell,
"as above" where a merged cell covers the row, "over 2 columns" for a heading
that groups columns, "[redacted]" for a black bar and "[not readable]" for a
cell with marks in it that gave no text.

Two CSVs are written, for an InDesign script or anything else that takes
`page` and `alt_text`:

  alt-text ready.csv      pages read from the PDF's text with nothing in doubt
  alt-text to check.csv   the rest, with the reasons: every scan is here

`page` runs on through all the files in name order, as in a combined PDF;
`document` and `document_page` say where each page came from. The console
shows counts only. Everything stays on this machine.
"""

from __future__ import annotations

import argparse
import csv
import sys
from collections import Counter
from dataclasses import dataclass, field
from itertools import groupby
from pathlib import Path

from .layout import layout_page
from .ocr import OcrRegion
from .redactions import REDACTED
from .table_check import MIN_CHARS, _picture_cover, find_pdfs
from .tables import (
    CELL_GAP,
    Table,
    Word,
    _line_height,
    _segments,
    find_tables,
    open_page,
    text_rows,
    text_turns,
)

READY, CHECK = "alt-text ready.csv", "alt-text to check.csv"
FIELDS = ["page", "alt_text", "document", "document_page", "check", "characters"]


@dataclass
class PageTranscript:
    text: str = ""
    check: list[str] = field(default_factory=list)  # why a person should look


# --------------------------------------------------------------------------- #
# Words
# --------------------------------------------------------------------------- #
def _stopped(text: str) -> str:
    """Ends in punctuation, so a screen reader pauses there."""
    return text if not text or text[-1] in ".!?:;" else text + "."


def _once(text: str) -> str:
    """Neighbouring black bars are one redaction to a listener."""
    double = f"{REDACTED} {REDACTED}"
    while double in text:
        text = text.replace(double, REDACTED)
    return text


def table_text(table: Table) -> list[str]:
    """One sentence per row."""
    out = []
    for r, row in enumerate(table.rows):
        parts: list[str] = []
        above: set = set()
        for c, cell in enumerate(row):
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
        if spoken:
            out.append(f"Row {r + 1}: " + _stopped("; ".join(spoken)))
    return out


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


def prose_text(words: list[Word]) -> list[str]:
    """Paragraphs, in reading order."""
    if not words:
        return []
    height = _line_height(words)
    regions = []
    for row in text_rows(words, height):
        for s in _segments(row, 1.5 * CELL_GAP):
            quad = [[s.x0, s.y0], [s.x1, s.y0], [s.x1, s.y1], [s.x0, s.y1]]
            regions.append(OcrRegion(s.text, 1.0, quad))
    out: list[str] = []
    for line in layout_page(regions):
        if out and not line.para_break_before:
            out[-1] += " " + line.text
        else:
            out.append(line.text)
    return [_stopped(_once(p)) for p in out]


def page_text(tables: list[Table], outside: list[Word]) -> str:
    """The whole page in reading order, as one run of text."""
    bands: dict[int, list[Word]] = {}
    for w in outside:
        bands.setdefault(sum(w.cy > (t.bbox[1] + t.bbox[3]) / 2 for t in tables), []).append(w)
    parts: list[str] = []
    for i in range(len(tables) + 1):
        parts += prose_text(bands.get(i, []))
        if i < len(tables):
            parts += table_text(tables[i])
    return " ".join(parts)


# --------------------------------------------------------------------------- #
# Pages
# --------------------------------------------------------------------------- #
def read_page(path: Path, doc, index: int) -> PageTranscript:
    page = doc[index]
    out = PageTranscript()
    pictures, largest = _picture_cover(page)
    turns = text_turns(page)
    if any(True for _ in page.widgets()) or any(True for _ in page.annots()):
        out.check.append("has form fields or comments, which are not transcribed")

    if sum(turns.values()) < MIN_CHARS or largest >= 0.8:
        from .scan_tables import read_scan  # the OCR engine is loaded only when needed

        scan = read_scan(path, index)
        out.text = page_text(scan.tables, scan.outside)
        out.check.insert(0, f"scanned: read by OCR (read quality {scan.quality:.2f})")
        if not out.text:
            out.check.append("nothing could be read")
        if scan.dropped:
            out.check.append(f"{scan.dropped} piece(s) of text could not be read")
        if scan.unread:
            out.check.append(f"{scan.unread} cell(s) marked [not readable]")
        if scan.stuck:
            out.check.append("text runs over a cell edge")
        if scan.bars:
            out.check.append("has black bars: check each is marked [redacted]")
        tables = scan.tables
    else:
        sheet = open_page(page)
        tables, outside = find_tables(sheet)
        out.text = page_text(tables, outside)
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
        if any(ch == "\ufffd" or 0xE000 <= ord(ch) <= 0xF8FF for ch in out.text):
            out.check.append("some characters have no readable value")
    out.check += sorted({d for t in tables for d in t.doubts} - set(out.check))
    return out


def transcribe(pdfs: list[Path], on_page=None) -> list[dict]:
    import pymupdf

    rows: list[dict] = []
    for path in pdfs:
        with pymupdf.open(path) as doc:
            if doc.needs_pass:
                raise ValueError("a PDF needs a password")
            for i in range(doc.page_count):
                try:
                    result = read_page(path, doc, i)
                except Exception as exc:  # one bad page must not stop the rest
                    result = PageTranscript("", [f"could not be read ({type(exc).__name__})"])
                rows.append(
                    {
                        "page": len(rows) + 1,
                        "alt_text": result.text,
                        "document": path.name,
                        "document_page": i + 1,
                        "check": "; ".join(result.check),
                        "characters": len(result.text),
                    }
                )
                if on_page:
                    on_page(len(rows))
    return rows


def write_csv(path: Path, rows: list[dict]) -> None:
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:  # BOM so Excel reads UTF-8
        writer = csv.DictWriter(fh, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m usefultext.transcript", description=__doc__.split("\n")[0]
    )
    ap.add_argument("path", type=Path, help="a PDF, or a folder of PDFs")
    ap.add_argument("--out", type=Path, required=True, help="folder for the two CSVs")
    ap.add_argument("--force", action="store_true", help="replace CSVs from an earlier run")
    args = ap.parse_args(argv)
    path, out = args.path.expanduser(), args.out.expanduser()
    if not path.exists():
        print("error: that file or folder does not exist", file=sys.stderr)
        return 2
    pdfs = find_pdfs(path)
    if not pdfs:
        print("error: no PDFs found there", file=sys.stderr)
        return 2
    if not args.force and any((out / name).exists() for name in (READY, CHECK)):
        print(
            "error: that folder already has transcripts, perhaps corrected by hand. "
            "Use --force to replace them.",
            file=sys.stderr,
        )
        return 3

    import pymupdf

    pymupdf.TOOLS.mupdf_display_errors(False)
    pymupdf.TOOLS.mupdf_display_warnings(False)
    total = 0
    for pdf in pdfs:
        try:
            with pymupdf.open(pdf) as doc:
                if doc.needs_pass:
                    raise ValueError
                total += doc.page_count
        except Exception:  # skipping it would shift every later page number
            print(f"error: file {pdfs.index(pdf) + 1} can't be opened; stopped", file=sys.stderr)
            return 2

    def progress(n: int) -> None:
        print(f"\rread page {n} of {total}", end="", file=sys.stderr, flush=True)

    rows = transcribe(pdfs, progress)
    print(file=sys.stderr)
    out.mkdir(parents=True, exist_ok=True)
    ready = [r for r in rows if not r["check"] and r["alt_text"]]
    check = [r for r in rows if r["check"] or not r["alt_text"]]
    for r in check:
        r["check"] = r["check"] or "nothing to read: blank page?"
    write_csv(out / READY, ready)
    write_csv(out / CHECK, check)
    print(f"{len(rows)} pages: {len(ready)} ready, {len(check)} to check")
    reasons = Counter(
        "".join(ch for ch in reason.split(" (")[0] if not ch.isdigit()).strip()
        for r in check
        for reason in r["check"].split("; ")
    )
    for reason, n in reasons.most_common():
        print(f"  {n:>4}  {reason}")
    print(f"Longest: {max(r['characters'] for r in rows)} characters")
    return 0


if __name__ == "__main__":
    sys.exit(main())
