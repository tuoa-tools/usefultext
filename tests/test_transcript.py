"""Transcripts for alt text: rows, merged cells, letters and redactions."""

import csv
from types import SimpleNamespace

import pymupdf
import pytest

from usefultext.pdf_pages import flat_text, read_pdf_page, table_lines
from usefultext.tables import Table, open_page
from usefultext.transcript import CHECK, READY, main


def read(doc, tmp_path, index=0):
    path = tmp_path / "x.pdf"
    doc.save(path)
    page = read_pdf_page(path, index)
    return SimpleNamespace(text=flat_text(page.lines), check=page.check)


def new_page(doc=None):
    doc = pymupdf.open() if doc is None else doc  # an empty one is falsy
    return doc, doc.new_page(width=595, height=842)


def cell(page, box, text):
    page.draw_rect(pymupdf.Rect(box), width=0.5)
    page.insert_text((box[0] + 3, box[1] + 11), text, fontsize=8)


def test_rows_blanks_and_numbering():
    table = Table(
        [["Counselling", "480,200", ""], ["", "", ""], ["Ends.", "", "x"]],
        (0, 0, 1, 1),
        "space",
        [],
    )
    assert [ln.text for ln in table_lines(table)] == [
        "Row 1: Counselling; 480,200; blank.",
        "Row 2: blank.",
        "Row 3: Ends.; blank; x.",
    ]


def test_merged_cells_are_not_called_blank(tmp_path):
    doc, page = new_page()
    cell(page, (40, 40, 140, 70), "Region")  # two rows deep
    cell(page, (140, 40, 300, 55), "2024")  # over two columns
    cell(page, (140, 55, 220, 70), "Cost")
    cell(page, (220, 55, 300, 70), "Staff")
    for c, text in enumerate(("North", "", "7")):
        x = (40, 140, 220, 300)
        cell(page, (x[c], 70, x[c + 1], 85), text)
    assert read(doc, tmp_path).text == (
        "Row 1: Region; 2024 (over 2 columns). Row 2: as above; Cost; Staff. "
        "Row 3: North; blank; 7."
    )


def test_padding_strips_of_shaded_cells_are_not_columns(tmp_path):
    """A shaded cell drawn as three pieces used to read "blank; Ref; blank"."""
    doc, page = new_page()
    three, four = (40, 300, 420, 560), (40, 76, 300, 420, 560)
    rows = [
        (three, ("Colour", "Shape", "Size"), True),
        (three, ("Green", "Round", "Small"), False),
        (four, ("Ref", "Plant", "Place", "Notes"), True),
        (four, ("12", "Tall fern", "Shade house", ""), False),
    ]
    for r, (edges, texts, shaded) in enumerate(rows):
        y = 60 + r * 16
        for a, b, text in zip(edges, edges[1:], texts, strict=False):
            if shaded:
                for x0, x1 in ((a, a + 5.4), (a + 5.4, b - 5.4), (b - 5.4, b)):
                    page.draw_rect(
                        pymupdf.Rect(x0, y, x1, y + 16), color=None, fill=(0.7, 0.8, 0.9)
                    )
            for line in ((a, y, b, y + 0.5), (a, y + 16, b, y + 16.5), (a, y, a + 0.5, y + 16),
                         (b, y, b + 0.5, y + 16)):  # fmt: skip
                page.draw_rect(pymupdf.Rect(line), color=None, fill=(0, 0, 0))
            page.insert_text((a + 5.4, y + 12), text, fontsize=10)
    assert read(doc, tmp_path).text == (
        "Row 1: Colour; Shape; Size. Row 2: Green; Round; Small. "
        "Row 3: Ref; Plant; Place; Notes. "
        "Row 4: 12; Tall fern; Shade house; blank."
    )


def letter(page):
    page.insert_text((60, 80), "Dear Sir or Madam", fontsize=11)
    for i, text in enumerate(
        (
            "We write about the matter raised by",
            "in the letter of 3 May, and would like to",
            "reply.",
        )
    ):
        page.insert_text((60, 110 + i * 14), text, fontsize=11)


def test_letter_reads_as_paragraphs(tmp_path):
    doc, page = new_page()
    letter(page)
    result = read(doc, tmp_path)
    assert result.text == (
        "Dear Sir or Madam. We write about the matter raised by in the letter of 3 May, "
        "and would like to reply."
    )
    assert result.check == []


@pytest.mark.parametrize("how", ["drawn", "annotation"])
@pytest.mark.parametrize("turned", [0, 90, 270])
def test_text_under_a_black_box_never_comes_out(tmp_path, how, turned):
    doc, page = new_page()
    letter(page)
    page.insert_text((245, 110), "Secretperson Hiddenname", fontsize=11)
    box = pymupdf.Rect(243, 99, 380, 113)
    if how == "drawn":
        page.draw_rect(box, color=(0, 0, 0), fill=(0, 0, 0))
    else:
        mark = page.add_rect_annot(box)
        mark.set_colors(stroke=(0, 0, 0), fill=(0, 0, 0))
        mark.update()
    page.set_rotation(turned)
    result = read(doc, tmp_path)
    assert "Secret" not in result.text and "Hidden" not in result.text
    assert "raised by [redacted] in the letter" in result.text
    assert any("not visible" in reason for reason in result.check)


def test_annotation_box_on_a_sideways_page(tmp_path):
    doc, page = new_page()
    for i, text in enumerate(("Some ordinary words here", "Secretperson", "More ordinary words")):
        page.insert_text((100 + i * 20, 500), text, fontsize=11, rotate=90)
    mark = page.add_rect_annot(pymupdf.Rect(108, 420, 124, 503))
    mark.set_colors(stroke=(0, 0, 0), fill=(0, 0, 0))
    mark.update()
    assert "Secret" not in read(doc, tmp_path).text


def test_one_bar_over_several_cells_redacts_each(tmp_path):
    doc, page = new_page()
    for r, row in enumerate(
        (("Name", "Address", "Cost"), ("Aname", "Aroad", "12"), ("B", "C", "13"))
    ):
        for c, text in enumerate(row):
            cell(page, (40 + c * 100, 40 + r * 15, 140 + c * 100, 55 + r * 15), text)
    page.draw_rect(pymupdf.Rect(42, 57, 238, 68), color=(0, 0, 0), fill=(0, 0, 0))
    assert "Row 2: [redacted]; [redacted]; 12." in read(doc, tmp_path).text


def test_white_text_on_a_dark_band_is_read():
    _, page = new_page()
    page.draw_rect(pymupdf.Rect(40, 40, 300, 60), color=(0, 0, 0), fill=(0.1, 0.1, 0.2))
    page.insert_text((45, 54), "Heading in white", fontsize=11, color=(1, 1, 1))
    sheet = open_page(page)
    assert [w.text for w in sheet.words] == ["Heading", "in", "white"]
    assert sheet.bars == [] and sheet.hidden == 0


def test_scan_with_a_grid_and_a_bar(tmp_path):
    doc, page = new_page()
    rows = [
        ("Item", "Cost", "Notes"),
        ("Chairs", "1,250", "Paid in June"),
        ("Phones", "900", "Late"),
        ("Van hire", "2,400", "See contract"),
        ("Scribble", "", "Signed"),
    ]
    page.insert_text((60, 70), "Equipment bought this year", fontsize=14)
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            cell(page, (60 + c * 130, 100 + r * 20, 190 + c * 130, 120 + r * 20), "")
            page.insert_text((66 + c * 130, 114 + r * 20), text, fontsize=10)
    zigzag = [(230 + i * 7, 184 + (i % 2) * 12) for i in range(9)]
    page.draw_polyline(zigzag, width=1.2)
    page.draw_rect(pymupdf.Rect(322, 143, 400, 157), color=(0, 0, 0), fill=(0, 0, 0))
    picture = page.get_pixmap(dpi=200).tobytes("png")
    scan, sheet = new_page()
    sheet.insert_image(sheet.rect, stream=picture)
    result = read(scan, tmp_path)
    assert "Row 2: Chairs; 1,250; Paid in June." in result.text
    assert "Row 3: Phones; 900; [redacted]." in result.text
    assert "Row 5: Scribble; blank" not in result.text
    assert result.check[0].startswith("scanned")


def test_csvs_number_pages_through_the_files_and_are_not_overwritten(tmp_path, capsys):
    folder = tmp_path / "in"
    folder.mkdir()
    for name, pages in (("2.pdf", 1), ("10.pdf", 1), ("1.pdf", 2)):
        doc = pymupdf.open()
        for _ in range(pages):
            letter(new_page(doc)[1])
        if name == "2.pdf":
            doc[0].draw_rect(pymupdf.Rect(300, 300, 400, 315), fill=(0, 0, 0))
        doc.save(folder / name)
    out = tmp_path / "out"
    assert main([str(folder), "--out", str(out)]) == 0
    assert "Dear" not in capsys.readouterr().out

    def rows(name):
        with open(out / name, encoding="utf-8-sig", newline="") as fh:
            return [(r["page"], r["document"], r["document_page"]) for r in csv.DictReader(fh)]

    assert rows(READY) == [("1", "1.pdf", "1"), ("2", "1.pdf", "2"), ("4", "10.pdf", "1")]
    assert rows(CHECK) == [("3", "2.pdf", "1")]
    assert main([str(folder), "--out", str(out)]) == 3


def test_a_redaction_over_two_lines_is_said_once(tmp_path):
    doc, page = new_page()
    for i, text in enumerate(("We have worked closely with", "since 2019 and support the review.")):
        page.insert_text((60, 80 + i * 14), text, fontsize=11)
    page.draw_rect(pymupdf.Rect(205, 70, 300, 83), fill=(0, 0, 0))
    page.draw_rect(pymupdf.Rect(20, 84, 56, 97), fill=(0, 0, 0))
    assert read(doc, tmp_path).text == (
        "We have worked closely with [redacted] since 2019 and support the review."
    )
