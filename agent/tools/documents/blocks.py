"""Edits addressed by what the readers print: a Word block id, a spreadsheet cell.

The baseline's edits failed 7 of 8 times (decisions.md, 2026-11-03) because
the reader showed a table row as `| Brightline | 9.85 | 23 days |` and the
edit tool matched text within one cell, and because no tool could change a
number in a spreadsheet. Here the model names the place (`t1.r3.c3`, `Mar!B2`)
and the new content, or moves whole blocks (`section 3`, `b6-b9`) with their
formatting: reordering a document by retyping it lost its styles, and refusing
the retype left no way to reorder at all (2026-12-17).

Ids follow agent/ingest/parse.py: `b12` is the 12th paragraph directly in the
document body (empty ones counted), `t1` the first body table, its rows and
cells counted from 1 the way python-docx lists them, and a section is numbered
from the headings as the outline numbers it. Every id in one call names a block
of the version that was read: all are found first, then all are changed.
"""

from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Any

from agent.tools.documents.base import DocumentError
from agent.tools.documents.xlsx import _as_text, _cell_value

#: A Word address `old` may be: a paragraph, a range of blocks, a table, a table cell.
DOCX_ADDRESS = re.compile(r"b\d+(?:\s*-\s*b?\d+)?|t\d+(?:\.r\d+\.c\d+)?", re.I)
#: A cell `old` may be in a workbook. shortcut: upper-case letters only, so a word like "q1" stays text;
#: a text "Q1" in a workbook is taken as the cell -- if that bites, ask for the sheet name too.
XLSX_CELL = re.compile(r"(?:(?P<sheet>'[^']+'|[^!\s]+)!)?(?P<cell>[A-Z]{1,3}[0-9]{1,7})")
_SECTION = re.compile(r"section\s*([\d.]+)", re.I)


def _set_text(paragraph: Any, text: str) -> None:
    """New text in the paragraph's first run, so it keeps that run's formatting.
    The other runs are emptied, not removed: a run can hold a picture."""
    runs = paragraph.runs
    if not runs:
        paragraph.add_run(text)
        return
    runs[0].text = text
    for run in runs[1:]:
        run.text = ""


def _numbered(doc: Any) -> list[tuple[str, Any]]:
    """(id, element) for every body paragraph and table, in order, as parse.py counts them."""
    out: list[tuple[str, Any]] = []
    p = t = 0
    for child in doc.element.body.iterchildren():
        if child.tag.endswith("}p"):
            p += 1
            out.append((f"b{p}", child))
        elif child.tag.endswith("}tbl"):
            t += 1
            out.append((f"t{t}", child))
    return out


def _sections(doc: Any, numbered: list[tuple[str, Any]]) -> dict[str, tuple[int, int]]:
    """Section number -> (first, last) index into `numbered`: its heading to the block before the
    next heading of the same or a higher level. Numbered as `parse.docx_blocks` numbers them."""
    from docx.text.paragraph import Paragraph

    from agent.ingest.parse import _level

    heads: list[tuple[str, int, int]] = []          # (section, level, index)
    counters: list[int] = []
    for i, (bid, el) in enumerate(numbered):
        if not bid.startswith("b"):
            continue
        par = Paragraph(el, doc)
        if not par.text.strip() or (par.style is not None and par.style.name == "Title"):
            continue
        if level := _level(par):
            counters = (counters + [0] * level)[:level]
            counters[-1] += 1
            heads.append((".".join(map(str, counters)), level, i))
    out: dict[str, tuple[int, int]] = {}
    for n, (section, level, i) in enumerate(heads):
        end = next((j for _s, lv, j in heads[n + 1:] if lv <= level), len(numbered))
        out[section] = (i, end - 1)
    return out


def _span(doc: Any, numbered: list[tuple[str, Any]], spec: str) -> list[Any]:
    """The elements `spec` names: "b6", "b6-b9", "t1" or "section 3"."""
    ids = [i for i, _el in numbered]
    if m := _SECTION.fullmatch(spec.strip()):
        sections = _sections(doc, numbered)
        if m[1].rstrip(".") not in sections:
            raise DocumentError(f"no section {m[1]}: the sections are {', '.join(sections) or 'none (no headings)'}.")
        first, last = sections[m[1].rstrip(".")]
        return [el for _i, el in numbered[first:last + 1]]
    s = re.sub(r"\s+", "", spec.lower())
    m = re.fullmatch(r"b(\d+)-b?(\d+)", s)
    a, b = (f"b{m[1]}", f"b{m[2]}") if m else (s, s)
    for one in (a, b):
        if one not in ids:
            paragraphs = sum(1 for i in ids if i.startswith("b"))
            raise DocumentError(f"no block {one}: paragraphs are b1-b{paragraphs}"
                                + (f", tables t1-t{len(ids) - paragraphs}." if len(ids) > paragraphs else "."))
    i, j = sorted((ids.index(a), ids.index(b)))
    return [el for _i, el in numbered[i:j + 1]]


def _replace_paragraph(paragraph: Any, text: str) -> None:
    """The paragraph's text, or several paragraphs in its style for several lines; none for ""."""
    from docx.text.paragraph import Paragraph

    lines = text.replace("\\n", "\n").split("\n")
    if not text.strip():
        paragraph._p.getparent().remove(paragraph._p)
        return
    _set_text(paragraph, lines[0])
    after = paragraph._p
    for line in lines[1:]:
        clone = copy.deepcopy(paragraph._p)
        runs = clone.findall("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}r")
        for r in runs[1:]:                           # one run: its formatting, never a copied picture
            clone.remove(r)
        added = Paragraph(clone, paragraph._parent)
        for r in added.runs[:1]:
            for part in list(r._r):
                if not part.tag.endswith(("}t", "}rPr")):     # a picture, a tab, a break
                    r._r.remove(part)
        _set_text(added, line)
        after.addnext(clone)
        after = clone


def edit_docx_blocks(src: Path, dst: Path, edits: list[tuple[str, str]], move: str = "", before: str = "") -> list[str]:
    """Each (address, new text) applied, then `move` put before `before` ("end": at the end). Returns
    what was done, a line each."""
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    doc = Document(str(src))
    numbered = _numbered(doc)
    by_id = dict(numbered)
    done: list[str] = []
    plan: list[tuple[str, Any, str]] = []            # every place found before anything changes
    for address, text in edits:
        a = re.sub(r"\s+", "", address.lower())
        if m := re.fullmatch(r"t(\d+)\.r(\d+)\.c(\d+)", a):
            t, r, c = (int(g) for g in m.groups())
            if f"t{t}" not in by_id:
                raise DocumentError(f"no table t{t}: the document has {sum(1 for i in by_id if i[0] == 't')} table(s).")
            rows = Table(by_id[f"t{t}"], doc).rows
            if not 1 <= r <= len(rows):
                raise DocumentError(f"no row r{r} in t{t}: rows are r1-r{len(rows)}.")
            cells = rows[r - 1].cells
            if not 1 <= c <= len(cells):
                raise DocumentError(f"no column c{c} in t{t}: columns are c1-c{len(cells)}.")
            plan.append(("cell", cells[c - 1], text))
        elif re.fullmatch(r"b\d+", a):
            plan.append(("para", Paragraph(_span(doc, numbered, a)[0], doc), text))
        else:
            if text.strip():
                raise DocumentError(f'{address} is several blocks or a table: give new="" to delete it, '
                                    "or a paragraph or cell id to change its text.")
            plan.append(("delete", _span(doc, numbered, a), ""))
    moving = _span(doc, numbered, move) if move.strip() else []
    anchor = None
    if moving and before.strip().lower() not in ("", "end"):
        target = _span(doc, numbered, before)[0]
        if any(target is el for el in moving):
            raise DocumentError(f"{before} is inside {move}: give a place outside what moves.")
        anchor = target
    elif moving and not before.strip():
        raise DocumentError('give before: the block or section to put it in front of, e.g. before="section 2", '
                            'or before="end".')

    for kind, place, text in plan:
        if kind == "cell":
            old = place.text
            first, *rest = place.paragraphs
            _set_text(first, text)
            for p in rest:
                p._p.getparent().remove(p._p)
            done.append(f'cell: "{old[:80]}" -> "{text[:80]}"')
        elif kind == "para":
            old = place.text
            _replace_paragraph(place, text)
            done.append(f'paragraph "{old[:80]}" ' + (f'-> "{text[:120]}"' if text.strip() else "deleted"))
        else:
            for el in place:
                el.getparent().remove(el)
            done.append(f"{len(place)} block(s) deleted")
    if moving:
        body = doc.element.body
        for el in moving:
            if anchor is not None:
                anchor.addprevious(el)
            else:                                    # the end: before the section properties, which stay last
                sect = body.find("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}sectPr")
                (sect.addprevious(el) if sect is not None else body.append(el))
        done.append(f"{move.strip()} ({len(moving)} block(s)) moved "
                    + ("to the end" if anchor is None else f"before {before.strip()}"))
    doc.save(str(dst))
    return done


def set_xlsx_cells(src: Path, dst: Path, cells: list[tuple[str, str]]) -> list[str]:
    """Each (cell, value) set; a number becomes a number, text starting with `=` stays text
    (formula injection). Returns what was done, a line each."""
    from openpyxl import load_workbook

    wb = load_workbook(str(src), keep_vba=src.suffix.lower() == ".xlsm")
    done: list[str] = []
    for cell, value in cells:
        m = XLSX_CELL.fullmatch(cell.strip())
        if not m:
            raise DocumentError(f"{cell!r} is not a cell. Give one like B2 or Mar!B2.")
        name = (m["sheet"] or "").strip("'")
        if name and name not in wb.sheetnames:
            raise DocumentError(f"no sheet {name!r}. Sheets: {', '.join(wb.sheetnames)}.")
        ws = wb[name] if name else wb.worksheets[0]
        target = ws[m["cell"]]
        old = target.value
        target.value = _cell_value(value)
        _as_text(target)
        done.append(f"{ws.title}!{m['cell']}: {old!r} -> {target.value!r}")
    wb.save(str(dst))
    return done


__all__ = ["DOCX_ADDRESS", "XLSX_CELL", "edit_docx_blocks", "set_xlsx_cells"]
