"""Turns: send a message, retry the last answer, edit any message, switch versions."""

from __future__ import annotations

import json
from typing import Any

from fastapi import HTTPException

from agent.model.build import RetryPlan
from server.run.transcript import answer_of
from server.schemas import (
    EditTurn,
    RetryTurn,
    SelectTurn,
    SendMessage,
)


def register(api: Any, backend: Any) -> None:
    # -------------------------------------------------------------- turns --

    @api.post("/chats/{chat_id}/turns")
    async def create_turn(chat_id: str, body: SendMessage) -> dict[str, Any]:
        backend.require_chat(chat_id)
        if not body.text.strip() and not body.files:
            raise HTTPException(422, "empty message")
        files, refs = backend.chats.attachments(chat_id, body.files, body.refs)
        # Checked before inserting, so a 409 never leaves a stranded turn.
        backend.ensure_run_slot()
        turn = backend.chats.send(chat_id, body.text, files, refs)
        run = backend.launch(turn, thinking=backend.thinking(body.thinking), page=body.page)
        return {"run": run.view(), "chat": backend.view(chat_id)}

    @api.post("/turns/{turn_id}/retry")
    async def retry(turn_id: str, body: RetryTurn | None = None) -> dict[str, Any]:
        turn = backend.require_turn(turn_id)
        backend.ensure_run_slot()
        new, earlier = backend.chats.retry(turn)
        # Newest first: the version the user just rejected is the one most worth steering away from.
        previous = [answer_of(json.loads(v["render_json"] or "[]")) for v in earlier]
        run = backend.launch(new, thinking=backend.thinking(body.thinking if body else None),
                           retry=RetryPlan(previous=[p for p in previous if p.strip()]),
                           page=body.page if body else None)
        return {"run": run.view(), "chat": backend.view(turn["chat_id"])}

    @api.post("/turns/{turn_id}/edit")
    async def edit(turn_id: str, body: EditTurn) -> dict[str, Any]:
        turn = backend.require_turn(turn_id)
        files = body.files if body.files is not None else json.loads(turn["files_json"] or "[]")
        refs = body.refs if body.refs is not None else json.loads(turn.get("refs_json") or "[]")
        if not body.text.strip() and not files:
            raise HTTPException(422, "empty message")
        files, refs = backend.chats.attachments(turn["chat_id"], files, refs)
        backend.ensure_run_slot()
        new = await backend.chats.edit(turn_id, body.text, files, refs)
        run = backend.launch(new, thinking=backend.thinking(body.thinking), page=body.page)
        return {"run": run.view(), "chat": backend.view(new["chat_id"])}

    @api.post("/turns/{turn_id}/select")
    async def select(turn_id: str, body: SelectTurn) -> dict[str, Any]:
        turn = backend.require_turn(turn_id)
        if backend.runs.active_for_chat(turn["chat_id"]):
            raise HTTPException(409, "wait for the current answer to finish")
        backend.chats.switch(turn_id, body.delta)
        return backend.view(turn["chat_id"])
