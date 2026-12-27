"""The tool policy (agent/safety/policy.py): access, approvals, taint and path
rewrites. The permission grid itself: test_permissions.py."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

from helpers import Asked, mcp_tool

from agent.safety.policy import ToolPolicy
from agent.safety.scope import Scope
from agent.safety.taint import Taint


def _event(name: str, args: dict, tool=None, registered: bool = True) -> SimpleNamespace:
    """A call to `name`; `registered=False` is a tool the agent does not have."""
    if tool is None and registered:
        tool = SimpleNamespace(tool_name=name)
    return SimpleNamespace(tool_use={"name": name, "toolUseId": "t1", "input": args},
                           selected_tool=tool, cancel_tool=False)


def _run(policy: ToolPolicy, event) -> SimpleNamespace:
    asyncio.run(policy._before_tool(event))
    return event


def _policy(tmp_path: Path, **kw) -> ToolPolicy:
    (tmp_path / "ws").mkdir(exist_ok=True)
    (tmp_path / "docs").mkdir(exist_ok=True)
    return ToolPolicy(Scope(tmp_path / "ws", folders=[tmp_path / "docs"]), **kw)


def test_inside_scope_runs_without_asking(tmp_path) -> None:
    asked = Asked()
    policy = _policy(tmp_path, approver=asked)
    for path in (tmp_path / "ws" / "a.txt", tmp_path / "docs" / "sub" / "b.txt"):
        assert _run(policy, _event("create_file", {"path": path.as_posix()})).cancel_tool is False
    assert _run(policy, _event("create_file", {"path": "relative.txt"})).cancel_tool is False
    assert asked.calls == []


def test_outside_asks_once_per_folder(tmp_path) -> None:
    asked = Asked("allowed")
    policy = _policy(tmp_path, approver=asked)
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    assert _run(policy, _event("read_file", {"path": (outside / "x.txt").as_posix()})).cancel_tool is False
    assert _run(policy, _event("read_file", {"path": (outside / "y.txt").as_posix()})).cancel_tool is False
    assert [k for k, _ in asked.calls] == ["access"]
    assert Path(asked.calls[0][1]["folder"]) == outside.resolve()


def test_outside_denied_or_not_askable_is_refused(tmp_path) -> None:
    target = {"path": (tmp_path / "x.txt").as_posix()}
    denied = _run(_policy(tmp_path, approver=Asked("denied")), _event("read_file", dict(target)))
    assert "The user declined" in denied.cancel_tool
    off = _run(_policy(tmp_path, approver=Asked(), ask_outside=False), _event("read_file", dict(target)))
    assert "Settings > Access" in off.cancel_tool


def test_readable_roots_are_read_only(tmp_path) -> None:
    skills = tmp_path / "skills"
    skills.mkdir()
    asked = Asked("denied")
    policy = ToolPolicy(Scope(tmp_path / "ws", readable=[skills]), approver=asked)
    assert _run(policy, _event("read_file", {"path": (skills / "pdf" / "SKILL.md").as_posix()})).cancel_tool is False
    assert _run(policy, _event("create_file", {"path": (skills / "x.md").as_posix()})).cancel_tool


def test_mcp_paths_are_normalised_then_checked(tmp_path) -> None:
    asked = Asked()
    policy = _policy(tmp_path, approver=asked)
    inside = (tmp_path / "docs" / "n.txt").as_posix()          # C:/Users/... form
    git_bash = "/" + inside[0].lower() + inside[2:]            # /c/Users/... form
    event = _run(policy, _event("read_file", {"path": git_bash}, mcp_tool("read_file", read_only=True)))
    assert event.cancel_tool is False
    assert event.tool_use["input"]["path"].replace("\\", "/").lower() == inside.lower()
    assert asked.calls == []
    # A tool its server does not label read-only may change what it is given: it asks.
    _run(policy, _event("write_file", {"path": git_bash}, mcp_tool("write_file")))
    assert asked.calls and asked.calls[-1][1]["action"] == "change"


def test_sensitive_mcp_tool_asks(tmp_path) -> None:
    asked = Asked("denied")
    policy = _policy(tmp_path, approver=asked, sensitive=lambda name: name == "send_mail")
    assert _run(policy, _event("search", {"q": "x"}, mcp_tool("search"))).cancel_tool is False
    event = _run(policy, _event("send_mail", {"to": "a"}, mcp_tool("send_mail")))
    assert asked.calls[0][0] == "tool" and "The user declined" in event.cancel_tool


# ------------------------------------------------------------ normalise --


def test_pasted_windows_path_works_in_file_tools(tmp_path) -> None:
    policy = _policy(tmp_path, approver=Asked())
    inside = str(tmp_path / "docs" / "notes.txt")                 # C:\Users\...\notes.txt
    event = _run(policy, _event("read_file", {"path": inside}))
    assert event.cancel_tool is False                             # Atlas's tools place a Windows path themselves


def test_relative_mcp_path_is_placed_in_an_allowed_folder(tmp_path) -> None:
    (tmp_path / "docs" / "Invoices").mkdir(parents=True)
    policy = _policy(tmp_path, approver=Asked())
    event = _run(policy, _event("list_directory", {"path": "Invoices"}, mcp_tool("list_directory")))
    assert event.tool_use["input"]["path"] == str(tmp_path / "docs" / "Invoices")


# ------------------------------------------------------------------ taint --


def test_after_reading_a_page_outside_writes_ask(tmp_path) -> None:
    asked = Asked("denied")
    policy = _policy(tmp_path, approver=asked, taint=Taint(True))
    write = _run(policy, _event("create_file", {"path": (tmp_path / "docs" / "x.txt").as_posix(), "content": "x"}))
    assert asked.calls[-1][0] == "page" and "outside content" in write.cancel_tool
    # The chat's own workspace stays writable.
    calls = len(asked.calls)
    assert _run(policy, _event("create_file", {"path": "notes.txt", "content": "x"})).cancel_tool is False
    assert len(asked.calls) == calls


# ------------------------------------------------------ escapes --


def test_relative_escape_from_the_workspace_asks(tmp_path) -> None:
    """`../` in a relative path was never access-checked."""
    (tmp_path / "settings.json").write_text("{}")
    for name, args in (("create_file", {"path": "../settings.json.md", "content": "x"}),
                       ("move_file", {"path": "../settings.json", "destination": "s.json"}),
                       ("create_file", {"path": "../../x.txt", "content": "x"}),
                       ("read_file", {"path": "../settings.json"})):
        asked = Asked("denied")
        event = _run(_policy(tmp_path, approver=asked), _event(name, args))
        assert asked.calls and asked.calls[0][0] == "access", name
        assert "The user declined" in event.cancel_tool, name


def test_relative_paths_inside_scope_still_run_without_asking(tmp_path) -> None:
    (tmp_path / "docs" / "Reports").mkdir(parents=True)
    asked = Asked("denied")
    policy = _policy(tmp_path, approver=asked)
    for args in ({"path": "notes/x.txt", "content": "x"},                 # the workspace
                 {"path": "Reports/October.xlsx", "content": "| a |"}):   # an allowed folder
        assert _run(policy, _event("create_file", dict(args))).cancel_tool is False
    assert asked.calls == []


def test_locate_never_leaves_the_folder_it_searches(tmp_path) -> None:
    from agent.safety.scope import locate

    (tmp_path / "ws").mkdir()
    (tmp_path / "secret.txt").write_text("x")
    assert locate("../secret.txt", tmp_path / "ws", []) is None
    assert locate("sub/../../secret.txt", tmp_path / "ws", []) is None


# ------------------------------------------------------- exact grants --


def test_a_read_grant_does_not_allow_writes(tmp_path) -> None:
    """Approving a read granted the folder for writes too."""
    asked = Asked("allowed")
    policy = _policy(tmp_path, approver=asked)
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    assert _run(policy, _event("read_file", {"path": (outside / "a.txt").as_posix()})).cancel_tool is False
    assert asked.calls[-1][1]["access"] == "read"
    _run(policy, _event("create_file", {"path": (outside / "b.txt").as_posix(), "content": "x"}))
    assert [k for k, _ in asked.calls] == ["access", "access"]      # the write asked again
    assert asked.calls[-1][1]["access"] == "write"
    # A write grant covers reads in that folder.
    _run(policy, _event("read_file", {"path": (outside / "c.txt").as_posix()}))
    assert len(asked.calls) == 2


def test_a_file_at_a_drive_root_or_home_grants_only_itself(tmp_path, monkeypatch) -> None:
    """A read of C:/x.txt granted all of C:/."""
    home = tmp_path / "home"
    (home / "docs").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    asked = Asked("allowed")
    policy = _policy(tmp_path, approver=asked)
    first = (home / "a.txt").as_posix()
    _run(policy, _event("read_file", {"path": first}))
    assert Path(asked.calls[-1][1]["folder"]) == Path(first).resolve()   # the file, not the home folder
    _run(policy, _event("read_file", {"path": (home / "b.txt").as_posix()}))
    assert len(asked.calls) == 2                                      # a sibling asks again
    root = Path(tmp_path.anchor)
    _run(policy, _event("read_file", {"path": (root / "x.txt").as_posix()}))
    assert Path(asked.calls[-1][1]["folder"]) == (root / "x.txt").resolve()


def test_an_unknown_tool_is_left_to_strands(tmp_path) -> None:
    unknown = _run(_policy(tmp_path, approver=Asked()), _event("no_such_tool", {}, registered=False))
    assert unknown.cancel_tool is False                  # left to Strands' own "not found"


def test_create_document_images_are_reads_like_any_other(tmp_path) -> None:
    """An image line could embed any picture on the disk into a document unchecked."""
    outside = tmp_path / "Private"
    outside.mkdir()
    asked = Asked("denied")
    content = f"# Doc\n\n![x]({(outside / 'photo.png').as_posix()})\n"
    event = _run(_policy(tmp_path, approver=asked), _event("create_file", {"path": "out.docx", "content": content}))
    assert asked.calls and asked.calls[0][1]["access"] == "read" and "The user declined" in event.cancel_tool
    fine = "# Doc\n\n![a](chart.png)\n\n![b](asset:0123456789ab/p1-1.png)\n"
    assert _run(_policy(tmp_path, approver=Asked()),
                _event("create_file", {"path": "out.docx", "content": fine})).cancel_tool is False
