"""Word: writing a document from blocks, and checking it."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

from agent.tools.writing.images import _image_size
from agent.tools.writing.markdown import Block, Run, plain, runs_on


def _link(paragraph: Any, run: Any, url: str) -> None:
    """The run as a link to `url`."""
    from docx.opc.constants import RELATIONSHIP_TYPE as RT
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import RGBColor

    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), paragraph.part.relate_to(url, RT.HYPERLINK, is_external=True))
    run.font.color.rgb, run.font.underline = RGBColor(0x05, 0x63, 0xC1), True
    link.append(run._r)
    paragraph._p.append(link)


def _numbering(doc: Any, style: Any, start: int) -> int:
    """A new list in `style`'s look that counts from `start`: Word goes on counting in the old one."""
    root = doc.part.numbering_part.element
    look = root.num_having_numId(style.element.pPr.numPr.numId.val).abstractNumId.val
    num = root.add_num(look)
    num.add_lvlOverride(ilvl=0).add_startOverride(start)
    return num.numId


def _write_docx(blocks: list[Block], path: Path, title: str | None) -> dict[str, Any]:
    from docx import Document
    from docx.shared import Inches, Mm, Pt

    doc = Document()
    page = doc.sections[0]
    page.page_width, page.page_height = Mm(210), Mm(297)
    if title:
        doc.core_properties.title = title

    def add_runs(paragraph: Any, runs: list[Run]) -> None:
        for r in runs:
            run = paragraph.add_run(r.text)
            run.bold = r.bold or None
            run.italic = r.italic or None
            run.font.strike = r.strike or None
            if r.code:
                run.font.name = "Consolas"
                run.font.size = Pt(10)
            if r.link:
                _link(paragraph, run, r.link)

    numbered: dict[int, int] = {}      # each list -> its numbering in Word
    counts = {"headings": 0, "paragraphs": 0, "list_items": 0, "tables": 0, "images": 0}
    for b, after in zip(blocks, [*blocks[1:], None], strict=True):
        if b.kind == "image":
            w, _ = _image_size(Path(b.text))
            doc.add_picture(b.text, width=Inches(min(6.3, w / 96)))
            if plain(b.runs).strip():
                cap = doc.add_paragraph(style="Caption") if "Caption" in [s.name for s in doc.styles] \
                    else doc.add_paragraph()
                cap.add_run(plain(b.runs)).italic = True
            counts["images"] += 1
        elif b.kind == "heading":
            p = doc.add_heading("", level=b.level)
            p.paragraph_format.keep_with_next = runs_on(b, after)
            add_runs(p, b.runs)
            counts["headings"] += 1
        elif b.kind in ("para", "quote"):
            p = doc.add_paragraph(style="Quote" if b.kind == "quote" else None)
            add_runs(p, b.runs)
            counts["paragraphs"] += 1
        elif b.kind == "item":
            base = "List Number" if b.ordered else "List Bullet"
            style = base if b.level == 0 else f"{base} {min(b.level + 1, 3)}"
            p = doc.add_paragraph(style=style)
            if b.ordered:
                if b.list_id not in numbered:
                    numbered[b.list_id] = _numbering(doc, p.style, b.number)
                p._p.get_or_add_pPr().get_or_add_numPr().get_or_add_numId().val = numbered[b.list_id]
            add_runs(p, b.runs)
            counts["list_items"] += 1
        elif b.kind == "code":
            p = doc.add_paragraph()
            run = p.add_run(b.text)
            run.font.name = "Consolas"
            run.font.size = Pt(9.5)
        elif b.kind == "hr":
            doc.add_paragraph("―" * 30)
        elif b.kind == "table" and b.rows:
            width = max(len(r) for r in b.rows)
            table = doc.add_table(rows=len(b.rows), cols=width)
            table.style = "Table Grid"
            for ri, cells in enumerate(b.rows):
                for ci in range(width):
                    p = table.cell(ri, ci).paragraphs[0]
                    runs = cells[ci] if ci < len(cells) else []
                    if ri == 0:
                        runs = [replace(r, bold=True) for r in runs]
                    add_runs(p, runs)
            counts["tables"] += 1
    doc.save(str(path))
    return counts


def _check_docx(path: Path) -> None:
    from docx import Document

    Document(str(path))
