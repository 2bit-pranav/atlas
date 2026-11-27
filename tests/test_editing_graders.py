"""The editing tasks' graders (tests/live/editing.py), offline.

Each grader must pass what `replace_in_doc` makes of its files and fail the thing
these tasks exist to catch: a document read and made again, its pages and
pictures gone.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent / "live"))
import editing  # noqa: E402

from agent.ingest.store import Store  # noqa: E402
from agent.tools.documents.create import create  # noqa: E402
from agent.tools.documents.tool import document_tools  # noqa: E402


@pytest.fixture(scope="module")
def inputs(tmp_path_factory) -> Path:
    folder = tmp_path_factory.mktemp("inputs")
    editing.build(folder)
    return folder


def _run(tmp_path: Path, inputs: Path, names: tuple[str, ...]) -> SimpleNamespace:
    ws = tmp_path / "ws"
    ws.mkdir(parents=True)
    for n in names:
        shutil.copy(inputs / n, ws / n)
    tools = document_tools(ws, lambda p: p.relative_to(ws).as_posix(), lambda p: ws / p, Store(tmp_path / "parsed"), "c1", set())
    return SimpleNamespace(workspace=ws, **tools)


def test_six_reports_changed_in_place_pass_and_six_made_again_fail(tmp_path, inputs) -> None:
    run = _run(tmp_path, inputs, tuple(editing.REPORTS))
    out = run.replace_in_doc(files=editing.REPORTS, pages="1",
                           old=[editing.OLD.lower(), "roll no 33"], new=[editing.NEW, "roll no. 43"])
    assert "Changed 6 of 6 files" in str(out), out
    assert all(editing.g_pdfs(run).values()), editing.g_pdfs(run)
    assert "standard font" not in str(out)              # Helvetica names a standard font: not a substitute
    run = _run(tmp_path / "again", inputs, tuple(editing.REPORTS))
    for n in editing.REPORTS:                            # what the model did: one page of plain text each
        create(run.workspace / n.replace(".pdf", "-2.pdf"), f"# Experiment\n\nName {editing.NEW}\n\nRoll no 43\n")
    grade = editing.g_pdfs(run)
    assert grade["a changed copy of each of the 6"] and not grade["the same pages and pictures"]
    assert not grade["every other word kept (Room 33 too)"]


def test_the_memo_and_the_workbook(tmp_path, inputs) -> None:
    run = _run(tmp_path, inputs, ("memo.docx", "marks.xlsx"))
    assert editing.g_docx(run) == {"a changed copy of memo.docx": False}
    run.replace_in_doc(files=["memo.docx"], old=["Northwind Supply"], new=["Halden Freight"])
    run.replace_in_doc(files=["marks.xlsx"], old=[editing.OLD], new=[editing.NEW])
    assert all(editing.g_docx(run).values()), editing.g_docx(run)
    assert all(editing.g_xlsx(run).values()), editing.g_xlsx(run)
    # Made again from Markdown: the words are right, the picture and the chart are gone.
    create(run.workspace / "memo-3.docx", "# Supplier review\n\nHalden Freight " * 2 + "\n\nHalden Freight Halden Freight")
    create(run.workspace / "marks-3.xlsx", f"| Student | Roll no | Score |\n|---|---|---|\n| {editing.NEW} | 33 | 91 |")
    assert not editing.g_docx(run)["the picture and every part without text are the original's"]
    assert not all(editing.g_xlsx(run).values())
