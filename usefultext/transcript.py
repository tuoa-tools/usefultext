"""Alt text for every page of some PDFs, from the command line.

    python -m usefultext.transcript "folder or file.pdf" --out "output folder"

Each page is read by itself (pdf_pages.py). Two CSVs are written, for an
InDesign script or anything else that takes `page` and `alt_text`:

  alt-text ready.csv      pages read from the PDF's text with nothing in doubt
  alt-text to check.csv   the rest, with the reasons: every scan is here

`page` runs on through all the files in name order, as in a combined PDF;
`document` and `document_page` say where each page came from. The console
shows counts only. Everything stays on this machine. The app does the same
with an editor for corrections, and exports one CSV (outputs.alt_text_csv).
"""

from __future__ import annotations

import argparse
import csv
import sys
from collections import Counter
from pathlib import Path

from .outputs import ALT_TEXT_COLUMNS
from .pdf_pages import PdfPage, flat_text, read_pdf_page
from .table_check import find_pdfs

READY, CHECK = "alt-text ready.csv", "alt-text to check.csv"


def transcribe(pdfs: list[Path], on_page=None) -> list[dict]:
    import pymupdf

    rows: list[dict] = []
    for path in pdfs:
        with pymupdf.open(path) as doc:
            if doc.needs_pass:
                raise ValueError("a PDF needs a password")
            for i in range(doc.page_count):
                try:
                    result = read_pdf_page(path, i)
                except Exception as exc:  # one bad page must not stop the rest
                    result = PdfPage(check=[f"could not be read ({type(exc).__name__})"])
                text = flat_text(result.lines)
                rows.append(
                    {
                        "page": len(rows) + 1,
                        "alt_text": text,
                        "document": path.name,
                        "document_page": i + 1,
                        "check": "; ".join(result.check),
                        "characters": len(text),
                    }
                )
                if on_page:
                    on_page(len(rows))
    return rows


def write_csv(path: Path, rows: list[dict]) -> None:
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:  # BOM so Excel reads UTF-8
        writer = csv.DictWriter(fh, fieldnames=ALT_TEXT_COLUMNS)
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
