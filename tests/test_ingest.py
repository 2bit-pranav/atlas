"""The ingest store (agent/ingest/) and the document readers (agent/tools/reading/pdf.py, word.py, excel.py)."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from helpers import text_of, tool_context

from agent.ingest.store import IngestStore
from agent.tools.context import MAX_CHARS
from agent.tools.reading import excel, pdf, word
from agent.tools.reading.pdf import parse_pages
from agent.tools.writing.write import create


def _pdf(path: Path, pages: list[str], image: bool = False) -> Path:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Image, PageBreak, Paragraph, SimpleDocTemplate

    s = getSampleStyleSheet()
    story: list = []
    for text in pages:
        story += [Paragraph(text, s["BodyText"]), PageBreak()]
    if image:
        from PIL import Image as PILImage

        png = path.with_suffix(".png")
        PILImage.new("RGB", (300, 200), "navy").save(png)
        story.insert(1, Image(str(png), width=150, height=100))
    SimpleDocTemplate(str(path), pagesize=A4).build(story)
    return path


def _scan(path: Path, text: str) -> Path:
    """One image-only page holding `text`."""
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGB", (1240, 1754), "white")
    ImageDraw.Draw(img).text((100, 200), text, fill="black", font=ImageFont.truetype("arial.ttf", 40))
    img.save(path, resolution=150)
    return path


def _docx(path: Path) -> Path:
    from docx import Document

    d = Document()
    d.add_heading("Report", 0)
    d.add_heading("Background", 1)
    d.add_paragraph("We reviewed three suppliers.")
    d.add_heading("Findings", 1)
    d.add_heading("Prices", 2)
    t = d.add_table(rows=2, cols=2)
    t.rows[0].cells[0].text, t.rows[0].cells[1].text = "Supplier", "Lead time"
    t.rows[1].cells[0].text, t.rows[1].cells[1].text = "Brightline", "23 days"
    d.save(str(path))
    return path


def _xlsx(path: Path) -> Path:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Mar"
    ws.append(["region", "revenue"])
    for row in (["North", 4100.5], ["South", 2950.25], *([["East", 100]] * 9), ["West", "n/a"]):
        ws.append(row)
    wb.save(str(path))
    return path


def _ready(store: IngestStore, sha: str | None) -> dict:
    assert sha
    e = store.wait(sha, lambda e: e["status"] == "ready", 60)
    assert e and e["status"] == "ready", e
    return e


@pytest.fixture
def ws(tmp_path):
    (tmp_path / "ws").mkdir()
    return tmp_path / "ws"


@pytest.fixture
def store(tmp_path):
    return IngestStore(tmp_path / "parsed")


def _tools(store: IngestStore, ws: Path, chat: str = "c1", tainted: list | None = None):
    r = tool_context(ws, store, taint=(lambda: tainted.append(1)) if tainted is not None else None)

    def read_xlsx(path: str = "", sheet: str = "", range: str = "", sql: str = "", search: str = "") -> object:  # noqa: A002
        return excel.read(r, path, f"{sheet}!{range}" if sheet and range else range or sheet, search, sql)

    return (lambda path="", pages="", search="": pdf.read(r, path, pages, search),
            lambda path="", section="", search="": word.read(r, path, section, search), read_xlsx)


def test_ingest_is_idempotent_and_keyed_by_content(store, ws) -> None:
    a = _pdf(ws / "a.pdf", ["Alpha page one.", "Alpha page two."])
    sha = store.submit(a, "c1")
    e = _ready(store, sha)
    assert e["pages"] == 2 and [b["id"] for b in store.blocks(sha)] == ["p1.1", "p2.1"]
    stamp = e["updated"]
    assert store.submit(a, "c1") == sha and store.entry(sha)["updated"] == stamp   # a cache hit
    copy = ws / "copy.pdf"
    copy.write_bytes(a.read_bytes())
    assert store.submit(copy, "c2") == sha                                         # same content, one entry


def test_a_scanned_page_is_read_by_ocr_and_a_text_page_is_not(store, ws) -> None:
    text = _pdf(ws / "t.pdf", ["A page with a text layer."])
    scan = _scan(ws / "s.pdf", "Invoice number INV-58213")
    t, s = store.submit(text, "c1"), store.submit(scan, "c1")
    assert _ready(store, t)["page_status"] == ["text"]
    e = _ready(store, s)
    assert e["page_status"] == ["ocr"]
    assert "INV-58213" in " ".join(b["text"] for b in store.blocks(s))


def test_search_finds_words_not_the_phrase(store, ws) -> None:
    pages = [f"Filler about module {i}." for i in range(30)]
    pages[26] = "The calibration constant for sensor K7 is 4.183 volts per unit."
    sha = store.submit(_pdf(ws / "m.pdf", pages), "c1")
    _ready(store, sha)
    hits = store.search(sha, "sensor K7 calibration constant")
    assert hits and hits[0]["page"] == 27


def test_docx_blocks_carry_edit_addresses_and_sections(store, ws) -> None:
    sha = store.submit(_docx(ws / "r.docx"), "c1")
    e = _ready(store, sha)
    blocks = store.blocks(sha)
    assert [o["section"] for o in e["outline"]] == ["1", "2", "2.1"]       # the Title is not a section
    table = next(b for b in blocks if b["kind"] == "table")
    assert table["id"] == "t1" and table["section"] == "2.1" and "Brightline | 23 days" in table["text"]
    para = next(b for b in blocks if b["text"] == "We reviewed three suppliers.")
    assert para["id"] == "b3" and para["section"] == "1"


def test_nothing_is_written_beside_the_source(store, ws) -> None:
    pdf = _pdf(ws / "img.pdf", ["Text with a figure."], image=True)
    (ws / "img.png").unlink()
    before = sorted(p.name for p in ws.rglob("*"))
    _ready(store, store.submit(pdf, "c1"))
    _ready(store, store.submit(_docx(ws / "r.docx"), "c1"))
    assert sorted(p.name for p in ws.rglob("*")) == sorted([*before, "r.docx"])


def test_images_resolve_only_for_a_chat_that_owns_the_document(store, ws, tmp_path) -> None:
    sha = store.submit(_pdf(ws / "img.pdf", ["Text with a figure."], image=True), "c1")
    _ready(store, sha)
    line = next(b["text"] for b in store.blocks(sha) if b["kind"] == "image")
    ref = line.split("(", 1)[1].rstrip(")")
    assert ref.startswith("asset:") and store.asset("c1", ref) is not None
    assert store.asset("c2", ref) is None                                   # another chat
    assert store.asset("c1", ref.replace(".png", "/../../index.db")) is None
    out = tmp_path / "out.docx"
    info = create(out, f"# Copy\n\n{line}\n", base=ws, asset=lambda r: store.asset("c2", r))
    assert info["missing_images"]                                           # c2 cannot embed it
    info = create(out, f"# Copy\n\n{line}\n", base=ws, asset=lambda r: store.asset("c1", r))
    assert not info["missing_images"]


def test_deleting_the_last_owner_removes_the_entry(store, ws) -> None:
    sha = store.submit(_pdf(ws / "img.pdf", ["Figure."], image=True), "c1")
    _ready(store, sha)
    store.own("c2", sha)
    store.forget_chat("c1")
    assert store.entry(sha) is not None                                     # c2 still has it
    store.forget_chat("c2")
    assert store.entry(sha) is None and store.blocks(sha) == [] and not (store.root / sha).exists()


def test_parse_pages() -> None:
    assert parse_pages("1-3,7", 10) == [1, 2, 3, 7]
    assert parse_pages("9-20", 10) == [9, 10]
    assert parse_pages("x", 10) == []


# ----------------------------------------------------------------- tools --


def test_read_pdf_long_document_shows_page_one_and_says_what_is_left(store, ws) -> None:
    pages = [f"Section {i}: " + "words " * 200 for i in range(1, 41)]
    pages[26] = "The calibration constant for sensor K7 is 4.183."
    _pdf(ws / "manual.pdf", pages)
    read_pdf, _, _ = _tools(store, ws)
    out = read_pdf(path="manual.pdf")
    assert out.startswith("manual.pdf: page 1 of 40") and "Still unread: the other 39 pages" in out and len(out) < MAX_CHARS + 800
    assert out.index('search=') < out.index('Read on')                 # search is offered first
    hit = read_pdf(path="manual.pdf", search="sensor K7 calibration")
    assert "page 27" in hit and "4.183" in hit
    assert "--- page 27 of 40 ---" in read_pdf(path="manual.pdf", pages="27")


def test_a_missing_file_names_what_is_there(store, ws) -> None:
    _docx(ws / "r.docx")
    read_pdf, read_docx, read_xlsx = _tools(store, ws)
    assert "Files in your workspace: r.docx" in text_of(read_docx(path="gone.docx"))
    assert "not a link" in text_of(read_pdf(path="file:///C:/Windows/x.pdf"))   # would bypass the access check


def test_read_docx_sections_and_ids(store, ws) -> None:
    _docx(ws / "r.docx")
    _, read_docx, _ = _tools(store, ws)
    whole = read_docx(path="r.docx")
    assert "[t1: table, 2 rows x 2 cols. {{r.docx#t1}} on a line" in whole and "| Brightline | 23 days | [r2]" in whole
    assert "## Prices [b" in whole and ", section 2.1]" in whole   # the number in the mark, not the title
    part = read_docx(path="r.docx", section="2")
    assert "Prices" in part and "We reviewed" not in part
    assert "Sections: 1, 2, 2.1" in text_of(read_docx(path="r.docx", section="9"))


def test_read_xlsx_grid_and_sql(store, ws) -> None:
    _xlsx(ws / "sales.xlsx")
    _, _, read_xlsx = _tools(store, ws)
    out = read_xlsx(path="sales.xlsx")
    assert "Sheet Mar, rows 1-13 of 13" in out and "2 | North | 4100.5" in out
    assert "North" in read_xlsx(path="sales.xlsx", search="North")
    assert "3 | South | 2950.25" in read_xlsx(path="sales.xlsx", range="Mar!A3:B3")
    total = read_xlsx(path="sales.xlsx", sql='SELECT SUM("revenue") FROM "Mar"')
    assert "7950.75" in total and "1 cell in number columns held text" in total   # "n/a" is NULL, and said
    bad = text_of(read_xlsx(path="sales.xlsx", sql='SELECT * FROM "Mar" WHERE "region" = "North"'))
    assert "single quotes" in bad
    assert "only one SELECT" in text_of(read_xlsx(path="sales.xlsx", sql='DROP TABLE "Mar"'))


def test_a_workbook_read_without_a_sheet_says_which_sheets_are_unread(store, ws) -> None:
    from openpyxl import Workbook

    book = Workbook()
    book.remove(book.worksheets[0])
    for month in ("Jan", "Feb", "Mar"):
        book.create_sheet(month).append(["region", "revenue"])
    book.save(str(ws / "months.xlsx"))
    _, _, read_xlsx = _tools(store, ws)
    first = read_xlsx(path="months.xlsx")
    assert "Still unread: sheets Feb, Mar;" in first and 'at="Feb"' in first and "Sheet Jan" in first
    assert "Still unread: sheets" in read_xlsx(path="months.xlsx", range="A1:B1")     # cells, but of no named sheet
    assert "Still unread" not in read_xlsx(path="months.xlsx", sheet="Mar")


def test_a_scan_read_waits_for_the_page_it_asks_for(store, ws) -> None:
    _scan(ws / "s.pdf", "Delivery note DN-4471")
    read_pdf, _, _ = _tools(store, ws)
    start = time.monotonic()
    out = read_pdf(path="s.pdf", pages="1")
    assert "DN-4471" in out and "(scanned, read by OCR)" in out
    assert time.monotonic() - start < 30


def test_a_file_that_cannot_be_parsed_reads_as_failed(store, ws) -> None:
    """Not 'still being read' forever: the first failure of a new file has no row to update."""
    bad = ws / "broken.docx"
    bad.write_text("| Brightline | 9.85 | 18 days |\n")      # what `sed -i` left of a .docx
    _, read_docx, _ = _tools(store, ws)
    out = text_of(read_docx(path="broken.docx"))
    assert "could not be read" in out


def test_a_lone_document_needs_no_path(store, ws) -> None:
    """The model searched without naming the file it had just read."""
    _pdf(ws / "only.pdf", ["The calibration constant is 4.183."])
    read_pdf, _, _ = _tools(store, ws)
    assert "4.183" in read_pdf(search="calibration constant")
    _pdf(ws / "second.pdf", ["Other."])
    assert "say which file" in text_of(read_pdf(search="calibration"))


def test_sql_expression_alone_is_completed_and_errors_name_the_columns(store, ws) -> None:
    _xlsx(ws / "sales.xlsx")
    _, _, read_xlsx = _tools(store, ws)
    assert "7950.75" in read_xlsx(path="sales.xlsx", sheet="Mar", sql='SUM("revenue")')
    assert "7950.75" in read_xlsx(path="sales.xlsx", sheet="Mar", sql="SUM(B)")      # a letter: its header name
    bad = text_of(read_xlsx(path="sales.xlsx", sheet="Mar", sql="SUM(revenu)"))
    assert "\"Mar\" columns: \"region\", \"revenue\"" in bad and "by its header" in bad


def test_find_text_names_the_documents_holding_the_words(store, ws) -> None:
    """For find_files: an ingested document found by what it says, not its name."""
    doc = _docx(ws / "report.docx")
    _ready(store, store.submit(doc, "c1"))
    found = store.find_text("brightline suppliers")
    assert found and Path(found[0][0]) == doc.resolve() and "Brightline" in found[0][1]
    assert store.find_text("nothing-like-this") == []


# ---------------------------------------------------------------- PDF tables --

PRICES = [["Item", "Q1", "Q2"], ["Steel bolt", "4.00", ""], ["Copper pipe", "", "7.25"]]
GRID = ("GRID", (0, 0), (-1, -1), 1, "black")


def _table_pdf(path: Path, rows: list, style: list, widths: float | None = None, turned: bool = False) -> Path:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.platypus import Table

    c = Canvas(str(path), pagesize=A4)
    c.drawString(72, 800, "Before the table.")
    if turned:
        c.setPageRotation(90)
        c.rotate(90)
    table = Table(rows, style=style, colWidths=widths)
    foot = (-100 if turned else 780) - table.wrapOn(c, 500, 700)[1]
    table.drawOn(c, 72, foot)
    c.drawString(72, foot - 20, "After it.")
    c.save()
    return path


def _parts(path: Path) -> list:
    from agent.ingest.parse import pdf_open
    from agent.ingest.pdf_tables import page_parts

    doc = pdf_open(path)
    try:
        return page_parts(doc[0])
    finally:
        doc.close()


@pytest.mark.parametrize("style, turned", [
    ([GRID], False),
    ([GRID], True),                                                            # a page turned by 90 degrees
    ([("INNERGRID", (0, 0), (-1, -1), 0.5, "grey")], False),                   # no line around it
    ([GRID, ("BACKGROUND", (0, 0), (-1, 0), "lightblue")], False),
    ([("BOX", (0, 0), (-1, -1), 1, "black"), ("LINEAFTER", (0, 0), (-2, -1), 1, "black"),
      ("LINEBELOW", (0, 0), (-1, 0), 1, "black")], False),                     # no lines between the rows
])
def test_a_ruled_pdf_table_keeps_its_empty_cells(tmp_path, style, turned) -> None:
    """As text, "Copper pipe 7.25" does not say whether 7.25 is Q1 or Q2."""
    before, table, after = _parts(_table_pdf(tmp_path / "t.pdf", PRICES, style, 90, turned))
    assert table == PRICES and "Before the table." in before and "After it." in after


def test_a_merged_header_is_said_over_every_column_it_covers(tmp_path) -> None:
    rows = [["Region", "2025", "", "2026", ""], ["", "H1", "H2", "H1", "H2"], ["North", "1", "2", "", "4"]]
    spans = [("SPAN", (0, 0), (0, 1)), ("SPAN", (1, 0), (2, 0)), ("SPAN", (3, 0), (4, 0))]
    table = _parts(_table_pdf(tmp_path / "t.pdf", rows, [GRID, *spans]))[1]
    assert table == [["Region", "2025", "2025", "2026", "2026"], ["Region", "H1", "H2", "H1", "H2"], ["North", "1", "2", "", "4"]]


def test_drawings_that_are_not_tables_stay_text(tmp_path) -> None:
    from reportlab.pdfgen.canvas import Canvas

    across = _parts(_table_pdf(tmp_path / "a.pdf", PRICES, [("LINEBELOW", (0, 0), (-1, 0), 1, "black")]))
    assert len(across) == 1 and "Copper pipe 7.25" in across[0]
    c = Canvas(str(tmp_path / "chart.pdf"))
    c.grid(range(100, 400, 40), range(100, 400, 40))
    for i, what in enumerate(["throughput", "measurements", "calibration", "temperature"]):
        c.drawString(110, 110 + i * 75, f"{what} readings over the whole of the year")   # lines run through it
    c.save()
    chart = _parts(tmp_path / "chart.pdf")
    assert len(chart) == 1 and "calibration readings over the whole of the year" in chart[0]


def test_a_long_pdf_table_is_searchable_by_row_and_read_without_its_header_repeated(store, ws) -> None:
    rows = [["Part", "Name", "Price"], *[[f"PX-{i}", f"bracket {i} for the outer frame", f"{i}.50" if i % 2 else ""] for i in range(1, 38)]]
    sha = store.submit(_table_pdf(ws / "t.pdf", rows, [GRID]), "c1")
    _ready(store, sha)
    assert sum(b["kind"] == "table" for b in store.blocks(sha)) > 1
    hit = store.search(sha, "bracket 33")[0]["text"]
    assert hit.startswith("| Part | Name | Price |") and "| PX-33 | bracket 33 for the outer frame | 33.50 |" in hit
    read_pdf, _, _ = _tools(store, ws)
    out = read_pdf(path="t.pdf")
    assert out.count("| Part | Name | Price |") == 1 and all(f"| PX-{i} |" in out for i in range(1, 38))


@pytest.mark.parametrize("header", [
    "Northwind Trading Ltd<br/>Page {i} of 6",
    "Northwind Trading Ltd - Page {i} of 6",                                       # its number in the line
    "Northwind Trading Ltd<br/>Terms of supply<br/>For internal use<br/>{i}<br/>Free of charge from our office",
])
def test_the_map_of_a_pdf_skips_a_running_header(store, ws, header) -> None:
    from agent.tools.reading.pdf import outline

    titles = ["Scope", "Invoice 104", "Invoice 105", "Warranty", "Notice", "Signatures"]
    pages = [f"{header.format(i=i)}<br/>{what}<br/>text {what}" for i, what in enumerate(titles, 1)]
    sha = store.submit(_pdf(ws / "h.pdf", pages), "c1")
    e = _ready(store, sha)
    assert "Pages: " + " · ".join(f"p{i} {what}" for i, what in enumerate(titles, 1)) in outline(
        "h.pdf", e, store.blocks(sha), 0)
