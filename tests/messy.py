"""Word files the way people make them: titles that are only larger type, typed bullets, tabs, blank lines for
spacing, merged cells, half-used heading styles, a text box, a content control. For the converter's tests and
the live edit tasks."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from docx import Document
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Pt


def _line(doc: Any, *parts: tuple[str, str], size: float | None = None, style: str | None = None) -> Any:
    """A paragraph of (text, looks) runs; looks: b, i, s, each a letter."""
    p = doc.add_paragraph(style=style)
    for text, looks in parts:
        run = p.add_run(text)
        run.bold, run.italic, run.font.strike = "b" in looks or None, "i" in looks or None, "s" in looks or None
        if size:
            run.font.size = Pt(size)
    return p


def _grid(doc: Any, rows: list[list[str]]) -> Any:
    table = doc.add_table(rows=len(rows), cols=len(rows[0]))
    table.style = "Table Grid"
    for r, cells in enumerate(rows):
        for c, text in enumerate(cells):
            table.cell(r, c).text = text
    return table


def club_report(path: Path) -> Path:
    """No heading style anywhere; one phrase split over runs; a merged title row; real and typed lists."""
    doc = Document()
    _line(doc, ("Robotics Club", "b"), size=22)
    _line(doc, ("Mon", "i"), ("thly Report", "i"), (" - ", "i"), ("August", "i"), size=16)
    doc.add_paragraph()
    _line(doc, ("Prepared by:", "b"), ("<Your Name>", ""))
    _line(doc, ("Club code:", "b"), ("RC7", ""))
    _line(doc, ("Faculty in charge:\t\t", ""), ("TBD", ""))
    doc.add_paragraph()
    _line(doc, ("What we did", "b"), size=15)
    _line(doc, ("We met ", ""), ("four", "b"), (" times and finished the ", ""), ("line follower", "s"), (" maze solver.", ""))
    for text in ("Soldered the motor board", "Tested both sensors", "Wrote the turning code"):
        doc.add_paragraph(text, style="List Bullet")
    doc.add_paragraph("•  Borrowed a multimeter from the physics lab")
    _line(doc, ("Money", "b"), size=15)
    table = _grid(doc, [["Spending in August", "", ""], ["Item", "Qty", "Cost"], ["Motors", "4", "1,240"],
                        ["Wheels", "8", "560"], ["Battery pack", "1", "890"]])
    table.cell(0, 0).merge(table.cell(0, 2))
    doc.add_paragraph()
    _line(doc, ("Next steps", "b"), size=15)
    for text in ("Book the lab for Saturday", "Order spare wheels", "Register for the city contest"):
        doc.add_paragraph(text, style="List Number")
    doc.add_paragraph()
    doc.add_paragraph("Signature")
    doc.add_paragraph("______________________")
    doc.save(str(path))
    return path


def lab_manual(path: Path) -> Path:
    """Heading styles used for text too, a cover in large type, a text box, a content control, a bad level."""
    doc = Document()
    for text, size in (("DEPARTMENT OF PHYSICS", 20.0), ("Lab Manual", 26.0), ("Batch: ____", 14.0), ("Instructor: Name here", 14.0)):
        _line(doc, (text, "b"), size=size).alignment = 1
    doc.add_paragraph()
    doc.add_heading("1. SAFETY", 1)
    doc.add_heading("(goggles; gloves; no food; no running)", 3)
    doc.add_heading("1.1 Before you start", 3)
    doc.add_paragraph("Read the sheet.\nCheck the wires.\nCall the instructor.")
    doc.add_heading("2. EXPERIMENTS", 1)
    for n, text in enumerate(("Ohm's law", "Pendulum", "Lens formula", "Specific heat"), 1):
        doc.add_heading(f"2.{n} {text}", 3)
        doc.add_heading("(aim; apparatus; table of readings; result)", 3)
    _grid(doc, [["Week", "Experiment", "Marks"], ["1", "Ohm's law", "10"], ["2", "Pendulum", ""], ["3", "", "10"]])
    control = parse_xml(f"<w:sdt {nsdecls('w')}><w:sdtContent><w:p><w:r><w:t>Submit the file before 5 pm on Friday."
                        "</w:t></w:r></w:p></w:sdtContent></w:sdt>")
    doc.element.body.insert(len(doc.element.body) - 1, control)
    p = doc.add_paragraph()
    p._p.append(parse_xml(f"<w:r {nsdecls('w')}><w:pict><w:txbxContent><w:p><w:r><w:t>Lab closes at 6 pm</w:t></w:r></w:p>"
                          "</w:txbxContent></w:pict></w:r>"))
    doc.save(str(path))
    return path


def offer_letter(path: Path) -> Path:
    """A letter: an address typed line by line, a link, a tracked insertion, blank lines, all in one odd size."""
    doc = Document()
    _line(doc, ("Brightpath Learning Pvt Ltd", "b"), size=19)
    for text in ("4th Floor, Orchid House", "Baner Road, Pune 411045", "Ref: BL/HR/2026/118", "Date: DD/MM/YYYY"):
        _line(doc, (text, ""), size=11.5)
    doc.add_paragraph()
    _line(doc, ("To,", ""), size=11.5)
    _line(doc, ("[Candidate Name]", "b"), size=11.5)
    doc.add_paragraph()
    _line(doc, ("Subject: Offer of internship", "b"), size=11.5)
    p = _line(doc, ("We are happy to offer you a ", ""), ("three month", "b"), (" internship. The stipend is Rs. 12,000 a month.", ""),
              size=11.5)
    p._p.append(parse_xml(f'<w:ins {nsdecls("w")} w:id="7" w:author="HR"><w:r><w:t xml:space="preserve"> Travel is paid.</w:t></w:r></w:ins>'))
    p = _line(doc, ("Details are on ", ""), size=11.5)
    link = parse_xml(f'<w:hyperlink {nsdecls("w", "r")} r:id="{p.part.relate_to("https://example.com/interns", LINK, is_external=True)}">'
                     "<w:r><w:t>our page</w:t></w:r></w:hyperlink>")
    p._p.append(link)
    _grid(doc, [["Start date", "TBD"], ["Reporting to", "Manager Name"], ["Location", "Pune | Remote"]])
    doc.add_paragraph()
    _line(doc, ("For Brightpath Learning", ""), size=11.5)
    _line(doc, ("____________________", ""), size=11.5)
    _line(doc, ("HR Head", "i"), size=11.5)
    doc.save(str(path))
    return path


LINK = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink"
ALL = {"club report.docx": club_report, "lab manual.docx": lab_manual, "offer letter.docx": offer_letter}


def words(path: Path) -> list[str]:
    """Every word drawn in the file's body, text boxes included, a merged cell once."""
    root = Document(str(path)).element.body
    out = []
    for p in root.iter(qn("w:p")):
        out.append("".join(("\n" if n.tag == qn("w:br") else "\t" if n.tag == qn("w:tab") else n.text or "")
                           for n in p.iter(qn("w:t"), qn("w:br"), qn("w:tab"))
                           if next(a for a in n.iterancestors(qn("w:p"))) is p))
    return " ".join(out).split()
