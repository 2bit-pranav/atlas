"""Where a path the model names lands, and what it is told when a file is not there (2026-11-19 traces)."""

from __future__ import annotations

from types import SimpleNamespace

from agent.config.settings import ResilienceSettings
from agent.recovery.tool_recovery import ToolFailureRecovery
from agent.safety.placement import locate
from agent.safety.scope import Scope
from agent.tools.files import file_tools
from agent.tools.finding import where_are


def _scope(tmp_path):
    ws, downloads = tmp_path / "ws", tmp_path / "Downloads"
    (downloads / "demo").mkdir(parents=True)
    ws.mkdir()
    (downloads / "demo" / "sales.xlsx").write_bytes(b"x")
    (tmp_path / "secret.txt").write_text("x")
    return Scope(ws, folders=[downloads]), ws, downloads


def test_an_allowed_folder_named_as_the_user_says_it(tmp_path) -> None:
    scope, ws, downloads = _scope(tmp_path)
    assert locate("Downloads/demo/sales.xlsx", ws, [downloads]) == downloads / "demo" / "sales.xlsx"
    assert locate("downloads", ws, [downloads]) == downloads
    assert scope.place("Downloads/demo") == downloads / "demo"
    escaped = locate("Downloads/../secret.txt", ws, [downloads])   # never the folder's parent's file
    assert escaped is None or escaped.resolve().is_relative_to(ws.resolve())


def test_a_rename_to_a_bare_name_stays_in_the_workspace(tmp_path) -> None:
    """The user's earlier download of the same name in Downloads made the rename fail."""
    scope, ws, downloads = _scope(tmp_path)
    (downloads / "details.pdf").write_bytes(b"old")
    (ws / "combined.pdf").write_bytes(b"new")
    assert scope.place_target("details.pdf") == ws / "details.pdf"
    assert scope.place_target("Downloads/demo") == downloads / "demo"          # a folder: into it
    _, _, move = file_tools(scope.place, lambda p: p.name, scope.place_target)
    assert "Moved" in str(move(path="combined.pdf", destination="details.pdf"))
    assert (ws / "details.pdf").read_bytes() == b"new" and (downloads / "details.pdf").read_bytes() == b"old"


def test_a_skill_output_named_like_an_old_download_is_not_merged_in(tmp_path) -> None:
    """merge_pdf.py got Downloads/details.pdf for "details.pdf", took it for an input, and the
    old merge became the first 4 of 8 pages (2026-11-21)."""
    import pypdfium2 as pdfium

    from agent.tools.skills_run import skill_run_tools
    from tests.test_run_skill import SKILLS

    scope, ws, downloads = _scope(tmp_path)
    for path, pages in ((downloads / "details.pdf", 4), (ws / "a.pdf", 1), (ws / "b.pdf", 2)):
        doc = pdfium.PdfDocument.new()
        for _ in range(pages):
            doc.new_page(200, 200)
        doc.save(str(path))
    hint = where_are(scope, lambda p: p.as_posix(), {"args": ["details.pdf"]})
    assert "Downloads/details.pdf" in hint   # a bare input that is only in a folder: told where
    (tool,) = skill_run_tools(SKILLS, lambda: {"pdf"}, ws, scope.place_new, lambda: False)
    assert "pages: 3" in str(tool(skill="pdf", script="merge_pdf.py", args=["details.pdf", "a.pdf", "b.pdf"]))
    assert len(pdfium.PdfDocument(str(ws / "details.pdf"))) == 3


def test_a_failed_call_is_told_where_its_file_is(tmp_path) -> None:
    scope, ws, downloads = _scope(tmp_path)
    shown = lambda p: p.as_posix()  # noqa: E731
    hint = where_are(scope, shown, {"skill": "xlsx", "args": ["sales.xlsx", "out.xlsx"], "script": "x.py"})
    assert (downloads / "demo" / "sales.xlsx").as_posix() in hint and "out.xlsx" not in hint
    assert where_are(scope, shown, {"path": "Downloads/demo/sales.xlsx"}) == ""   # it is where it was named
    recovery = ToolFailureRecovery(ResilienceSettings(), where=lambda a: where_are(scope, shown, a))
    event = SimpleNamespace(tool_use={"toolUseId": "t", "name": "read_xlsx", "input": {"path": "sales.xlsx"}},
                            exception=None, cancel_message=None,
                            result={"status": "error", "content": [{"text": "Error: no file sales.xlsx"}]})
    recovery._after_tool(event)
    texts = [b["text"] for b in event.result["content"]]
    assert any("it is at" in t and "demo/sales.xlsx" in t for t in texts) and "allowed failures" in texts[-1]


def test_one_mistake_made_in_parallel_counts_once() -> None:
    """Six edits sent at once with the same mistake used up a budget of 3 (2026-12-17)."""
    recovery = ToolFailureRecovery(ResilienceSettings(tool_failure_limit=3))
    recovery._before_invocation(SimpleNamespace())

    def fail(text: str) -> str:
        event = SimpleNamespace(tool_use={"toolUseId": text, "name": "create_file", "input": {}}, exception=None,
                                cancel_message=None, result={"status": "error", "content": [{"text": text}]})
        recovery._after_tool(event)
        return event.result["content"][-1]["text"]

    for _ in range(6):
        assert "1 of 3 allowed" in fail("Error: old has 2 texts and new has 0")
    assert "2 of 3 allowed" in fail("Error: no file a.pdf")
    assert "Stop calling tools" in fail("Error: something else")
