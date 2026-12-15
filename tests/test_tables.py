"""Tables in PDFs, on made-up pages drawn the way a spreadsheet prints them."""

from dataclasses import asdict

import pymupdf
import pytest

from usefultext.table_check import count_file, main
from usefultext.tables import CROSSING, LOOSE, open_page
from usefultext.tables import find_tables as find_on_sheet

HEAD = ["Program area", "Lead agency", "2023-24 ($)", "2024-25 ($)", "Comments"]
ROWS = [
    ["Outreach services", "Northern Region", "1,250,000", "1,310,500", "Review due in June"],
    ["Counselling", "Western Region", "480,200", "", "No figure supplied"],
    ["Training and development", "Central Office", "95,000", "101,750", "Includes travel"],
    ["Data and reporting", "Central Office", "", "60,000", "New in 2024-25"],
    ["Helpline", "Statewide", "2,004,100", "2,150,000", "24-hour service"],
    ["Total", "", "3,829,300", "3,622,250", ""],
]
WIDTHS = [120, 95, 70, 70, 160]


def find_tables(page):
    return find_on_sheet(open_page(page))


def draw(page, rows, *, y=80, grid=True, size=8):
    for row in rows:
        x = 40
        for c, (text, width) in enumerate(zip(row, WIDTHS, strict=True)):
            length = pymupdf.get_text_length(text, fontsize=size)
            left = x + width - 3 - length if c in (2, 3) else x + 3
            page.insert_text((left, y + 10), text, fontsize=size)
            if grid:
                page.draw_rect(pymupdf.Rect(x, y, x + width, y + 15), width=0.5)
            x += width
        y += 15
    return y


def a4(doc):
    return doc.new_page(width=595, height=842)


@pytest.mark.parametrize("grid", [True, False])
def test_cells_and_blanks_survive(grid):
    page = a4(pymupdf.open())
    page.insert_text((40, 60), "Table 3: Funding by program area", fontsize=13)
    draw(page, [HEAD, *ROWS], grid=grid)
    tables, outside = find_tables(page)
    assert [t.rows for t in tables] == [[HEAD, *ROWS]]
    assert tables[0].method == ("lines" if grid else "space")
    assert " ".join(w.text for w in outside) == "Table 3: Funding by program area"


@pytest.mark.parametrize("grid", [True, False])
@pytest.mark.parametrize("drawn", [0, 90, 180, 270])
@pytest.mark.parametrize("shown", [0, 90, 180, 270])
def test_any_rotation_reads_the_same(grid, drawn, shown):
    flat = pymupdf.open()
    draw(a4(flat), [HEAD, *ROWS], grid=grid)
    doc = pymupdf.open()
    size = (595, 842) if drawn % 180 == 0 else (842, 595)
    page = doc.new_page(width=size[0], height=size[1])
    page.show_pdf_page(page.rect, flat, 0, rotate=drawn)
    page.set_rotation(shown)
    tables, _ = find_tables(page)
    assert [t.rows for t in tables] == [[HEAD, *ROWS]]


@pytest.mark.parametrize("gap", [4, 2])  # 2 is narrower than a space
def test_number_close_to_the_next_column_stays_apart(gap):
    page = a4(pymupdf.open())
    rows = [("1", "4,500", "Ordered in March"), ("2", "120", "See the contract"),
            ("3", "980", "Two were replaced"), ("4", "2,100", "Paid")]  # fmt: skip
    for i, (ref, cost, note) in enumerate(rows):
        y = 100 + i * 15
        page.insert_text((40, y), ref, fontsize=10)
        page.insert_text((148 - pymupdf.get_text_length(cost, fontsize=10), y), cost, fontsize=10)
        page.insert_text((148 + gap, y), note, fontsize=10)
    (table,), _ = find_tables(page)
    assert table.rows == [list(row) for row in rows]


def test_words_that_happen_to_line_up_stay_together():
    page = a4(pymupdf.open())
    terms = ["12 months", "6 months", "18 months", "3 months", "24 months"]
    for i, term in enumerate(terms):
        y = 100 + i * 15
        page.insert_text((40, y), f"Unit {i + 1}", fontsize=10)
        page.insert_text((200 - pymupdf.get_text_length(term, fontsize=10), y), term, fontsize=10)
    (table,), _ = find_tables(page)
    assert table.rows == [[f"Unit {i + 1}", term] for i, term in enumerate(terms)]


def wrapped(page, *, line_gap, align):
    """Rows 15 pt apart; the second one's comment takes two lines."""
    y = draw(page, [HEAD, *ROWS[:1]], grid=False)
    lines = [["", "", "", "", "No figure supplied"], ["", "", "", "", "for this year"]]
    lines[0 if align == "top" else 1][:4] = ROWS[1][:4]
    draw(page, lines[:1], y=y, grid=False)
    draw(page, lines[1:], y=y + line_gap, grid=False)
    draw(page, ROWS[2:], y=y + line_gap + 15, grid=False)


@pytest.mark.parametrize("align", ["top", "bottom"])
def test_wrapped_cell_joins_its_own_row(align):
    page = a4(pymupdf.open())
    wrapped(page, line_gap=11, align=align)
    (table,), _ = find_tables(page)
    assert table.rows[2] == [*ROWS[1][:4], "No figure supplied for this year"]
    assert len(table.rows) == 7


def test_wrapped_cell_at_the_top_of_a_page():
    page = a4(pymupdf.open())
    y = draw(page, [["", "", "", "", "No figure supplied"]], grid=False) - 4
    draw(page, [[*ROWS[1][:4], "for this year"], *ROWS[2:]], y=y, grid=False)
    (table,), outside = find_tables(page)
    assert table.rows[0] == [*ROWS[1][:4], "No figure supplied for this year"]
    assert outside == []


@pytest.mark.parametrize("align", ["top", "bottom"])
def test_wrapped_cell_in_doubt_stays_apart_and_is_marked(align):
    page = a4(pymupdf.open())
    wrapped(page, line_gap=15, align=align)
    (table,), _ = find_tables(page)
    assert len(table.rows) == 8
    assert LOOSE in table.doubts


def test_text_over_a_cell_edge_is_kept_and_marked():
    page = a4(pymupdf.open())
    long = "Trainingdevelopmentandprofessional"
    draw(page, [HEAD, [long, "", "1", "2", "x"], *ROWS])
    (table,), _ = find_tables(page)
    assert table.rows[1][0] == long
    assert CROSSING in table.doubts


def test_prose_is_not_a_table():
    page = a4(pymupdf.open())
    prose = "The quick brown fox jumps over the lazy dog beside the river bank. " * 12
    page.insert_textbox(pymupdf.Rect(40, 60, 555, 300), prose, fontsize=9)
    page.insert_textbox(pymupdf.Rect(40, 320, 285, 700), prose, fontsize=9)  # two columns
    page.insert_textbox(pymupdf.Rect(310, 320, 555, 700), prose, fontsize=9)
    assert find_tables(page)[0] == []


def two_page_pdf(path, second):
    doc = pymupdf.open()
    draw(a4(doc), [HEAD, *ROWS])
    draw(a4(doc), second)
    doc.save(path)


def test_table_over_a_page_break_with_and_without_headings(tmp_path):
    two_page_pdf(tmp_path / "bare.pdf", ROWS[1:4])
    two_page_pdf(tmp_path / "headed.pdf", [HEAD, *ROWS[1:4]])
    bare = count_file(tmp_path / "bare.pdf", 1)[1]
    headed = count_file(tmp_path / "headed.pdf", 2)[1]
    assert (bare.continued, bare.heading_repeated) == (1, 0)
    assert (headed.continued, headed.heading_repeated) == (1, 1)
    assert bare.words_lost == headed.words_lost == 0


def test_check_shares_counts_only(tmp_path, capsys):
    folder = tmp_path / "in"
    folder.mkdir()
    two_page_pdf(folder / "Secretname.pdf", ROWS)
    (folder / "Brokenname.pdf").write_bytes(b"not a pdf")
    out = tmp_path / "counts.csv"
    before = (folder / "Secretname.pdf").read_bytes()
    assert main([str(folder), "--csv", str(out)]) == 0
    shown = capsys.readouterr()
    shared = shown.out + out.read_text()
    words = {w for row in [HEAD, *ROWS] for cell in row for w in cell.split() if len(w) > 4}
    assert not [w for w in words | {"Secretname", "Brokenname"} if w in shared]
    assert (folder / "Secretname.pdf").read_bytes() == before
    strings = {
        k
        for k, v in asdict(count_file(folder / "Secretname.pdf", 1)[0]).items()
        if isinstance(v, str)
    }
    assert strings == {"kind"}
