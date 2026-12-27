"""run_skill (agent/tools/run_skill.py): a skill's script as a typed call, no shell."""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

import pytest
from helpers import tool_context

from agent.tools.run_skill import path_args, run, skill_effects, skill_run_tools

SKILLS = Path(__file__).resolve().parents[1] / "skills"


def _pdf(path: Path, pages: int) -> None:
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument.new()
    for _ in range(pages):
        doc.new_page(200, 200)
    doc.save(str(path))


@pytest.fixture
def run_skill(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    (tool,) = skill_run_tools(tool_context(ws), SKILLS, lambda: {"pdf", "xlsx"})
    return ws, tool


def test_a_script_runs_and_never_replaces_a_file(run_skill) -> None:
    ws, tool = run_skill
    _pdf(ws / "a.pdf", 2)
    _pdf(ws / "b.pdf", 3)
    assert "combined.pdf" in str(tool(skill="pdf", script="merge_pdf.py", args=["combined.pdf", "a.pdf", "b.pdf:1-2"]))
    before = (ws / "a.pdf").read_bytes()
    out = str(tool(skill="pdf", script="merge_pdf.py", args=["a.pdf", "b.pdf"]))
    assert "merged.pdf" in out and (ws / "a.pdf").read_bytes() == before   # an existing first name is an input, never replaced


def test_rotate_turns_the_pages_asked_into_a_new_file(run_skill) -> None:
    import pypdfium2 as pdfium

    ws, tool = run_skill
    _pdf(ws / "scan.pdf", 3)
    before = (ws / "scan.pdf").read_bytes()
    assert "scan_rotated.pdf" in str(tool(skill="pdf", script="rotate_pdf.py", args=["scan.pdf", "-90", "--pages", "2-3"]))
    assert [p.get_rotation() for p in pdfium.PdfDocument(str(ws / "scan_rotated.pdf"))] == [0, 270, 270]
    assert (ws / "scan.pdf").read_bytes() == before
    assert "multiple of 90" in str(tool(skill="pdf", script="rotate_pdf.py", args=["scan.pdf", "45"]))


def test_only_an_enabled_skills_own_scripts_run(run_skill) -> None:
    _, tool = run_skill
    assert "not an enabled skill" in str(tool(skill="docx", script="docx_to_pdf.py", args=["x.docx"]))
    for script in ("../../agent/cli/main.py", "pdf_merge.py", "x.py", "../merge_pdf.py"):
        assert "has no script" in str(tool(skill="pdf", script=script, args=[])), script


def test_a_near_script_name_runs_the_one_it_means(run_skill) -> None:
    from agent.tools.run_skill import near

    scripts = ["merge_pdf.py", "pdf_to_docx.py", "split_pdf.py"]
    assert near("merge_pdfs.py", scripts) == "merge_pdf.py" and near("split.py", scripts) == "split_pdf.py"
    assert near("combine_excel.py", ["combine_xlsx.py", "xlsx_to_csv.py"]) == "combine_xlsx.py"
    assert near("pdf_merge.py", scripts) is None and near("convert.py", scripts) is None
    ws, tool = run_skill
    _pdf(ws / "a.pdf", 1)
    _pdf(ws / "b.pdf", 2)
    out = str(tool(skill="pdf", script="merge_pdfs.py", args=["both.pdf", "a.pdf", "b.pdf"]))
    assert "Ran merge_pdf.py" in out and (ws / "both.pdf").is_file()


def test_the_output_may_come_last(run_skill) -> None:
    """The model wrote ["oct.xlsx", "nov.xlsx", "combined_sales.xlsx"]: the last one was read as an input."""
    from openpyxl import Workbook, load_workbook

    ws, tool = run_skill
    for name in ("oct.xlsx", "nov.xlsx"):
        wb = Workbook()
        wb.active.append(["a", 1])
        wb.save(ws / name)
    assert "created" in str(tool(skill="xlsx", script="combine_xlsx.py", args=["oct.xlsx", "nov.xlsx", "both.xlsx"]))
    assert load_workbook(ws / "both.xlsx").sheetnames == ["oct", "nov"]
    _pdf(ws / "a.pdf", 1)
    _pdf(ws / "b.pdf", 2)
    assert "pages: 3" in str(tool(skill="pdf", script="merge_pdf.py", args=["a.pdf", "b.pdf", "ab.pdf"]))
    assert (ws / "ab.pdf").is_file() and not (ws / "merged.pdf").exists()


def test_arguments_are_never_a_shell(run_skill) -> None:
    ws, tool = run_skill
    out = str(tool(skill="pdf", script="split_pdf.py", args=["x.pdf; echo pwned > pwned.txt"]))
    assert "error" in out.lower() and not (ws / "pwned.txt").exists()


def test_stop_ends_the_script(tmp_path) -> None:
    stop = threading.Event()
    threading.Timer(0.5, stop.set).start()
    started = time.monotonic()
    code, out = run([sys.executable, "-c", "import time; time.sleep(30)"], tmp_path, stop.is_set)
    assert code is None and out == "stopped" and time.monotonic() - started < 5


def test_the_policy_sees_every_path(tmp_path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "a.pdf").write_bytes(b"%PDF")
    args = ["out.pdf", "a.pdf:2-5", "--pages", "1-3", "--out-dir", "Parts", "C:/x/y.docx", "1-3"]
    assert [(p, spec, w) for _, p, spec, w in path_args(args)] == [
        ("out.pdf", "", False), ("a.pdf", ":2-5", False), ("Parts", "", True), ("C:/x/y.docx", "", False)]
    effects = skill_effects(args, lambda p: ws / p)
    assert ("create", ws / "out.pdf") in effects
    assert ("read", ws / "a.pdf") in effects and ("create", ws / "*") in effects   # its output may land beside it
    assert ("create", ws / "Parts" / "*") in effects


def test_a_skill_script_reading_atlas_data_is_refused(tmp_path, monkeypatch) -> None:
    import asyncio
    from types import SimpleNamespace

    from agent.safety.floor import AtlasFiles
    from agent.safety.policy import ToolPolicy
    from agent.safety.scope import Scope

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    ws = tmp_path / ".data" / "chats" / "c1"
    ws.mkdir(parents=True)
    (tmp_path / ".data" / "atlas.db").write_text("x")
    scope = Scope(ws, folders=[], protected=AtlasFiles(root=tmp_path / "atlas", data=tmp_path / ".data",
                                                      mcp_config=tmp_path / "atlas" / "mcp.json",
                                                      venv=tmp_path / "atlas" / ".venv",
                                                      skills=tmp_path / "atlas" / "skills", workspace=ws))
    event = SimpleNamespace(tool_use={"name": "run_skill", "toolUseId": "t", "input": {
        "skill": "xlsx", "script": "xlsx_to_csv.py", "args": ["../../atlas.db.xlsx"]}},
        selected_tool=SimpleNamespace(tool_name="run_skill"), cancel_tool=False)
    asyncio.run(ToolPolicy(scope)._before_tool(event))
    assert event.cancel_tool and "Atlas" in event.cancel_tool


def test_a_script_gets_no_secrets_and_the_venv_python_first(monkeypatch, tmp_path) -> None:
    import os
    import sys

    from agent.tools.run_skill import script_env

    monkeypatch.setenv("ATLAS_LLAMA_KEY", "k")
    monkeypatch.setenv("MY_API_TOKEN", "t")
    env = script_env(tmp_path)
    assert "ATLAS_LLAMA_KEY" not in env and "MY_API_TOKEN" not in env
    assert env["ATLAS_WORKSPACE"] == str(tmp_path)
    assert env["PATH"].split(os.pathsep)[0] == str(Path(sys.executable).resolve().parent)
