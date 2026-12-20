"""`Chats`: what the user does to a chat, with the turn tree, snapshots, workspace, trace and parsed
documents kept in step. The server's routes only translate HTTP (server/routes/chats.py, turns.py)."""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from typing import Any

from agent.chats import trace
from agent.chats.snapshots import Snapshots
from agent.chats.store import COMPLETED, RUNNING, ChatStore, TreeError
from agent.config import dirs
from agent.config.settings import Settings
from agent.ingest.store import store_for


class ChatError(Exception):
    """Why the operation cannot be done; `kind` is "missing", "conflict" or "invalid"."""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind


class Chats:
    def __init__(self, settings: Settings, store: ChatStore) -> None:
        self.settings = settings
        self.store = store

    def workspace(self, chat_id: str) -> Path:
        path = dirs.workspace(self.settings, chat_id)
        path.mkdir(parents=True, exist_ok=True)
        return path

    def attachments(self, chat_id: str, files: list[dict[str, Any]],
                    refs: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """A message's attachments and quoted passages, as files of this chat. A path must name a file in
        the chat's folder: the client sent paths back and the server opened whatever they named, so
        anyone who could send a message could attach any file on the disk. A quoted passage keeps no
        path of the client's (the run fills it from the file's name)."""
        root = self.workspace(chat_id).resolve()
        own: list[dict[str, Any]] = []
        for f in files:
            raw = str(f.get("path") or f.get("name") or "") if isinstance(f, dict) else ""
            target = (root / raw).resolve() if raw else root     # an absolute path stays itself
            if root not in target.parents or not target.is_file():
                raise ChatError("invalid", f"{Path(raw).name or 'that attachment'} is not a file of this chat: attach it again")
            own.append({**f, "name": f.get("name") or target.name, "path": str(target)})
        return own, [{k: v for k, v in r.items() if k != "path"} for r in refs if isinstance(r, dict)]

    # ------------------------------------------------------------- turns --

    def send(self, chat_id: str, text: str, files: list[dict[str, Any]], refs: list[dict[str, Any]]) -> dict[str, Any]:
        """A new turn after the last one; the chat's first words become its title."""
        leaf = self.store.leaf(chat_id)
        if leaf is not None and leaf["status"] != COMPLETED:
            raise ChatError("conflict", "the last answer did not complete: retry or edit it first")
        turn = self.store.insert_turn(chat_id, text, parent_turn_id=leaf["id"] if leaf else None,
                                      before_snap=leaf["after_snap"] if leaf else None, files=files, refs=refs)
        if first_words := " ".join(text.split())[:60]:
            self.store.set_title(chat_id, first_words, only_if_empty=True)
        return turn

    def retry(self, turn: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """A new version of the last answer, and the earlier versions, newest first."""
        if turn["status"] == RUNNING:
            raise ChatError("conflict", "that turn is still running")
        if not self.store.is_leaf(turn["id"]):
            raise ChatError("conflict", "only the last answer can be retried; edit earlier turns")
        earlier = list(reversed(self.store.versions_of(turn["id"])))
        new = self.store.insert_turn(turn["chat_id"], turn["user_text"], parent_turn_id=turn["parent_turn_id"],
                                     before_snap=turn["before_snap"], files=json.loads(turn["files_json"] or "[]"),
                                     refs=json.loads(turn.get("refs_json") or "[]"))
        return new, earlier

    async def edit(self, turn_id: str, text: str, files: list[dict[str, Any]], refs: list[dict[str, Any]]) -> dict[str, Any]:
        """The turn asked again with new words. Destructive by design: the turns after it answered a
        question no longer asked. Files in the workspace are never touched: what those turns made stays."""
        try:
            old, snaps = self.store.cut_from(turn_id)
        except TreeError as exc:
            raise ChatError("missing", str(exc)) from exc
        await Snapshots(self.settings, old["chat_id"]).delete_snapshots(snaps)
        return self.store.insert_turn(old["chat_id"], text, parent_turn_id=old["parent_turn_id"],
                                      before_snap=old["before_snap"], files=files, refs=refs)

    def switch(self, turn_id: str, delta: int) -> None:
        """`<` / `>`: show another version. One query, no snapshot read."""
        ids = [v["id"] for v in self.store.versions_of(turn_id)]
        self.store.select(ids[max(0, min(ids.index(turn_id) + delta, len(ids) - 1))])

    # -------------------------------------------------------------- chats --

    async def delete(self, chat_id: str) -> None:
        """The chat and everything kept for it: snapshots, workspace, trace (it holds the whole
        conversation), and its parsed documents unless another chat has the same file."""
        self.store.delete_chat(chat_id)
        await Snapshots(self.settings, chat_id).delete_all()
        shutil.rmtree(dirs.workspace(self.settings, chat_id), ignore_errors=True)
        trace.delete_chat(dirs.data_dir(self.settings), chat_id)
        await asyncio.to_thread(store_for(dirs.data_dir(self.settings)).forget_chat, chat_id)

    async def export(self, chat_id: str) -> dict[str, Any]:
        """Everything needed to continue the chat elsewhere, version tree and snapshots included."""
        rows = self.store.export_rows(chat_id)
        snaps = await Snapshots(self.settings, chat_id).read_snapshots(t["after_snap"] for t in rows["turns"])
        return {"format": "atlas-chat", "version": 1, **rows, "snapshots": snaps}

    async def import_(self, data: dict[str, Any]) -> dict[str, Any]:
        if data.get("format") != "atlas-chat" or not isinstance(data.get("turns"), list):
            raise ChatError("invalid", "not an Atlas chat export")
        chat_id = self.store.import_rows(data.get("chat") or {}, data["turns"])
        await Snapshots(self.settings, chat_id).write_snapshots(data.get("snapshots") or {})
        return self.store.get_chat(chat_id)  # type: ignore[return-value]


__all__ = ["ChatError", "Chats"]
