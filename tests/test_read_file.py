"""read_file (agent/tools/reading/read_file.py): one reader for every type, the file's map, fields and against.

The model is a script where one is asked (fields). What is tested is what code
guarantees: every type reaches its reader with `at` in that reader's terms; the map
says what the file holds, once a turn, and survives trimming; a value not in its
file is never kept and is never retyped; every change between versions is listed.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from helpers import text_of

from agent.ingest.store import IngestStore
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
        return read_file_tool(store, "c1", lambda p: Path(p) if Path(p).is_absolute() else ws / p, lambda p: p.name,
                              ws, True, ask, place_new=lambda p: ws / p, drafts=drafts)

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
    assert "Sections: 1 Review · 2 Terms" in first and "[b2] We reviewed the suppliers." in first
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
    assert "cannot be searched" in text_of(read(path="i.png", search="red"))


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

    create = document_tools(ws, lambda p: p.name, lambda p: ws / p, store, "c1", drafts)["create_file"]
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
