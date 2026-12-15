"""Counts only: what a set of PDFs holds, before anything is transcribed.

    python -m usefultext.table_check "path/to/folder or file.pdf" [--csv counts.csv]

Prints how many pages have text of their own, tables, drawn grids, rotation and
so on. It never prints or writes any text from a document, and it numbers the
files instead of naming them, so the result can be shared. The PDFs are only
read, nothing leaves the machine, and a file is written only with --csv.
"""

from __future__ import annotations

import argparse
import csv
import sys
from collections import Counter
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from .inputs import natural_key
from .redactions import REDACTED
from .tables import (
    CROSSING,
    CROWDED,
    LOOSE,
    SPANNING,
    Table,
    continues,
    find_tables,
    open_page,
    text_turns,
)

MIN_CHARS = 10  # fewer than this is a page number on a scan, not a page of text


@dataclass
class PageCount:
    """One page in numbers. No field may ever hold text from the document."""

    file: int
    page: int
    kind: str = "text"  # text | scan | scan+text | blank | error
    characters: int = 0
    rotate: int = 0  # the page's /Rotate value
    sideways_text: int = 0  # 1 if the text itself runs sideways
    mixed_directions: int = 0  # 1 if some text runs another way from the rest
    unreadable_characters: int = 0
    black_bars: int = 0  # redactions drawn as solid black (text pages only)
    hidden_words: int = 0  # in the file but covered up or invisible on the page
    pictures: int = 0  # covering at least 2% of the page
    form_fields: int = 0
    annotations: int = 0
    tables: int = 0
    tables_lines: int = 0
    tables_space: int = 0
    tables_row_lines: int = 0  # of those, on a page with lines drawn across it
    rows: int = 0
    max_columns: int = 0
    blank_cells: int = 0
    merged_cells: int = 0
    characters_in_tables: int = 0
    continued: int = 0  # 1 if the first table carries on from the page before
    heading_repeated: int = 0  # 1 if it also starts with the same row
    crossing: int = 0  # tables with each kind of doubt (tables.py)
    crowded: int = 0
    loose: int = 0
    spanning: int = 0
    words_lost: int = 0  # must be 0: words neither in a table nor outside one


def _letters(texts) -> Counter:
    return Counter(ch for t in texts for ch in t if not ch.isspace())


def _picture_cover(page) -> tuple[int, float]:
    """(pictures of at least 2% of the page, the largest one's share of it)."""
    area = abs(page.rect.width * page.rect.height) or 1.0
    shares = []
    for info in page.get_image_info():
        x0, y0, x1, y1 = info["bbox"]
        shares.append(abs((x1 - x0) * (y1 - y0)) / area)
    return sum(s >= 0.02 for s in shares), max(shares, default=0.0)


def _lines_across(page) -> int:
    """Drawn lines, or thin or shaded bars, at least a third of the page wide."""
    wide = (d["rect"] for d in page.get_drawings())
    return sum(r.width >= page.rect.width / 3 and r.height <= 40 for r in wide)


def count_page(page, file: int, previous: Table | None) -> tuple[PageCount, Table | None]:
    """The page's counts, and its last table for the next page to compare with."""
    out = PageCount(file, page.number + 1, rotate=page.rotation)
    out.form_fields = sum(1 for _ in page.widgets())
    out.annotations = sum(1 for _ in page.annots())
    out.pictures, largest = _picture_cover(page)
    turns = text_turns(page)
    total = sum(turns.values())
    if total < MIN_CHARS:
        out.kind = "scan" if largest >= 0.3 else "blank"
        out.characters = total
        return out, None
    if largest >= 0.8:
        out.kind = "scan+text"
    main = turns.most_common(1)[0]
    out.sideways_text = int(main[0] != 0)
    out.mixed_directions = int(main[1] < total)

    sheet = open_page(page)
    page = sheet.page
    out.hidden_words, out.black_bars = sheet.hidden, len(sheet.bars)
    tables, outside = find_tables(sheet)
    letters = _letters(w.text for w in sheet.words)
    out.characters = sum(letters.values())
    out.unreadable_characters = sum(
        n for ch, n in letters.items() if ch == "�" or 0xE000 <= ord(ch) <= 0xF8FF
    )
    in_tables = _letters(
        cell.replace(REDACTED, "") for t in tables for row in t.rows for cell in row
    )
    out.characters_in_tables = sum(in_tables.values())
    accounted = in_tables + _letters(w.text.replace(REDACTED, "") for w in outside)
    out.words_lost = int(accounted != letters)

    out.tables = len(tables)
    out.tables_lines = sum(t.method == "lines" for t in tables)
    out.tables_space = sum(t.method == "space" for t in tables)
    if out.tables_space and _lines_across(page) >= 3:
        out.tables_row_lines = out.tables_space
    out.rows = sum(len(t.rows) for t in tables)
    out.max_columns = max((t.n_columns for t in tables), default=0)
    out.merged_cells = sum(len(t.merged) for t in tables)
    blanks = sum(not cell for t in tables for row in t.rows for cell in row)
    out.blank_cells = blanks - out.merged_cells
    for name, doubt in (
        ("crossing", CROSSING),
        ("crowded", CROWDED),
        ("loose", LOOSE),
        ("spanning", SPANNING),
    ):
        setattr(out, name, sum(doubt in t.doubts for t in tables))
    if tables and previous and continues(tables[0], previous):
        out.continued = 1
        out.heading_repeated = int(tables[0].rows[0] == previous.rows[0])
    return out, (tables[-1] if tables else None)


def count_file(path: Path, file: int) -> list[PageCount]:
    import pymupdf

    try:
        doc = pymupdf.open(path)
    except Exception:
        return [PageCount(file, 0, kind="error")]
    with doc:
        if doc.needs_pass:
            return [PageCount(file, 0, kind="error")]
        out = []
        previous: Table | None = None
        for i in range(doc.page_count):
            try:
                counts, last = count_page(doc[i], file, previous)
            except Exception:  # the message could quote the document, so it isn't shown
                counts, last = PageCount(file, i + 1, kind="error"), None
            # A table that carries on keeps its first page's heading row to compare with.
            if last and counts.continued and counts.tables == 1 and previous:
                last.rows[0] = previous.rows[0]
            previous = last
            out.append(counts)
        return out


def summary(pages: list[PageCount], n_files: int) -> str:
    def n(test) -> int:
        return sum(1 for p in pages if test(p))

    def s(name: str) -> int:
        return sum(getattr(p, name) for p in pages)

    def line(label: str, value) -> str:
        return f"  {label:<52}{value:>8}"

    with_tables = [p for p in pages if p.tables]
    sizes = sorted(p.characters for p in pages if p.characters)
    return "\n".join(
        [
            f"{n_files} file(s), {len(pages)} page(s)",
            "",
            "Pages",
            line("with their own text", n(lambda p: p.kind == "text")),
            line(
                "picture of a page with text behind it (old OCR?)",
                n(lambda p: p.kind == "scan+text"),
            ),
            line("scanned, no text (needs OCR)", n(lambda p: p.kind == "scan")),
            line("blank or nearly", n(lambda p: p.kind == "blank")),
            line("could not be read", n(lambda p: p.kind == "error")),
            line("shown rotated", n(lambda p: p.rotate)),
            line("text itself runs sideways", s("sideways_text")),
            line("some text runs another way (sideways headings?)", s("mixed_directions")),
            line(
                "with characters that have no readable value", n(lambda p: p.unreadable_characters)
            ),
            line("with pictures", n(lambda p: p.pictures)),
            line(
                "with form fields or comments (not transcribed yet)",
                n(lambda p: p.form_fields or p.annotations),
            ),
            "",
            "Redactions (pages with their own text)",
            line("pages with black bars", n(lambda p: p.black_bars)),
            line("PAGES WITH TEXT STILL IN THE FILE BUT NOT VISIBLE", n(lambda p: p.hidden_words)),
            "",
            "Tables",
            line("pages with a table", len(with_tables)),
            line(
                "pages with text but no table",
                n(lambda p: p.kind in ("text", "scan+text") and not p.tables),
            ),
            line("pages with more than one", n(lambda p: p.tables > 1)),
            line("tables with gridlines", s("tables_lines")),
            line("tables without gridlines", s("tables_space")),
            line("  ...but with lines or shading across", s("tables_row_lines")),
            line("rows in all", s("rows")),
            line("most columns in a table", max((p.max_columns for p in pages), default=0)),
            line("blank cells", s("blank_cells")),
            line("positions under merged cells", s("merged_cells")),
            line("carry on from the page before", s("continued")),
            line("  ...with the same first row repeated", s("heading_repeated")),
            line("  ...without it", s("continued") - s("heading_repeated")),
            "",
            "Tables to check by eye",
            line("text runs over a cell edge", s("crossing")),
            line("a cell may hold two columns", s("crowded")),
            line("wrapped line or new row unclear", s("loose")),
            line("text spans columns", s("spanning")),
            "",
            "Length of a page, in characters",
            line("middle page", sizes[len(sizes) // 2] if sizes else 0),
            line("longest page", sizes[-1] if sizes else 0),
            "",
            line("Pages where a word was lost (should be 0)", s("words_lost")),
        ]
    )


def find_pdfs(path: Path) -> list[Path]:
    if path.is_file():
        return [path] if path.suffix.lower() == ".pdf" else []
    found = (p for p in path.iterdir() if p.is_file() and p.suffix.lower() == ".pdf")
    return sorted(
        (p for p in found if not p.name.startswith(".")), key=lambda p: natural_key(p.name)
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m usefultext.table_check", description=__doc__.split("\n")[0]
    )
    ap.add_argument("path", type=Path, help="a PDF, or a folder of PDFs")
    ap.add_argument("--csv", type=Path, help="also write one row of counts per page to this file")
    args = ap.parse_args(argv)
    path = args.path.expanduser()
    if not path.exists():
        print("error: that file or folder does not exist", file=sys.stderr)
        return 2
    pdfs = find_pdfs(path)
    if not pdfs:
        print("error: no PDFs found there", file=sys.stderr)
        return 2

    import pymupdf

    pymupdf.TOOLS.mupdf_display_errors(False)  # its messages could quote the document
    pymupdf.TOOLS.mupdf_display_warnings(False)
    pages: list[PageCount] = []
    for number, pdf in enumerate(pdfs, start=1):
        print(f"\rchecking file {number} of {len(pdfs)}", end="", file=sys.stderr, flush=True)
        pages += count_file(pdf, number)
    print(file=sys.stderr)
    print(summary(pages, len(pdfs)))
    if args.csv:
        out = args.csv.expanduser()
        with open(out, "w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=[f.name for f in fields(PageCount)])
            writer.writeheader()
            writer.writerows(asdict(p) for p in pages)
        print(f"\nCounts per page written to {out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
