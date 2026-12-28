# UsefulText (was PhotoText) — Handover and Next Steps

_Updated 2026-09-10, end of Milestone 2. Milestone 1 (the CLI) and Milestone
2 (the app: FastAPI server, React UI, pywebview window) are complete at
version 0.2.0, public at github.com/tuoa-tools/usefultext with CI green on
Ubuntu, Windows and macOS. `BRIEF.md` remains the specification; `PLAN_M2.md`
is the step-by-step record of the app (steps 0–5, each with what was found
along the way) and should be read before this file for anything about the
app. Sections 1–5 below are the Milestone 1 record as written on 2026-09-10,
before the rename from PhotoText: `phototext/` is now `usefultext/`,
`doc_reader.py` is `usefultext/cli.py`, and the pipeline has since gained
`corrections.py`, `checks.py`, `spellcheck.py`, `docx_export.py`, `fileio.py`
and column detection in `layout.py`. Section 6 is current._

## 1. State of the repository

```
doc_reader.py            CLI only — argument parsing and progress printing
phototext/               the pipeline (import this from the Milestone 2 server)
  ocr.py                 RapidOCR wrapper from an earlier prototype, extended
  preprocess.py          load (HEIC, EXIF), downscale, blur check, rotation helpers
  inputs.py              file discovery, natural/EXIF ordering, PDF page expansion
  pipeline.py            process_page(), run_job() — resumable, per-page writes
  layout.py              reading order, headings, paragraph breaks, edge clipping
  furniture.py           running header/footer detection, printed page numbers
  outputs.py             state.json, pages/*.txt, document.md, document.jsonl, report.csv
  settings.py            every threshold, with the defaults that were calibrated
tests/                   23 unit tests (pytest), all passing
tools/make_fixtures.py   derives HEIC / EXIF-rotated / upside-down / PDF fixtures
tools/eval_models.py     CER/WER harness against fixtures/reference/
fixtures/reference/      hand-checked transcripts of the six sample pages
PROJECT_DOCS/BRIEF.md    the specification (settled decisions — do not re-derive)
README.md                usage, outputs, heuristics, evaluation results
```

Git history: four commits on `main`. `Documents/`, `output*/`,
`fixtures/derived/` and a local reference folder (see `.gitignore`) are ignored;
that folder is reference material only and must not be edited or committed.

Environment: Python 3.13 (x86_64 macOS), `.venv` with `requirements.txt`
(rapidocr 3.9.2, onnxruntime 1.23, pillow, pillow-heif, pymupdf, numpy).
The three default RapidOCR models ship inside the rapidocr wheel; nothing is
downloaded at run time, verified by running with all sockets blocked.

Run: `.venv/bin/python doc_reader.py Documents/ --out output/ --sort printed`
Tests: `.venv/bin/python -m pytest -q`
Evaluation: `.venv/bin/python tools/eval_models.py`

## 2. What the pipeline does per page

1. Load (HEIC via pillow-heif; PDF pages rendered at 200 dpi, clamped to 9 MP),
   apply EXIF orientation, downscale to a 2500 px long edge.
2. Blur check: Laplacian RMS over edge pixels (gradient ≥ 20), flag below 65.
3. Read at 0° with the angle classifier on, detector box threshold 0.4.
4. If the read looks weak, or most text boxes are tall (sideways page), trial
   90° and 270° on a 1000 px copy with the classifier off and re-read at the
   winner. If the classifier flipped most lines, re-read at 180°. A single
   flipped line on an upright page is re-read with the classifier off.
5. Drop regions below 0.5 confidence (counted); drop narrow regions touching
   the left/right photo edge (facing page), kept in JSONL as `clipped`.
6. Group regions into lines (0.6 × median height, plus a rule that rejoins
   lines split by page curl); mark headings (short, narrower than body, and
   either ≥ 1.2× body height or centred); mark paragraph gaps.
7. Page gate: mean confidence < 0.70 or zero regions → `low_conf`; the text is
   never written without that flag.

After every page the job re-runs header/footer detection across all pages
read so far and saves `state.json`; the other output files are rewritten every
15 s and at the end (see §9). A re-run
skips unchanged files; `--force` redoes them; `--sort printed` reorders by
the page numbers found in footers, filling gaps with un-numbered pages.

## 3. Results on the sample set (pages 6–11 of a book, phone JPEGs)

| page | photo | read quality | flags |
|---|---|---|---|
| 6 | a1835f29 | 0.99 | heading found, 2 curved lines recovered, 5 clipped fragments removed |
| 7 | cc36b71b | 0.98 | blurry (top half); 4 misreads |
| 8 | 5cd3aa12 | 0.99 | sideways → rotated 90°, blurry |
| 9 | c4a3385a | 0.99 | sideways → rotated 90° |
| 10 | af6310fc | 0.99 | sideways → rotated 90°, blurry |
| 11 | 8944949b | 0.99 | sideways → rotated 90° |

Character error rate against the hand-checked transcripts: **0.67%** (word
error 2.18%). Alternatives measured and rejected: PP-OCRv6 medium (1.16%, 8×
slower), PP-OCRv5/v4 English mobile (2.5% / 3.2%), PP-OCRv5 server (11.7%),
unsharp masking (1.86%). Timing on an Intel Mac: ~2–3 s per upright page,
~6–7 s per sideways page, 1–2 s model load.

## 4. Things that were learned the hard way (keep)

- RapidOCR per-call flags are sticky between calls; every flag is always
  passed explicitly.
- Box corner order flips for tilted vertical lines; width/height are chosen
  by edge direction, never by corner index.
- Whole-frame Laplacian variance measures how much text is on the page, not
  blur. Edge-restricted RMS separates soft (45–58) from sharp (70–113).
- The detector's default 0.5 box threshold silently drops strongly curved
  top lines; 0.4 recovers them with no loss elsewhere.
- The angle classifier hides upside-down pages (quality 0.94, order
  reversed). Its per-line labels are read from the first pass at no cost.
- Book chapter headings can be only 1.15× body height; centred-and-narrow
  is the reliable cue. Full-width curled body lines reach 1.3×.
- Read quality is engine certainty: page 7's blurred lines read at 0.94–0.98
  while containing errors. The blur flag exists for exactly this.
- Timestamps on exported photos can be identical to the second; printed
  page numbers recovered the order where names and times could not.

## 5. Milestone 2 — design decisions from the review

Settled:

- **Local app, browser-based UI, media_downloader pattern**: FastAPI on
  localhost, one worker thread pulling from a queue, `run_job()` unchanged.
  Target a pywebview window with an "open in browser" fallback.
- **Library folder** chosen on first start, changeable in settings. Added
  files are copied into the document's folder (default) with a "move
  instead" option. UI wording is "added to your library", never "uploaded".
- **One document per folder / subfolder; one job per document.** Library
  view lists status, page count, pages that read poorly, dates.
- **Explicit page list owned by the job** (order, excluded, replaced) rather
  than derived from the folder each run. Reorder by drag, printed number,
  name or time; remove; insert a retake in place.
- **Corrections live in their own file** (`corrections.json`), never in
  `state.json`. Exports use corrected text; each line records machine or
  human origin; "revert to OCR" per line. No automatic correction, ever.
- **Side-by-side editor**: rotated JPEG preview per page written at
  processing time (also solves HEIC in browsers), click line ↔ box
  highlight, next/previous flagged page, autosave.
- **Spellcheck**: browser-native underlines in the editor (free) plus an
  app-side word-list pass giving per-page suspect counts and Next/Previous
  cycling, with a per-library custom dictionary ("ignore"). Flags only.
- **Warnings** in the ordering view: duplicate pages (near-identical text),
  gaps in printed numbers, "needs retake" list from blur/quality flags.
- **Outputs**: per-page files named by position and photo, with a one-line
  provenance header; combined `document.md` and a combined `.txt`; JSONL and
  CSV as now.
- Warm the engine at server start; show an ETA on batches.
- "Read quality", never "accuracy", throughout the UI.

Open:

- `.docx` export (likely wanted; python-docx is a light dependency).
- Whether the per-page `.txt` header should be a comment line or a sidecar.
- pywebview spellcheck on Windows/Linux — check on a real machine in M3.
- RAG: local stack stays offline; any hosted model is a per-document opt-in.

## 6. Next steps, in order (current)

Milestone 2 is done: steps 0–5 of `PLAN_M2.md`. What remains is Milestone 3,
packaging, as the brief and `PLAN_M2.md` §6 describe:

1. **macOS build** (Adam's machine first): PyInstaller with onnxruntime and
   pillow-heif collected, the RapidOCR models bundled and found through
   `USEFULTEXT_MODEL_DIR`, pywebview (pyobjc) included, the built UI in
   `app/static/`; a `.app` and a `.dmg`; bundle id `au.com.tuoa.usefultext`.
   Prove it on a Mac without Python.
2. **Windows build**: media_downloader's embeddable-Python route (Defender
   is kinder to it than to PyInstaller), pip-installing the wheels so the
   onnxruntime DLLs and pythonnet arrive on their own; an Inno Setup
   installer. Check WebView2 is present or bundle its bootstrapper.
3. **Linux build**: PyInstaller as for the Mac; WebKitGTK is a system
   package, so the browser fallback matters there.
4. **Release workflow**: GitHub Actions matrix like media_downloader's
   `release.yml`, tagged releases with the three artefacts and notes.
   Version comes from `usefultext.__version__`.
5. **On real machines**: the pywebview spellcheck and file dialogs on
   Windows and Linux, HEIC on Windows (pillow-heif wheel), a 80-photo
   document end to end on a slow laptop.

Things left open on purpose: a PyPI package (would need the built UI inside
the wheel; not wanted for now), a sponsor link (`FUNDING.yml`, any time),
deskew.

## 7. Parking lot (v2)

Deskew/perspective correction (also what a two-column page photographed at
an angle needs — it falls back to one column now); search across the library;
local RAG over the JSONL.

## 8. Version 0.4.0: PDFs, tables, alt text (2026-12-16)

**Done.** `pdf_pages.py` reads one PDF page as lines and is used by the app,
the command line and `transcript.py` alike; `process_page` sends PDF pages to
it unless `pdf_reader` is "ocr". `tables.py` finds tables (drawn grid, else
white space), `scan_tables.py` does the same for scans, `redactions.py` decides
what can be seen. `outputs.alt_text_csv` is the InDesign export. This takes
"reading born-digital PDFs" and "table detection" off the parking lot.

**Learned.**

- Word and Excel draw a shaded cell as three pieces; the thin strips of
  padding looked like columns (`without_padding`).
- A spreadsheet can set a right-aligned number closer to the next column than
  a space is wide; only alignment down the rows separates them.
- Spreadsheet cells are bottom-aligned by default, so the first lines of a
  wrapped cell come above the rest of its row. Lines are joined only when they
  sit closer together than rows do; otherwise they stay apart and are marked.
- Redrawing a page (`show_pdf_page`) drops annotations, and a black box can be
  one. The picture that words are checked against is taken first.
- A cell with ink in it must never be reported as blank.
- The smoke test's pages had their own text, so it would have stopped
  exercising the OCR models; one page is now a picture.

- The window came up blank in v0.3.1: pywebview creates its `api` object empty
  and fills it a moment later, and calling `token()` in between crashed the
  page. The API checks could not see it, so `smoke_bundle.py --window` now
  opens the real window. Run it on a Mac before every release.

**Still to do.**

- Scanned tables without gridlines can run close columns together.
- Tables in photos (not PDFs) are still read line by line.
- Markdown and Word get one line per row, not real tables.
- PyMuPDF 2 has no ready-made Intel Mac build, so it is kept below 2.

**Licences (0.4.1).** The code is MIT; the packages contain PyMuPDF (AGPL-3.0)
and x265 (GPL-2.0 or later, through pillow-heif), so each package as a whole is
offered under the AGPL-3.0. `scripts/make_notices.py` writes the licences of
everything shipped to `app/static/licences.txt` during the build, which stops if
one is missing; the smoke test checks the file is in the package. Dropping
PyMuPDF alone would not make the packages MIT, because of x265.

## 9. Version 0.4.2: long documents (2026-12-27)

A 469-page PDF made the app freeze while it was corrected. Measured on a dummy
document of the same length (tables and text):

| | 0.4.1 | 0.4.2 |
|---|---|---|
| saving a correction | ~3 s | 0.23 s |
| longest the app went without answering | 18 s | 0.06 s |
| reading all 469 pages | 42 min | 7 min |
| seconds per page, last 69 pages | 11.8 | 1.2 |
| document view, median | 5.3 s | 0.5 s |

**What was wrong.** `/api/library` worked out summaries on the event loop,
taking the document's lock, so a long save stopped every request. A correction
rewrote all of a document's files and spellchecked every page. Reading rewrote
every file after every page, so each page took longer than the last. The
repeat-page warning compared every pair of pages on every document view.

**What changed.** Summaries are worked out in a thread. A correction writes its
own page's file; the worker rewrites the combined files 3 s after the last one,
and exports and "Open folder" flush first. state.json is parsed once per change
(`Library.state`) and the warnings cached against it. Spellcheck results are
kept per page and only changed pages are checked again; the name rule, which
looks across pages, runs over the kept results. Reading saves state.json after
every page and the other files every 15 s. While a document is read, its
counts are updated every 5 s and its warnings every 30 s.

## 10. Releases when GitHub has no Apple Silicon Mac (2026-12-28)

GitHub is often short of Apple Silicon Macs: a job waits 15 minutes, gives up
without starting ("The job was not acquired by Runner"), sometimes for days.
That held up v0.4.0 and failed v0.4.2's first build, and it failed CI too.

- CI tests macOS on `macos-15-intel`, like Adam's Mac. Apple Silicon is still
  built and smoke-tested at release time.
- A tag builds all four downloads. The release is published if Windows, Linux
  and Intel Mac are there (`scripts/release_plan.py check`); Apple Silicon may
  follow.
- Every 4 hours a scheduled run looks at the latest release and builds what it
  is missing, attaching it to the release. After three days it fails once with a
  message and stops; run Release by hand with the tag to try again.
- Run Release by hand without a tag for a test build of a branch.
- GitHub supports Intel Macs until fall 2027 (`macos-15-intel` is the last).
  Then CI goes back to `macos-latest`, and the Intel download has to be built on
  an Intel Mac or dropped.
