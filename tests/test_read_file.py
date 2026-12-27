"""read_file (agent/tools/reading/read_file.py): one reader for every type, the file's map, fields and against.

The model is a script where one is asked (fields). What is tested is what code
guarantees: every type reaches its reader with `at` in that reader's terms; the map
says what the file holds, once a turn, and survives trimming; a value not in its
file is never kept and is never retyped; every change between versions is listed.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from helpers import text_of, tool_context

from agent.ingest.store import IngestStore
from agent.tools.reading import word
from agent.tools.reading.read_file import read_file_tool


class Script:
    """A stand-in for ModelCall: `answer(prompt)` gives each reply."""

    def __init__(self, answer) -> None:
        self.answer = answer

    def ask(self, prompt: str, schema: dict, **kw: Any) -> Any:
        return self.answer(prompt)


@pytest.fixture
def env(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    store = IngestStore(tmp_path / "parsed")
    drafts: set[Path] = set()

    def tool(ask: Any = None):
        return read_file_tool(tool_context(ws, store, ask=ask, drafts=drafts))

    return ws, store, tool, drafts


def _docx(path: Path, payment: str = "30 days", price: str = "4.00") -> Path:
    from docx import Document

    d = Document()
    d.add_heading("Review", 1)
    d.add_paragraph("We reviewed the suppliers.")
    d.add_heading("Terms", 1)
    d.add_paragraph(f"Payment is due in {payment}.")
    t = d.add_table(rows=2, cols=2)
    for r, row in enumerate([("Item", "Price"), ("Bolt", price)]):
        for c, v in enumerate(row):
            t.rows[r].cells[c].text = v
    d.save(str(path))
    return path


def _pdf(path: Path, pages: list[str]) -> Path:
    import pymupdf

    doc = pymupdf.open()
    for text in pages:
        doc.new_page().insert_text((72, 72), text, fontsize=12)
    doc.save(str(path))
    return path


def _ready(store: IngestStore, path: Path) -> None:
    sha = store.submit(path, "c1")
    assert sha and store.wait(sha, lambda e: e["status"] == "ready", 60)


def test_every_type_reaches_its_reader_and_the_map_comes_first_once(env) -> None:
    ws, store, tool, _ = env
    read = tool()
    _ready(store, _docx(ws / "r.docx"))
    first = read(path="r.docx")
    assert first.startswith("Map of r.docx: Word document, ") and "in 2 sections" in first and "t1 2x2" in first
    assert "r.docx: the whole document." in first
    assert "Sections: 1 Review · 2 Terms" in first and "We reviewed the suppliers. [b2]" in first
    again = read(path="r.docx", at="2")
    assert not again.startswith("Map of") and "Payment is due in 30 days." in again and "We reviewed" not in again

    from openpyxl import Workbook

    wb = Workbook()
    wb.active.title = "Mar"
    for row in (["region", "revenue"], ["North", 4100.5], ["South", 2950.25]):
        wb.active.append(row)
    wb.save(str(ws / "s.xlsx"))
    _ready(store, ws / "s.xlsx")
    sheet = read(path="s.xlsx")
    assert sheet.startswith("Map of s.xlsx: workbook, 1 sheet: Mar (3 rows x 2 cols: region | revenue)")
    assert "2 | North | 4100.5" in read(path="s.xlsx", at="Mar!A2:B2")
    assert "7050.75" in read(path="s.xlsx", sql='SELECT SUM("revenue") FROM "Mar"')

    (ws / "orders.csv").write_text("id,region,total\n1,North,10.5\n2,South,4\n")
    assert read(path="orders.csv").startswith("Map of orders.csv: CSV, 2 rows, 3 columns: id, region, total.")
    assert "14.5" in read(path="orders.csv", sql="SELECT SUM(total) FROM orders")

    (ws / "notes.md").write_text("# Plan\nline two\nline three\n## Risks\nline five\n")
    notes = read(path="notes.md", at="2-3")
    assert notes.startswith("Map of notes.md: text, 5 lines") and "Headings: # Plan (line 1) · ## Risks (line 4)" in notes
    assert "line two" in notes and "line five" not in notes

    _ready(store, _pdf(ws / "p.pdf", ["Cover page", "Second page text", "Third page text"]))
    pdf = read(path="p.pdf", at="2")
    assert pdf.startswith("Map of p.pdf: PDF, 3 pages.\nPages: p1 Cover page · p2 Second page text")
    assert "--- page 2 of 3 ---\nSecond page text" in pdf
    assert "Third page text" in read(path="p.pdf", at="p3")              # as the map writes it

    from PIL import Image

    Image.new("RGB", (40, 30), "red").save(ws / "dot.png")
    image = read(path="dot.png")
    assert image["content"][0]["text"].startswith("Map of dot.png: image, 40x30 PNG, ")
    assert "image" in image["content"][1]


def test_an_argument_that_does_not_fit_the_type_says_what_does(env) -> None:
    ws, store, tool, _ = env
    read = tool()
    (ws / "a.txt").write_text("x\n")
    _ready(store, _pdf(ws / "p.pdf", ["one"]))
    from PIL import Image

    Image.new("RGB", (4, 4)).save(ws / "i.png")
    assert 'at="40-80"' in text_of(read(path="a.txt", at="page two"))
    assert "Excel workbook or a CSV" in text_of(read(path="p.pdf", sql="SELECT 1"))
    assert "search works on text" in text_of(read(path="i.png", search="red"))


def test_fields_keeps_only_values_in_each_file_and_saves_a_table_to_reference(env) -> None:
    """A table from many files: the model retyped values and typed wrong totals (2026-11-12)."""
    ws, store, tool, drafts = env
    folder = ws / "inv"
    folder.mkdir()
    for n, vendor, amount in ((1, "Northwind", "1,200.00"), (2, "Brightline", "$900.50"), (3, "Acme", "1,000.00")):
        (folder / f"inv{n}.txt").write_text(f"Invoice number: INV-730{n}\nFrom: {vendor}\nAmount due: {amount}\n")

    def answer(prompt: str) -> dict:
        number = prompt.split("Invoice number: ")[1].split("\n")[0]
        vendor = "Invented Ltd" if "INV-7302" in prompt else prompt.split("From: ")[1].split("\n")[0]
        return {"invoice number": number, "vendor": vendor, "amount due": prompt.split("Amount due: ")[1].split("\n")[0]}

    out = tool(Script(answer))(path="inv", fields=["invoice number", "vendor", "amount due"])
    assert "Saved as inv_fields.csv" in out and "Totals added by code: amount due 3,100.50" in out
    assert 'vendor "Invented Ltd" is not in the file' in out                      # invented: left empty
    assert "invoice number" not in out.split("Totals added by code:")[1].split(".")[0]   # INV-7301 is not money
    rows = (ws / "inv_fields.csv").read_text().splitlines()
    assert rows[0] == "file,invoice number,vendor,amount due" and rows[2] == "inv2.txt,INV-7302,,900.50"

    from agent.tools.writing.create_file import document_tools

    create = document_tools(tool_context(ws, store, drafts=drafts))["create_file"]
    create(path="total.md", content='{{inv_fields.csv sql: SELECT ROUND(SUM("amount due"), 2) AS total FROM inv_fields}}')
    assert "3100.5" in (ws / "total.md").read_text()                                 # copied by code, not retyped
    pattern = tool(Script(answer))(path="inv/*.txt", fields=["vendor"])
    assert "Read 3 files" in pattern


def test_against_lists_every_change_and_the_properties_that_differ(env) -> None:
    ws, store, tool, _ = env
    read = tool()
    _docx(ws / "v1.docx")
    _docx(ws / "v2.docx", payment="45 days", price="4.50")
    out = read(path="v2.docx", against="v1.docx")
    assert out.startswith("Changes from v1.docx to v2.docx: 2 in the content.")
    assert '[Terms] "Payment is due in 30 days." became "Payment is due in 45 days."' in out
    assert '2. [Terms] "| Bolt | 4.00 |" became "| Bolt | 4.50 |"' in out

    (ws / "a.txt").write_text("\n".join(f"line {i}" for i in range(100)))
    (ws / "b.txt").write_text("\n".join(f"line {i}" + (" changed" if i % 2 else "") for i in range(100)))
    many = read(path="b.txt", against="a.txt")
    assert "50 in the content; showing 1-40" in many and 'at="41-80"' in many and "[line 2]" in many
    assert "41. [line 82]" in read(path="b.txt", against="a.txt", at="41-80")

    from PIL import Image

    Image.new("RGB", (10, 10)).save(ws / "i1.png")
    Image.new("RGB", (20, 10)).save(ws / "i2.png")
    pic = read(path="i2.png", against="i1.png")
    assert "different files" in pic and "dimensions: 10x10 -> 20x10" in pic


def test_a_trimmed_read_keeps_its_map_and_the_call_that_made_it() -> None:
    from agent.harness.trim import trim

    def turn(n: int, text: str) -> list[dict]:
        return [{"role": "user", "content": [{"text": f"question {n}"}]},
                {"role": "assistant", "content": [{"toolUse": {"toolUseId": f"t{n}", "name": "read_file",
                                                               "input": {"path": "r.docx", "at": "2"}}}]},
                {"role": "user", "content": [{"toolResult": {"toolUseId": f"t{n}", "status": "success",
                                                             "content": [{"text": text}]}}]},
                {"role": "assistant", "content": [{"text": f"answer {n}"}]}]

    the_map = "Map of r.docx: Word document, 40 paragraphs in 2 sections.\nSections: 1 Review · 2 Terms"
    messages = turn(0, the_map + "\n\n" + "x" * 30_000) + turn(1, "y" * 30_000) + turn(2, "z" * 30_000)
    assert trim(messages, 70_000) == 1
    stub = messages[2]["content"][0]["toolResult"]["content"][0]["text"]
    assert stub.startswith(the_map + "\n[Earlier result of read_file(")
    assert json.dumps("r.docx") in stub and 'at="2"' in stub and len(stub) < 400


def _read_on(read, path: str, at: str = "") -> str:
    """Every read of a file, each made with the call the one before it named."""
    out, calls = [], []
    while at not in calls:
        calls.append(at)
        result = read(path=path, at=at)
        assert isinstance(result, str), text_of(result)
        out.append(result)
        named = re.search(r'[Rr]ead on(?::| with) read_file\(path="[^"]+", at="([^"]+)"\)', result)
        if not named:
            return "\n".join(out)
        at = named[1]
        assert len(calls) < 60
    raise AssertionError(f"read on goes round: {calls[-3:]} -> {at}")


def _long_docx(path: Path) -> Path:
    from docx import Document

    d = Document()
    d.add_heading("Terms", 1)
    for i in range(120):
        d.add_paragraph(f"Clause number {i} " + "says a good deal about nothing. " * 9)
        d.add_paragraph("")                                 # empty paragraphs count in the ids
    d.add_heading("Prices", 1)
    t = d.add_table(rows=400, cols=3)
    for r, row in enumerate(t.rows):
        for c, cell in enumerate(row.cells):
            cell.text = f"head{c}" if r == 0 else f"item-{r} part number {c} of the list"
    d.add_paragraph("The last word.")
    d.save(str(path))
    return path


def test_a_long_word_file_is_read_to_its_end_by_the_calls_it_names(env) -> None:
    """A table of 400 rows was never shown, and a long section ended at its 35th paragraph."""
    ws, store, tool, _ = env
    read = tool()
    _ready(store, _long_docx(ws / "long.docx"))
    first = read(path="long.docx")
    assert "section 1 of 2. Still unread: the rest of it and sections 2;" in first
    whole = _read_on(read, "long.docx")
    assert all(f"Clause number {i} " in whole for i in range(120))
    assert all(f"| item-{r} part" in whole and f"[r{r + 1}]" in whole for r in range(1, 400)) and "The last word." in whole
    assert "| head0 | head1 | head2 |\n|---|---|---|\n| item-297" in read(path="long.docx", at="t1.r298")   # under its header
    found = read(path="long.docx", search="item-389")
    assert "| item-389 part" in found and "[r390]" in found and "| head0" in found
    assert "[r391]" not in found                       # "item" is in every row: only the best rows are the answer
    assert 'Still unread: rows 2-389, 391-400; open one with read_file(path="long.docx", at="t1.r400")' in found
    for wrong in ("t9", "t1.r900", "b9999"):
        assert f"no {wrong} in long.docx" in text_of(read(path="long.docx", at=wrong))


def test_a_picture_is_read_on_from_by_its_own_id(env) -> None:
    from docx import Document
    from PIL import Image

    ws, store, tool, _ = env
    Image.new("RGB", (80, 80), "navy").save(ws / "dot.png")
    d = Document()
    d.add_paragraph("long " * 6000).add_run().add_picture(str(ws / "dot.png"))
    d.add_paragraph("After the picture.")
    d.save(str(ws / "pic.docx"))
    _ready(store, ws / "pic.docx")
    assert "After the picture." in _read_on(tool(), "pic.docx")


def test_word_ids_are_the_places_in_the_file_itself(env) -> None:
    """What the model reads is what a tool that writes would be told: the n-th paragraph and row."""
    from docx import Document

    ws, store, _, _ = env
    path = _long_docx(ws / "long.docx")
    _ready(store, path)
    d = Document(str(path))
    blocks = store.blocks(store.identify(path))
    assert len(blocks) > 100
    for b in blocks:
        number = int(b["id"][1:]) - 1
        if b["kind"] == "table":
            rows = [ln.split("\n")[0].split(" |")[:-1] for ln in word._rows(b)]
            assert rows == [[f"{'|' * (n == 0)} {c.text}" for n, c in enumerate(r.cells)] for r in d.tables[number].rows]
        else:
            assert d.paragraphs[number].text.strip() == b["text"]


def test_a_dense_pdf_page_is_read_to_its_end(env) -> None:
    """The end of a page longer than a read was dropped, and the next call went to the next page."""
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate

    ws, store, _, _ = env
    small = getSampleStyleSheet()["BodyText"].clone("small", fontSize=4, leading=4.5)
    SimpleDocTemplate(str(ws / "dense.pdf"), topMargin=20, bottomMargin=20).build(
        [Paragraph(f"Rule {i} " + "is written in very small print indeed. " * 5, small) for i in range(110)])
    _ready(store, ws / "dense.pdf")
    read = read_file_tool(tool_context(ws, store, budget=6000))
    first = read(path="dense.pdf", at="1")
    assert "Still unread: the rest of page 1" in first and 'at="p1.' in first
    whole = _read_on(read, "dense.pdf")
    assert all(f"Rule {i} " in whole for i in range(110))
    assert "ends before" in text_of(read(path="dense.pdf", at="p1.900"))

    _ready(store, _pdf(ws / "three.pdf", ["a" * 60, "b" * 60, "c" * 60, "d" * 60]))
    some = read_file_tool(tool_context(ws, store, budget=200))(path="three.pdf", at="1-3")
    assert "three.pdf: pages 1-2 of 4; page 3, also asked for, comes with the next read." in some and 'at="3-4"' in some


def test_the_map_covers_the_whole_file_whatever_its_length() -> None:
    from agent.tools.reading.base import MAP_CHARS, contents

    pages = contents([(1, f"p{p} The heading of this very page") for p in range(1, 301)])
    shown = [int(p) for p in re.findall(r"p(\d+) ", pages)]
    assert shown[0] == 1 and shown[-1] == 300 and max(b - a for a, b in zip(shown, shown[1:], strict=False)) < 20
    assert "of 300 shown, from the whole file" in pages and len(pages) < MAP_CHARS + 60
    book = [(lv, t) for c in range(1, 13) for lv, t in [(1, f"Chapter {c}"), *[(2, f"{c}.{s} a section title") for s in range(9)]]]
    chapters = contents(book)
    assert all(f"Chapter {c}" in chapters for c in range(1, 13)) and "a section title" not in chapters
    assert contents([(1, "One"), (2, "Two")]) == "One · Two"
