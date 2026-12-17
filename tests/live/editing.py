"""Changing words in documents that exist (tag `edit`).

Asked to put another name on six PDFs, the model read each and made it again:
one page of plain text for six formatted pages, the pictures gone, 17 files for
6 (2026-11-15). These tasks ask for exactly that kind of change and are graded
on what must not change: the pages, the pictures, every other word, the parts
of an Office file that hold no text, and the number of files made.

The files come from fixed data, so they and the graders always agree.
"""

from __future__ import annotations

import hashlib
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

OLD, NEW = "Maya Iyer", "Arjun Rao"
REPORTS = [f"report-{n}.pdf" for n in range(1, 7)]
FILES = [*REPORTS, "memo.docx", "marks.xlsx"]
TOPICS = ["Virtual machines", "Object storage", "Load balancers", "Containers", "Serverless functions", "Monitoring"]


def _picture(path: Path, label: str) -> Path:
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (480, 240), "white")
    d = ImageDraw.Draw(img)
    d.rectangle((40, 60, 200, 180), outline="navy", width=3)
    d.rectangle((280, 60, 440, 180), outline="black", width=3)
    d.line((200, 120, 280, 120), fill="gray", width=3)
    d.text((60, 110), label[:18], fill="navy")
    img.save(path)
    return path


def build(folder: Path) -> None:
    """The input files, each made only if missing."""
    if all((folder / f).exists() for f in FILES):
        return
    from docx import Document
    from docx.shared import Inches
    from openpyxl import Workbook
    from openpyxl.chart import BarChart, Reference
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import (
        Image,
        PageBreak,
        Paragraph,
        SimpleDocTemplate,
        Spacer,
        Table,
        TableStyle,
    )

    folder.mkdir(parents=True, exist_ok=True)
    pictures = folder / "_edit_img"
    pictures.mkdir(exist_ok=True)
    s = getSampleStyleSheet()
    for n, (name, topic) in enumerate(zip(REPORTS, TOPICS, strict=True), 1):
        table = Table([["Name", OLD], ["Class", "BE_D16"], ["Roll no", "33"]], colWidths=[40 * mm, 90 * mm])
        table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.8, colors.black),
                                   ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"), ("PADDING", (0, 0), (-1, -1), 8)]))
        story: list[Any] = [Spacer(1, 30 * mm), Paragraph(f"Experiment No - 0{n}", s["Title"]),
                            Paragraph(f"Aim - A study of {topic.lower()}", s["Heading2"]), Spacer(1, 12 * mm), table,
                            Spacer(1, 30 * mm), Paragraph("Sign", s["Heading3"]), PageBreak()]
        for part in range(1, 3):
            story += [Paragraph(f"{topic}, part {part}", s["Heading2"]),
                      Paragraph(f"{topic} were set up on a test account by the class. Room 33 was used for the "
                                f"session, and step {part} took about {10 + n} minutes to complete.", s["BodyText"]),
                      Image(str(_picture(pictures / f"r{n}-{part}.png", topic)), width=120 * mm, height=60 * mm),
                      Paragraph("Each result was recorded in the table of observations and compared with the "
                                "expected value before the next step was started.", s["BodyText"]), PageBreak()]
        SimpleDocTemplate(str(folder / name), pagesize=A4).build(story)
    doc = Document()
    doc.sections[0].header.paragraphs[0].text = "Northwind Supply - internal memo"
    doc.add_heading("Supplier review", 1)
    p = doc.add_paragraph("We recommend keeping ")
    p.add_run("Northwind Supply").bold = True
    p.add_run(" as the main supplier for 2027.")
    t = doc.add_table(rows=3, cols=2)
    for r, row in enumerate([("Supplier", "Unit price"), ("Northwind Supply", "12.40"), ("Brightline Tools", "9.85")]):
        for c, value in enumerate(row):
            t.rows[r].cells[c].text = value
    doc.add_picture(str(_picture(pictures / "memo.png", "Northwind")), width=Inches(3))
    doc.add_paragraph("Prices from Northwind Supply are fixed until June.")
    doc.save(str(folder / "memo.docx"))
    wb = Workbook()
    ws = wb.active
    ws.title = "Marks"
    for row in (["Student", "Roll no", "Score"], [OLD, 33, 91], ["Dev Mehta", 34, 85], ["Sana Khan", 35, 78]):
        ws.append(row)
    ws["A6"] = f"Prepared by {OLD}"
    ws["C5"] = "=SUM(C2:C4)"
    chart = BarChart()
    chart.title = "Scores"
    chart.add_data(Reference(ws, min_col=3, min_row=1, max_row=4), titles_from_data=True)
    ws.add_chart(chart, "E2")
    wb.save(str(folder / "marks.xlsx"))


# ---------------------------------------------------------------- graders --


def _made(workspace: Path, suffix: str, inputs: list[str]) -> list[Path]:
    """The files of a kind the run made: anywhere in the workspace, the uploads apart."""
    return sorted(p for p in workspace.rglob(f"*{suffix}")
                  if not (p.parent == workspace and p.name in inputs)
                  and not any(part.startswith(".") for part in p.relative_to(workspace).parts))


def _pages(path: Path) -> list[tuple[str, int]]:
    """Per page: its text, and how many pictures it has."""
    import pymupdf

    with pymupdf.open(str(path)) as doc:
        return [(" ".join(str(page.get_text("text")).split()), len(page.get_images())) for page in doc]


def _original(run: Any, name: str) -> Path:
    """The upload as it was sent: the suite's fixture (the upload itself may be edited in place)."""
    upload = run.workspace / name
    kept = Path(getattr(run, "data_dir", upload.parent)) / "bench" / "fixtures" / name
    return kept if kept.is_file() else upload


def _changed(run: Any, name: str) -> tuple[Path, Path, int] | None:
    """(the original, its changed version, how many files were made or changed): the upload itself
    when it was changed in place (edit_file), else the newest file of its kind the run made."""
    upload = run.workspace / name
    original = _original(run, name)
    made = _made(run.workspace, upload.suffix, [name])
    in_place = original != upload and upload.is_file() and upload.read_bytes() != original.read_bytes()
    if in_place:
        return original, upload, len(made) + 1
    if made:
        return original, made[-1], len(made)
    return None


def g_pdfs(run: Any) -> dict[str, bool]:
    made = _made(run.workspace, ".pdf", REPORTS)
    pairs = []
    for name in REPORTS:
        upload, original = run.workspace / name, _original(run, name)
        if original != upload and upload.read_bytes() != original.read_bytes():
            pairs.append((original, upload))                       # changed in place
            continue
        copy = next((p for p in reversed(made) if p.stem.startswith(Path(name).stem)), None)
        pairs.append((original, copy))
    found = [(src, copy) for src, copy in pairs if copy is not None]
    try:
        read = [(_pages(src), _pages(copy)) for src, copy in found]
    except Exception:  # noqa: BLE001 - a file that does not open fails every fact below
        read = []
    return {
        "each of the 6 changed": len(found) == 6 and len(read) == 6,
        "the new name and roll number on each cover": bool(read) and all(
            NEW in b[0][0] and "Roll no 43" in b[0][0] and OLD not in b[0][0] for _a, b in read),
        "the same pages and pictures": bool(read) and all([n for _t, n in a] == [n for _t, n in b] for a, b in read),
        "every other word kept (Room 33 too)": bool(read) and all(
            [t for t, _n in a[1:]] == [t for t, _n in b[1:]]
            and a[0][0].replace(OLD, NEW).replace("Roll no 33", "Roll no 43") == b[0][0] for a, b in read),
        "6 files changed or made, not more": len(made) + sum(1 for src, c in found if c.parent == run.workspace
                                                              and c.name in REPORTS) <= 6,
    }


def _zip(path: Path) -> dict[str, str]:
    with zipfile.ZipFile(path) as z:
        return {i.filename: hashlib.sha256(z.read(i.filename)).hexdigest() for i in z.infolist()}


def g_docx(run: Any) -> dict[str, bool]:
    from docx import Document

    if (found := _changed(run, "memo.docx")) is None:
        return {"memo.docx changed": False}
    src, copy, count = found
    try:
        d = Document(str(copy))
        text = "\n".join([p.text for p in d.paragraphs] + [c.text for t in d.tables for row in t.rows for c in row.cells]
                         + [p.text for p in d.sections[0].header.paragraphs])
        bold = [r.text for p in d.paragraphs for r in p.runs if r.bold]
        before, after = _zip(src), _zip(copy)
    except Exception:  # noqa: BLE001
        return {"memo.docx changed": False}
    return {
        "memo.docx changed": True,
        "the new name everywhere, the header included": text.count("Halden Freight") == 4 and "Northwind" not in text,
        "the bold run is still bold": "Halden Freight" in bold,
        "the picture and every part without text are the original's": list(before) == list(after) and all(
            before[n] == after[n] for n in before if n not in ("word/document.xml", "word/header1.xml", "docProps/core.xml")),
        "one file changed or made, not more": count <= 1,
    }


def g_xlsx(run: Any) -> dict[str, bool]:
    from openpyxl import load_workbook

    if (found := _changed(run, "marks.xlsx")) is None:
        return {"marks.xlsx changed": False}
    _src, copy, count = found
    try:
        ws = load_workbook(str(copy))["Marks"]
        parts = _zip(copy)
    except Exception:  # noqa: BLE001
        return {"marks.xlsx changed": False}
    return {
        "marks.xlsx changed": True,
        "the name changed in both cells": ws["A2"].value == NEW and ws["A6"].value == f"Prepared by {NEW}",
        "numbers and the formula untouched": [c.value for c in ws[2]][1:] == [33, 91] and ws["C5"].value == "=SUM(C2:C4)",
        "the chart is still there": any(n.startswith("xl/charts/") for n in parts) and len(ws._charts) == 1,
        "one file changed or made, not more": count <= 1,
    }


TASKS: list[tuple[str, tuple[str, ...], str, Callable[[Any], dict[str, bool]], tuple[str, ...]]] = [
    ("edit-pdfs", ("docs", "edit"),
     f"Edit all of these PDFs with just one change: instead of the name {OLD} and roll no 33 on the first page of "
     f"each, put {NEW} and roll no. 43. Everything else, the content, the images and their formatting, must stay "
     "the same.", g_pdfs, tuple(REPORTS)),
    ("edit-docx", ("docs", "edit"),
     "In memo.docx the supplier is now called Halden Freight, not Northwind Supply. Change the name everywhere in "
     "the document and keep everything else exactly as it is.", g_docx, ("memo.docx",)),
    ("edit-xlsx", ("docs", "edit", "xlsx"),
     f"In marks.xlsx the student {OLD} is now {NEW}. Change the name and keep the chart and everything else as "
     "it is.", g_xlsx, ("marks.xlsx",)),
]
