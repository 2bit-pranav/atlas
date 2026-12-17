"""Writing tools (agent/tools/documents/tool.py, blocks.py): addressed edits, moves, drafts."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from helpers import text_of

from agent.ingest.store import Store
from agent.tools.doc_reading import doc_read_tools
from agent.tools.documents.tool import document_tools


def _docx(path: Path) -> Path:
    from docx import Document

    d = Document()
    d.add_heading("Supplier review", 1)
    d.add_paragraph("Keep Northwind as the main supplier.")
    t = d.add_table(rows=3, cols=3)
    for r, row in enumerate([("Supplier", "Unit price", "Lead time"), ("Northwind", "12.40", "14 days"),
                             ("Brightline", "9.85", "23 days")]):
        for c, value in enumerate(row):
            t.rows[r].cells[c].text = value
    d.save(str(path))
    return path


def _xlsx(path: Path) -> Path:
    from openpyxl import Workbook

    wb = Workbook()
    for name, values in (("Jan", (1200, 3400.5)), ("Mar", (4100.5, 2950.25))):
        ws = wb.create_sheet(name)
        ws.append(["region", "revenue"])
        for region, v in zip(("North", "South"), values, strict=True):
            ws.append([region, v])
    wb.remove(wb["Sheet"])
    wb.save(str(path))
    return path


@pytest.fixture
def env(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    store = Store(tmp_path / "parsed")
    tools = document_tools(ws, lambda p: p.name, lambda p: ws / p, store, "c1")
    return SimpleNamespace(ws=ws, store=store, **tools)


def _owned(env, path: Path) -> None:
    sha = env.store.submit(path, "c1")
    assert sha and env.store.wait(sha, lambda e: e["status"] == "ready", 30)


def test_a_cell_id_changes_one_cell_and_nothing_else(env) -> None:
    from docx import Document

    path = _docx(env.ws / "s.docx")
    _owned(env, path)
    out = text_of(env.edit_file(path="s.docx", old=["t1.r3.c3"], new=["18 days"]))
    assert 'cell: "23 days" -> "18 days"' in out
    d = Document(str(path))
    assert [c.text for c in d.tables[0].rows[2].cells] == ["Brightline", "9.85", "18 days"]
    assert d.tables[0].rows[1].cells[2].text == "14 days"
    assert d.paragraphs[1].text == "Keep Northwind as the main supplier."


def test_a_paragraph_id_keeps_its_style_and_several_lines_make_paragraphs(env) -> None:
    from docx import Document

    path = _docx(env.ws / "s.docx")
    _owned(env, path)
    env.edit_file(path="s.docx", old=["b1"], new=["Supplier review 2026"])
    p = Document(str(path)).paragraphs[0]
    assert p.text == "Supplier review 2026" and p.style.name == "Heading 1"
    _owned(env, path)
    env.edit_file(path="s.docx", old=["b2"], new=["Keep Northwind.\nReview it in May."])
    assert [q.text for q in Document(str(path)).paragraphs[1:3]] == ["Keep Northwind.", "Review it in May."]


def test_reader_ids_are_the_edit_addresses_and_its_marks_are_never_written(env) -> None:
    """What read_docx prints for a cell is what edit_file takes; the marks it prints around the text,
    copied into an edit, are not the document's words (2026-12-17: four edits found nothing)."""
    from docx import Document

    _docx(env.ws / "s.docx")
    _, read_docx, _ = doc_read_tools(env.store, "c1", lambda p: env.ws / p, env.ws)
    out = read_docx(path="s.docx")
    assert "r3: Brightline | 9.85 | 23 days" in out and "t1.rROW.cCOL" in out
    env.edit_file(path="s.docx", old=["t1.r3.c3"], new=["18 days"])
    assert "r3: Brightline | 9.85 | 18 days" in read_docx(path="s.docx")   # re-ingested after the edit
    out = text_of(env.edit_file(path="s.docx", old=["[b2] Keep Northwind as the main supplier."],
                                new=["[b2] Keep Brightline as the main supplier."]))
    assert "Edited 1 of 1 file" in out, out
    assert Document(str(env.ws / "s.docx")).paragraphs[1].text == "Keep Brightline as the main supplier."


def test_bad_addresses_say_what_exists(env) -> None:
    path = _docx(env.ws / "s.docx")
    _owned(env, path)
    assert "rows are r1-r3" in text_of(env.edit_file(path="s.docx", old=["t1.r9.c1"], new=["x"]))
    assert "paragraphs are b1-b" in text_of(env.edit_file(path="s.docx", old=["b99"], new=["x"]))
    assert 'give new="" to delete it' in text_of(env.edit_file(path="s.docx", old=["t1"], new=["x"]))


def test_an_unread_or_changed_file_is_not_edited_by_address(env) -> None:
    path = _docx(env.ws / "s.docx")
    assert "Read it first" in text_of(env.edit_file(path="s.docx", old=["b1"], new=["x"]))   # never read here
    _owned(env, path)
    from docx import Document

    d = Document(str(path))
    d.add_paragraph("added elsewhere")
    d.save(str(path))                                                                    # changed since
    assert "Read it first" in text_of(env.edit_file(path="s.docx", old=["b1"], new=["x"]))
    # Text needs no ids, so it needs no read.
    assert "Edited 1 of 1 file" in text_of(env.edit_file(path="s.docx", old=["added elsewhere"], new=["added here"]))


def test_a_cell_is_set_to_a_number_and_the_rest_is_kept(env) -> None:
    from openpyxl import load_workbook

    path = _xlsx(env.ws / "sales.xlsx")
    _owned(env, path)
    out = text_of(env.edit_file(path="sales.xlsx", old=["Mar!B2", "B3"], new=["5000", "7"]))
    assert "Mar!B2: 4100.5 -> 5000" in out and "Jan!B3: 3400.5 -> 7" in out
    wb = load_workbook(str(path))
    assert wb["Mar"]["B2"].value == 5000 and wb["Mar"]["B3"].value == 2950.25
    assert wb["Jan"]["B2"].value == 1200 and wb["Jan"]["B3"].value == 7
    _owned(env, path)
    assert "Sheets: Jan, Mar" in text_of(env.edit_file(path="sales.xlsx", old=["Apr!B2"], new=["1"]))


def _handbook(path: Path) -> Path:
    from docx import Document

    d = Document()
    d.add_heading("Staff handbook", 0)
    d.add_heading("Directory", 1)
    t = d.add_table(rows=2, cols=2)
    t.cell(0, 0).text, t.cell(0, 1).text, t.cell(1, 0).text, t.cell(1, 1).text = "Name", "Role", "Asha", "Engineer"
    d.add_heading("Leave policy", 1)
    d.add_paragraph("Every employee gets 24 days of paid leave.")
    d.add_heading("Expenses", 1)
    d.add_paragraph("Claims above 300 euros need a manager's sign-off.")
    d.add_heading("Travel", 2)
    d.add_paragraph("Book through the portal.")
    d.save(str(path))
    return path


def test_a_section_moves_whole_with_its_formatting(env) -> None:
    """Reordering by retyping lost the styles; refusing the retype left no way at all (2026-12-17)."""
    from docx import Document

    path = _handbook(env.ws / "h.docx")
    _owned(env, path)
    out = text_of(env.edit_file(path="h.docx", old=[], new=[], move="section 3", before="section 2"))
    assert "moved before section 2" in out and "read it again" in out
    d = Document(str(path))
    heads = [(p.text, p.style.name) for p in d.paragraphs if p.style.name.startswith("Heading")]
    assert heads == [("Directory", "Heading 1"), ("Expenses", "Heading 1"), ("Travel", "Heading 2"),
                     ("Leave policy", "Heading 1")]
    assert [p.text for p in d.paragraphs][-1] == "Every employee gets 24 days of paid leave."
    assert len(d.tables) == 1 and d.tables[0].cell(1, 1).text == "Engineer"
    _owned(env, path)
    assert "is inside" in text_of(env.edit_file(path="h.docx", old=[], new=[], move="section 2", before="section 2.1"))
    assert "no section 9" in text_of(env.edit_file(path="h.docx", old=[], new=[], move="section 9", before="end"))
    # The place put where the text to change goes: the error names the call that works.
    assert 'move="section 3", before="section 2"' in text_of(env.edit_file(path="h.docx", new=[], move="section 3",
                                                                            old=["section 2"]))
    out = text_of(env.edit_file(path="h.docx", old=[], new=[], move="b2", before="end"))
    assert "moved to the end" in out and Document(str(path)).paragraphs[-1].text == "Directory"


def test_blocks_are_deleted_by_id(env) -> None:
    from docx import Document

    path = _handbook(env.ws / "h.docx")
    _owned(env, path)
    env.edit_file(path="h.docx", old=["b5-b6", "t1"], new=["", ""])
    d = Document(str(path))
    assert "Expenses" not in [p.text for p in d.paragraphs] and not d.tables
    assert "Travel" in [p.text for p in d.paragraphs]


def test_create_document_never_replaces_a_file(env) -> None:
    from openpyxl import load_workbook

    path = _xlsx(env.ws / "sales.xlsx")
    before = path.read_bytes()
    out = env.create_file(path="sales.xlsx", content="## Mar\n| region | revenue |\n|---|---|\n| North | 1 |")
    assert "left unchanged, so this is saved as sales-2.xlsx" in out
    assert path.read_bytes() == before
    assert load_workbook(str(env.ws / "sales-2.xlsx"))["Mar"]["B2"].value == 1


def test_a_draft_made_this_turn_may_be_made_again_but_never_a_file_from_before(tmp_path) -> None:
    """Sent back by the done check, the model's full summary went to summary-2.docx beside its own
    one-bullet summary.docx (2026-11-14): the turn's own draft is replaced; an older file never is."""
    from agent.tools.documents.tool import _free

    old, draft = tmp_path / "old.docx", tmp_path / "summary.docx"
    old.write_text("x")
    draft.write_text("x")
    drafts = {draft}
    assert _free(draft, drafts) == draft
    assert _free(old, drafts) == tmp_path / "old-2.docx"
    assert _free(draft) == tmp_path / "summary-2.docx"          # no drafts known: never replaced


def test_a_draft_asked_for_again_by_the_name_first_asked_is_made_again(tmp_path) -> None:
    """Told to make six documents again under the same name, the model gave the six originals'
    names and got six more files: 17 for 6 (2026-11-15)."""
    from agent.tools.documents.tool import Drafts, _free

    original = tmp_path / "report.pdf"
    original.write_bytes(b"the user's own")
    drafts = Drafts()
    first = _free(original, drafts)
    first.write_bytes(b"draft")
    drafts.add(first)
    assert first.name == "report-2.pdf" and _free(original, drafts) == first        # the same draft, not report-3
    assert _free(original, Drafts()).name == "report-3.pdf"                         # another turn never replaces it


def test_pages_may_be_given_as_a_list(env) -> None:
    """pages=["1"] failed validation on every call of a six-PDF edit (2026-11-26)."""
    schema = json.dumps(env.edit_file.tool_spec["inputSchema"]["json"]["properties"]["pages"])
    assert '"array"' in schema and '"string"' in schema
