"""The text and image readers behind read_file (agent/tools/reading/text.py), which replace the harness `read`."""

from __future__ import annotations

from pathlib import Path

from helpers import text_of

from agent.tools.reading.text import budget, read_tools


def _tools(ws: Path, vision: bool = True):
    text, image = read_tools(lambda p: ws / p, lambda p: p.name, vision)
    return text, image


def test_a_long_file_is_capped_and_says_how_to_go_on(tmp_path) -> None:
    """The harness `read` returned a 3,000-line log whole and overflowed the context."""
    (tmp_path / "server.log").write_text("\n".join(f"line {i} " + "x" * 50 for i in range(3000)))
    text, _ = _tools(tmp_path)
    out = text(path="server.log")
    assert len(out) < budget() + 400
    assert out.startswith("server.log: lines 1-")
    shown = int(out.split("lines 1-", 1)[1].split(" ", 1)[0])
    assert f'at="{shown + 1}-' in out
    nxt = text(path="server.log", start_line=shown + 1, end_line=shown + 2)
    assert f"lines {shown + 1}-{shown + 2} of 3000" in nxt


def test_search_matches_words_not_the_phrase(tmp_path) -> None:
    lines = [f"INFO request {i}" for i in range(500)]
    lines[417] = "ERROR worker-3 disk quota exceeded (code E-7731)"
    (tmp_path / "a.log").write_text("\n".join(lines))
    text, _ = _tools(tmp_path)
    out = text(path="a.log", search="worker-3 quota error code")
    assert "418\tERROR worker-3" in out and "1 line" in out
    assert "No line" in text(path="a.log", search="nothing-here")


def test_long_lines_are_cut(tmp_path) -> None:
    (tmp_path / "min.js").write_text("a" * 50_000)
    text, _ = _tools(tmp_path)
    out = text(path="min.js")
    assert "line cut, 50,000 chars" in out and len(out) < 1000


def test_files_a_reader_cannot_show_are_errors(tmp_path) -> None:
    (tmp_path / "report.pdf").write_bytes(b"%PDF-1.7")
    (tmp_path / "pic.png").write_bytes(b"\x89PNG")
    (tmp_path / "blob.bin").write_bytes(b"\x00\x01\x02")
    text, image = _tools(tmp_path)
    for result, needle in ((text(path="report.pdf"), "a document"),
                           (text(path="pic.png"), "an image"),
                           (text(path="blob.bin"), "binary"),
                           (text(path="gone.txt"), "no file gone.txt"),
                           (image(path="report.pdf"), "not an image")):
        assert result["status"] == "error" and needle in text_of(result), needle


def test_read_image_returns_the_image(tmp_path) -> None:
    (tmp_path / "pic.jpg").write_bytes(b"\xff\xd8jpeg")
    _, image = _tools(tmp_path)
    block = image(path="pic.jpg")["content"][0]["image"]
    assert block["format"] == "jpeg" and block["source"]["bytes"] == b"\xff\xd8jpeg"
    _, blind = _tools(tmp_path, vision=False)
    assert blind(path="pic.jpg")["status"] == "error"


def test_a_long_text_attachment_is_announced_with_its_search_form(tmp_path) -> None:
    """Told only to read it, the model read the first lines and said the log had no errors."""
    from server.services.prompt import _agent_text

    (tmp_path / "short.txt").write_text("a\n" * 10)
    (tmp_path / "long.log").write_text("a\n" * 400)
    files = [{"path": str(tmp_path / n), "name": n, "size": 1} for n in ("short.txt", "long.log", "pic.png")]
    text = _agent_text("q", files, workspace=tmp_path)
    assert "- short.txt (" in text and 'read_file(path="short.txt")' in text
    assert tmp_path.as_posix() not in text and tmp_path.name not in text   # no workspace path to mistype
    assert 'it has 400 lines, so to find something use read_file(path="long.log", search="words")' in text
    assert "pic.png" in text and "shown to you with this message" in text   # images go to the model as they are


def test_an_attached_image_is_named_and_a_wrong_name_gets_the_right_one(tmp_path) -> None:
    """Unnamed, the model guessed "image.png" on a follow-up and gave up (2026-11-07)."""
    from server.services.prompt import _agent_text

    shot = "Screenshot 2026-11-01 142100.png"
    (tmp_path / shot).write_bytes(b"\x89PNG")
    text = _agent_text("q", [{"path": str(tmp_path / shot), "name": shot, "size": 4}], workspace=tmp_path)
    assert f'shown to you with this message. To look at it again later, read_file(path="{shot}")' in text
    _, image = read_tools(lambda p: tmp_path / p, lambda p: p.name, True, tmp_path)
    wrong = image(path="image.png")
    assert wrong["status"] == "error" and f'Images in your workspace: "{shot}"' in text_of(wrong)


def test_a_read_is_sized_for_the_context_window() -> None:
    """A fixed ~1,500 tokens, sized for Gemma, made a 16-page summary 8+ reads on any model (2026-12-17)."""
    from agent.tools.reading.text import MAX_CHARS, set_window
    set_window(32768)
    assert budget() > 10_000
    set_window(15872)
    assert budget() == MAX_CHARS                 # never below the old size
    set_window(32768)
