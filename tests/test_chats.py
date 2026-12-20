"""The chat tree (agent/chats/store.py) and the chat operations on it (chats.py): send, retry,
edit, version switching, delete, and crash recovery."""

from __future__ import annotations

import pytest

from agent.chats.store import ChatStore, TreeError


@pytest.fixture
def store(tmp_path):
    s = ChatStore(tmp_path / "atlas.db")
    yield s
    s.close()


def _turn(store: ChatStore, chat: str, text: str, parent: str | None, snap: str | None = None) -> str:
    turn = store.insert_turn(chat, text, parent_turn_id=parent, before_snap=snap)
    store.finish_turn(turn["id"], "completed", after_snap=f"snap-{text}")
    return turn["id"]


def _texts(store: ChatStore, chat: str) -> list[str]:
    return [t["user_text"] for t in store.path(chat)]


def test_messages_follow_each_other(store) -> None:
    chat = store.create_chat()["id"]
    a = _turn(store, chat, "a", None)
    b = _turn(store, chat, "b", a, "snap-a")
    assert _texts(store, chat) == ["a", "b"]
    assert store.leaf(chat)["id"] == b and store.is_leaf(b) and not store.is_leaf(a)


def test_a_retry_is_a_sibling_and_becomes_selected(store) -> None:
    chat = store.create_chat()["id"]
    a = _turn(store, chat, "a", None)
    b1 = _turn(store, chat, "b", a)
    b2 = _turn(store, chat, "b-retry", a)
    assert [t["id"] for t in store.versions_of(b1)] == [b1, b2]
    assert _texts(store, chat) == ["a", "b-retry"]
    store.select(b1)                                   # the "<" button
    assert _texts(store, chat) == ["a", "b"]


def test_each_version_keeps_its_own_follow_ups(store) -> None:
    chat = store.create_chat()["id"]
    a = _turn(store, chat, "a", None)
    b1 = _turn(store, chat, "b", a)
    _turn(store, chat, "c-under-b", b1)
    b2 = _turn(store, chat, "b2", a)
    _turn(store, chat, "c-under-b2", b2)
    store.select(b1)
    assert _texts(store, chat) == ["a", "b", "c-under-b"]
    store.select(b2)
    assert _texts(store, chat) == ["a", "b2", "c-under-b2"]


def test_edit_cuts_every_version_and_everything_below(store) -> None:
    chat = store.create_chat()["id"]
    a = _turn(store, chat, "a", None)
    b1 = _turn(store, chat, "b", a, "snap-a")
    c = _turn(store, chat, "c", b1)
    b2 = _turn(store, chat, "b2", a, "snap-a")
    cut, snaps = store.cut_from(b1)
    assert cut["id"] == b1 and cut["before_snap"] == "snap-a"
    assert sorted(snaps) == sorted(["snap-b", "snap-c", "snap-b2"])
    assert "snap-a" not in snaps                       # still the parent's
    assert all(store.get_turn(t) is None for t in (b1, c, b2))
    assert _texts(store, chat) == ["a"]


def test_editing_the_first_message_empties_the_chat(store) -> None:
    chat = store.create_chat()["id"]
    a = _turn(store, chat, "a", None)
    _turn(store, chat, "b", a)
    store.cut_from(a)
    assert store.path(chat) == []


def test_running_turns_become_interrupted_after_a_crash(store) -> None:
    chat = store.create_chat()["id"]
    store.insert_turn(chat, "left running", parent_turn_id=None, before_snap=None)
    assert [r["chat_id"] for r in store.mark_interrupted()] == [chat]
    assert store.leaf(chat)["status"] == "interrupted"


def test_unknown_turns_and_statuses_are_refused(store) -> None:
    with pytest.raises(TreeError):
        store.select("nope")
    with pytest.raises(TreeError):
        store.cut_from("nope")
    chat = store.create_chat()["id"]
    turn = store.insert_turn(chat, "x", parent_turn_id=None, before_snap=None)
    with pytest.raises(ValueError):
        store.finish_turn(turn["id"], "half-done")


def test_delete_chat_returns_its_snapshots(store) -> None:
    chat = store.create_chat()["id"]
    a = _turn(store, chat, "a", None)
    _turn(store, chat, "b", a)
    assert sorted(store.delete_chat(chat)) == ["snap-a", "snap-b"]
    assert store.get_chat(chat) is None and store.path(chat) == []


def test_the_task_list_carries_each_chats_last_status(store) -> None:
    chat = store.create_chat("t")["id"]
    first = store.insert_turn(chat, "a", parent_turn_id=None, before_snap=None)
    store.finish_turn(first["id"], "failed", error="x")
    assert next(c for c in store.list_chats() if c["id"] == chat)["last_status"] == "failed"


def test_recent_files_are_newest_first_and_once_each(store) -> None:
    chat = store.create_chat("Invoices")["id"]
    a = store.insert_turn(chat, "a", parent_turn_id=None, before_snap=None)
    store.finish_turn(a["id"], "completed", stats={"files": [{"name": "old.xlsx", "size": 1, "change": "created"}]})
    b = store.insert_turn(chat, "b", parent_turn_id=a["id"], before_snap=None)
    store.finish_turn(b["id"], "completed", stats={"files": [{"name": "new.docx", "size": 2, "change": "created"},
                                                             {"name": "old.xlsx", "size": 3, "change": "modified"}]})
    files = store.recent_files()
    assert [f["name"] for f in files] == ["new.docx", "old.xlsx"] and files[0]["chat_title"] == "Invoices"


def test_a_downloaded_input_is_not_listed_as_made(store) -> None:
    """read_pdf downloads a linked PDF into the workspace: the run read it, it did not make it."""
    chat = store.create_chat("Brief")["id"]
    t = store.insert_turn(chat, "summarise", parent_turn_id=None, before_snap=None)
    store.finish_turn(t["id"], "completed",
                      render=[{"kind": "tool", "name": "read_pdf", "args": {"path": "http://127.0.0.1:9/web/brief.pdf"},
                               "status": "success", "text": ""}],
                      stats={"files": [{"name": "brief.pdf", "size": 1, "change": "created"},
                                       {"name": "summary.docx", "size": 2, "change": "created"}]})
    assert [f["name"] for f in store.recent_files()] == ["summary.docx"]


def test_a_file_read_then_edited_is_listed_as_made(store) -> None:
    """Only a file downloaded to be read is an input; reading then editing an attachment made something."""
    chat = store.create_chat("Settings")["id"]
    t = store.insert_turn(chat, "tune it", parent_turn_id=None, before_snap=None)
    store.finish_turn(t["id"], "completed",
                      render=[{"kind": "tool", "name": "read_text", "args": {"path": "system.xml"}, "status": "success", "text": ""}],
                      stats={"files": [{"name": "system.xml", "size": 9, "change": "modified"}]})
    assert [f["name"] for f in store.recent_files()] == ["system.xml"]


def test_an_imported_chat_keeps_its_taint_and_page(store) -> None:
    chat = store.create_chat("from a page", source="extension", page_url="https://x.test/a", page_title="A")["id"]
    _turn(store, chat, "a", None)
    store.mark_tainted(chat)
    rows = store.export_rows(chat)
    copy = store.import_rows(rows["chat"], rows["turns"])
    assert store.is_tainted(copy) and _texts(store, copy) == ["a"]
    got = store.get_chat(copy)
    assert (got["source"], got["page_url"], got["page_title"]) == ("extension", "https://x.test/a", "A")


def test_chat_operations_say_why_they_cannot_be_done(tmp_path, store) -> None:
    """Chats (agent/chats/chats.py): the server maps each kind to its status code."""
    import asyncio

    from helpers import settings_file

    from agent.chats.chats import ChatError, Chats
    from agent.config.settings import load_settings

    chats = Chats(load_settings(settings_file(tmp_path)), store)
    chat = store.create_chat()["id"]
    first = chats.send(chat, "hello there", [], [])
    assert store.get_chat(chat)["title"] == "hello there"
    for call, kind in ((lambda: chats.send(chat, "again", [], []), "conflict"),             # the last did not finish
                       (lambda: asyncio.run(chats.import_({"format": "zip"})), "invalid"),
                       (lambda: chats.attachments(chat, [{"path": str(tmp_path / "settings.json")}], []), "invalid")):
        with pytest.raises(ChatError) as caught:
            call()
        assert caught.value.kind == kind
    store.finish_turn(first["id"], "completed", after_snap=None)
    chats.send(chat, "next", [], [])
    with pytest.raises(ChatError, match="only the last answer"):
        chats.retry(store.get_turn(first["id"]))
    workspace = chats.workspace(chat)
    (workspace / "made.txt").write_text("x")
    asyncio.run(chats.delete(chat))
    assert store.get_chat(chat) is None and not workspace.exists()
