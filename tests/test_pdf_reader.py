"""PDF pages through the whole pipeline: the lines, the corrections, the exports."""

import csv
import io

import pymupdf
import pytest

from usefultext import PageSource, Settings, run_job
from usefultext.corrections import Corrections
from usefultext.docx_export import build_docx
from usefultext.outputs import JobState
from usefultext.pipeline import refresh_outputs

ROWS = [("Item", "Cost", "Notes"), ("Chairs", "1,250", ""), ("Phones", "900", "Late")]
TABLE = "Row 1: Item; Cost; Notes. Row 2: Chairs; 1,250; blank. Row 3: Phones; 900; Late."


def make_pdf(path, pages=2):
    doc = pymupdf.open()
    for n in range(pages):
        page = doc.new_page(width=595, height=842)
        page.insert_text((60, 60), "Equipment bought this year", fontsize=11)
        page.insert_text((60, 74), "by the garden club.", fontsize=11)
        for r, row in enumerate(ROWS):
            for c, text in enumerate(row):
                box = pymupdf.Rect(60 + c * 130, 100 + r * 20, 190 + c * 130, 120 + r * 20)
                page.draw_rect(box, width=0.5)
                page.insert_text((box.x0 + 5, box.y1 - 6), text, fontsize=10)
        page.insert_text((60, 800), f"Page {n + 1}", fontsize=9)
    doc.save(path)


def alt_rows(out):
    text = (out / "alt-text.csv").read_text(encoding="utf-8-sig")
    return list(csv.DictReader(io.StringIO(text)))


@pytest.fixture
def job(tmp_path):
    path = tmp_path / "Garden club.pdf"
    make_pdf(path)
    sources = [PageSource(path, i, 2) for i in range(2)]
    out = tmp_path / "out"
    return sources, out, run_job(sources, out, Settings())


def test_alt_text_csv(job):
    _, out, summary = job
    assert [r.method for r in summary.records] == ["pdf", "pdf"]
    rows = alt_rows(out)
    assert rows[1] == {
        "page": "2",
        "alt_text": f"Equipment bought this year by the garden club. {TABLE} Page 2.",
        "document": "Garden club.pdf",
        "document_page": "2",
        "check": "",
        "characters": str(len(rows[1]["alt_text"])),
    }


def test_corrections_reach_the_alt_text(job):
    sources, out, summary = job
    rec = summary.records[0]
    i = next(i for i, ln in enumerate(rec.lines) if ln["text"].startswith("Row 2"))
    corrections = Corrections.load(out)
    corrections.set(rec.id, i, "Row 2: Tables; 1,250; blank.", rec.lines[i]["text"])
    corrections.save(out)
    refresh_outputs(out, sources, Settings())
    assert "Row 2: Tables; 1,250; blank. Row 3:" in alt_rows(out)[0]["alt_text"]


def test_a_repeated_table_heading_is_not_a_running_header(job):
    _, out, summary = job
    assert not any(ln["row"] and ln["furniture"] for r in summary.records for ln in r.lines)
    assert (out / "document.txt").read_text(encoding="utf-8").count("Row 1: Item") == 2


def test_rows_stay_apart_in_markdown_and_word(job):
    from docx import Document

    _, out, summary = job
    assert "Notes.\n\nRow 2:" in (out / "document.md").read_text(encoding="utf-8")
    word = Document(io.BytesIO(build_docx("x", summary.records, 2, Settings())))
    assert "Row 2: Chairs; 1,250; blank." in [p.text for p in word.paragraphs]


def test_lines_sit_where_they_are_on_the_picture(job):
    _, out, summary = job
    rec = summary.records[0]
    assert (out / rec.preview).exists()
    row = next(ln for ln in rec.lines if ln["text"].startswith("Row 3"))
    bbox = rec.regions[row["regions"][0]]["bbox"]
    points = [v * 72 / Settings().pdf_dpi for v in bbox]
    assert points == pytest.approx([60, 140, 450, 160], abs=2)


def test_a_page_without_text_is_left_out_and_the_files_own_name_is_used(tmp_path):
    doc = pymupdf.open()
    doc.new_page()
    doc.new_page().insert_text((60, 60), "Some words on a page", fontsize=11)
    path = tmp_path / "x.pdf"
    doc.save(path)
    sources = [PageSource(path, i, 2, document="Own name (1).pdf") for i in range(2)]
    out = tmp_path / "out"
    run_job(sources, out, Settings())
    assert [(r["page"], r["document"]) for r in alt_rows(out)] == [("2", "Own name (1).pdf")]
    assert JobState.load(out).pages[sources[1].key].method == "pdf"


def test_pages_read_before_this_version_say_so(job):
    sources, out, _ = job
    state = JobState.load(out)
    for rec in state.pages.values():
        rec.method, rec.check = "", []
    state.save(out)
    refresh_outputs(out, sources, Settings())
    assert "read it again" in alt_rows(out)[0]["check"]


def test_reading_saves_each_page_and_writes_the_rest_at_the_end(tmp_path, monkeypatch):
    """state.json after every page (resume), the combined files not after every page."""
    from usefultext import pipeline

    monkeypatch.setattr(pipeline, "OUTPUTS_EVERY", 1e9)
    path = tmp_path / "Three.pdf"
    make_pdf(path, pages=3)
    sources = [PageSource(path, i, 3) for i in range(3)]
    out = tmp_path / "out"
    seen = []

    def on_page(rec, i, n, resumed):
        seen.append((len(JobState.load(out).pages), (out / "document.md").exists()))

    run_job(sources, out, Settings(), on_page=on_page)
    assert seen == [(1, False), (2, False), (3, False)]
    assert (out / "document.md").read_text(encoding="utf-8").count("## Page ") == 3
