"""Writing tools (agent/tools/documents/tool.py, blocks.py) and their registration
with a skill (agent/runtime/skill_tools.py)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from helpers import text_of

from agent.ingest.store import Store
from agent.runtime.skill_tools import SkillTools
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


def test_edit_docx_changes_one_cell_and_nothing_else(env) -> None:
    from docx import Document

    path = _docx(env.ws / "s.docx")
    _owned(env, path)
    out = env.edit_docx(path="s.docx", block="t1.r3.c3", text="18 days")
    assert '"23 days" is now "18 days"' in out
    d = Document(str(path))
    assert [c.text for c in d.tables[0].rows[2].cells] == ["Brightline", "9.85", "18 days"]
    assert d.tables[0].rows[1].cells[2].text == "14 days"
    assert d.paragraphs[1].text == "Keep Northwind as the main supplier."


def test_edit_docx_paragraph_keeps_its_style(env) -> None:
    from docx import Document

    path = _docx(env.ws / "s.docx")
    _owned(env, path)
    env.edit_docx(path="s.docx", block="b1", text="Supplier review 2026")
    p = Document(str(path)).paragraphs[0]
    assert p.text == "Supplier review 2026" and p.style.name == "Heading 1"


def test_reader_ids_are_the_edit_addresses(env) -> None:
    """What read_docx prints for a cell is what edit_docx takes."""
    _docx(env.ws / "s.docx")
    _, read_docx, _ = doc_read_tools(env.store, "c1", lambda p: env.ws / p, env.ws)
    out = read_docx(path="s.docx")
    assert "r3: Brightline | 9.85 | 23 days" in out and "t1.rROW.cCOL" in out
    env.edit_docx(path="s.docx", block="t1.r3.c3", text="18 days")
    assert "r3: Brightline | 9.85 | 18 days" in read_docx(path="s.docx")   # re-ingested after the edit


def test_bad_addresses_say_what_exists(env) -> None:
    path = _docx(env.ws / "s.docx")
    _owned(env, path)
    assert "rows are r1-r3" in text_of(env.edit_docx(path="s.docx", block="t1.r9.c1", text="x"))
    assert "paragraphs are b1-b" in text_of(env.edit_docx(path="s.docx", block="b99", text="x"))
    assert "not a block id" in text_of(env.edit_docx(path="s.docx", block="| Brightline | 9.85 |", text="x"))


def test_an_unread_or_changed_file_is_not_edited_by_address(env) -> None:
    path = _docx(env.ws / "s.docx")
    assert "Read it first" in text_of(env.edit_docx(path="s.docx", block="b1", text="x"))   # never read here
    _owned(env, path)
    from docx import Document

    d = Document(str(path))
    d.add_paragraph("added elsewhere")
    d.save(str(path))                                                                    # changed since
    assert "Read it first" in text_of(env.edit_docx(path="s.docx", block="b1", text="x"))


def test_set_cell_sets_a_number_and_keeps_the_rest(env) -> None:
    from openpyxl import load_workbook

    path = _xlsx(env.ws / "sales.xlsx")
    _owned(env, path)
    out = env.edit_xlsx(path="sales.xlsx", cell="Mar!B2", value="5000")
    assert "4100.5 is now '5000'" in out
    wb = load_workbook(str(path))
    assert wb["Mar"]["B2"].value == 5000 and wb["Mar"]["B3"].value == 2950.25
    assert wb["Jan"]["B2"].value == 1200 and wb["Jan"]["B3"].value == 3400.5
    assert "Sheets: Jan, Mar" in text_of(env.edit_xlsx(path="sales.xlsx", cell="Apr!B2", value="1"))
    assert "not a cell" in text_of(env.edit_xlsx(path="sales.xlsx", cell="North", value="1"))


def test_create_document_never_replaces_a_file(env) -> None:
    from openpyxl import load_workbook

    path = _xlsx(env.ws / "sales.xlsx")
    before = path.read_bytes()
    out = env.create_file(path="sales.xlsx", content="## Mar\n| region | revenue |\n|---|---|\n| North | 1 |")
    assert "left unchanged, so this is saved as sales-2.xlsx" in out
    assert path.read_bytes() == before
    assert load_workbook(str(env.ws / "sales-2.xlsx"))["Mar"]["B2"].value == 1


class _State:
    """The agent's state as the skills plugin and SkillTools use it: get and set."""

    def __init__(self, data: dict) -> None:
        self.data = data

    def get(self, key: str):
        return self.data.get(key)

    def set(self, key: str, value) -> None:
        self.data[key] = value


def _agent(tools: dict, active: list[str]):
    from strands.tools.registry import ToolRegistry

    registry = ToolRegistry()
    registry.process_tools([t for name, t in tools.items() if name == "read_text"])
    return SimpleNamespace(tool_registry=registry, state=_State({"agent_skills": {"activated_skills": active}}))


def _writers(env) -> dict:
    return {"edit_docx": env.edit_docx, "edit_xlsx": env.edit_xlsx, "replace_in_doc": env.replace_in_doc}


def test_a_skill_brings_its_tools_in_one_fixed_order(env) -> None:
    from agent.tools.reading import read_tools

    text, _ = read_tools(lambda p: env.ws / p, lambda p: p.name, False)
    hook = SkillTools(_writers(env))
    a = _agent({"read_text": text}, [])
    hook.sync(a)
    assert list(a.tool_registry.registry) == ["read_text"]                    # nothing in play: read only
    a = _agent({"read_text": text}, ["xlsx", "docx"])
    hook.sync(a)
    b = _agent({"read_text": text}, ["docx", "xlsx"])
    hook.sync(b)
    order = ["read_text", "edit_docx", "replace_in_doc", "edit_xlsx"]
    assert list(a.tool_registry.registry) == list(b.tool_registry.registry) == order
    hook.sync(b)                                                              # idempotent
    assert list(b.tool_registry.registry) == order
    off = SkillTools({k: v for k, v in _writers(env).items() if k != "edit_xlsx"})   # switched off in settings
    c = _agent({"read_text": text}, ["xlsx"])
    off.sync(c)
    assert list(c.tool_registry.registry) == ["read_text", "replace_in_doc"]


def test_a_message_naming_a_document_starts_with_its_tools(env) -> None:
    """The model tried `write` on a .docx before the document tool in 8 of 19 writing runs (2026-11-12)."""
    from agent.runtime.skill_tools import for_message
    from agent.tools.reading import read_tools

    assert for_message("Put the 12 invoices into one spreadsheet", ["inv01.pdf"]) == {"xlsx", "pdf"}
    assert for_message("Make handbook_v2.docx from this", []) == {"docx"}
    assert for_message("summarise this in a Word document", []) == {"docx"}
    assert for_message("what is the capital of France?", ["notes.txt"]) == set()
    assert for_message("filter orders", ["orders.csv"]) == {"xlsx"}

    text, _ = read_tools(lambda p: env.ws / p, lambda p: p.name, False)
    hook = SkillTools(_writers(env), preload={"xlsx"})
    a = _agent({"read_text": text}, [])
    hook.sync(a)
    assert list(a.tool_registry.registry) == ["read_text", "edit_xlsx", "replace_in_doc"]
    a.state.set("agent_skills", {"activated_skills": ["docx"]})              # loading a skill keeps them
    hook.sync(a)
    assert list(a.tool_registry.registry) == ["read_text", "edit_docx", "replace_in_doc", "edit_xlsx"]


def test_reading_a_document_or_a_refused_edit_brings_its_tools_and_the_next_turn_keeps_them(env) -> None:
    from agent.tools.reading import read_tools

    text, _ = read_tools(lambda p: env.ws / p, lambda p: p.name, False)
    hook = SkillTools(_writers(env))
    a = _agent({"read_text": text}, [])
    hook._after_tool(SimpleNamespace(tool_use={"name": "read_file", "input": {"path": "notes.csv"}}, agent=a, result={}))
    assert list(a.tool_registry.registry) == ["read_text"]                    # a CSV brings no document tools
    hook._after_tool(SimpleNamespace(tool_use={"name": "read_file", "input": {"path": "report.docx"}}, agent=a,
                                     result={"status": "error"}))
    assert list(a.tool_registry.registry) == ["read_text"]                    # a failed read brings nothing
    hook._after_tool(SimpleNamespace(tool_use={"name": "read_file", "input": {"path": "report.docx"}}, agent=a, result={}))
    assert list(a.tool_registry.registry) == ["read_text", "edit_docx", "replace_in_doc"]
    hook._after_tool(SimpleNamespace(tool_use={"name": "edit_text", "input": {"path": "sales.xlsx"}}, agent=a, result={}))
    assert list(a.tool_registry.registry) == ["read_text", "edit_docx", "replace_in_doc", "edit_xlsx"]
    # The next turn is a new agent from the snapshot: the state brings the same tools, no message needed.
    b = _agent({"read_text": text}, [])
    b.state.data.update(a.state.data)
    SkillTools(_writers(env)).sync(b)
    assert list(b.tool_registry.registry) == ["read_text", "edit_docx", "replace_in_doc", "edit_xlsx"]


def test_a_locked_tool_called_by_name_is_unlocked(env) -> None:
    """policy._documents refuses it with "call it again"; by then it is registered."""
    from agent.tools.reading import read_tools

    text, _ = read_tools(lambda p: env.ws / p, lambda p: p.name, False)
    hook = SkillTools(_writers(env))
    a = _agent({"read_text": text}, [])
    hook._after_tool(SimpleNamespace(tool_use={"name": "edit_xlsx", "input": {"path": "a.xlsx"}}, agent=a,
                                     result={"status": "error"}))
    assert list(a.tool_registry.registry) == ["read_text", "edit_xlsx", "replace_in_doc"]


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


def test_a_document_the_chat_read_is_not_retyped_into_a_new_one() -> None:
    """Asked to change two cells of a PDF, the model typed the page out again (2026-11-16)."""
    from agent.tools.documents.tool import retyped

    page = [("journal.pdf", "Department of Information Technology LAB JOURNAL Academic Year 2026-27 Semester / "
                            "Class VII / D20A,D20B Course Name Data Science Course Code 26ITPE741 Faculty Name "
                            "Prof. Charusheela Nehete Batch / Division")]
    again = ("# Department of Information Technology\n# LAB JOURNAL\n# Academic Year 2026-27 Semester / Class VII / "
             "D20C\n# Course Name Data Science Course Code\n# 26ITPE741\n# Faculty Name Prof. Shilpa Wankhade")
    assert retyped(again, page) == "journal.pdf"
    summary = ("# Summary\n\nThe lab journal is for the Data Science course (26ITPE741) in the Department of "
               "Information Technology, for the 2026-27 academic year.")
    assert retyped(summary, page) is None
    assert retyped("{{journal.pdf#t1}}\n\n![logo](asset:0123456789ab/p1-1.png)", page) is None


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
    schema = json.dumps(env.replace_in_doc.tool_spec["inputSchema"]["json"]["properties"]["pages"])
    assert '"array"' in schema and '"string"' in schema
