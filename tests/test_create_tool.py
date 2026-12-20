"""create_file (agent/tools/writing/create_file.py): it never replaces a file, but may make the turn's own draft again."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from helpers import tool_context

from agent.ingest.store import IngestStore
from agent.tools.writing.create_file import document_tools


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
    store = IngestStore(tmp_path / "parsed")
    tools = document_tools(tool_context(ws, store))
    return SimpleNamespace(ws=ws, store=store, **tools)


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
    from agent.tools.writing.create_file import _free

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
    from agent.tools.writing.create_file import Drafts, _free

    original = tmp_path / "report.pdf"
    original.write_bytes(b"the user's own")
    drafts = Drafts()
    first = _free(original, drafts)
    first.write_bytes(b"draft")
    drafts.add(first)
    assert first.name == "report-2.pdf" and _free(original, drafts) == first        # the same draft, not report-3
    assert _free(original, Drafts()).name == "report-3.pdf"                         # another turn never replaces it
