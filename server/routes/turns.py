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
from server.views import _run_view


def register(api: Any, state: Any) -> None:
    # -------------------------------------------------------------- turns --

    @api.post("/chats/{chat_id}/messages")
    async def send(chat_id: str, body: SendMessage) -> dict[str, Any]:
        state.require_chat(chat_id)
        if not body.text.strip() and not body.files:
            raise HTTPException(422, "empty message")
        files, refs = state.chats.attachments(chat_id, body.files, body.refs)
        # Checked before inserting, so a 409 never leaves a stranded turn.
        state.ensure_run_slot()
        turn = state.chats.send(chat_id, body.text, files, refs)
        run = state.launch(turn, thinking=state.thinking(body.thinking), page=body.page)
        return {"run": _run_view(run), "chat": state.view(chat_id)}

    @api.post("/turns/{turn_id}/retry")
    async def retry(turn_id: str, body: RetryTurn | None = None) -> dict[str, Any]:
        turn = state.require_turn(turn_id)
        state.ensure_run_slot()
        new, earlier = state.chats.retry(turn)
        # Newest first: the version the user just rejected is the one most worth steering away from.
        previous = [answer_of(json.loads(v["render_json"] or "[]")) for v in earlier]
        run = state.launch(new, thinking=state.thinking(body.thinking if body else None),
                           retry=RetryPlan(previous=[p for p in previous if p.strip()]),
                           page=body.page if body else None)
        return {"run": _run_view(run), "chat": state.view(turn["chat_id"])}

    @api.post("/turns/{turn_id}/edit")
    async def edit(turn_id: str, body: EditTurn) -> dict[str, Any]:
        turn = state.require_turn(turn_id)
        files = body.files if body.files is not None else json.loads(turn["files_json"] or "[]")
        refs = body.refs if body.refs is not None else json.loads(turn.get("refs_json") or "[]")
        if not body.text.strip() and not files:
            raise HTTPException(422, "empty message")
        files, refs = state.chats.attachments(turn["chat_id"], files, refs)
        state.ensure_run_slot()
        new = await state.chats.edit(turn_id, body.text, files, refs)
        run = state.launch(new, thinking=state.thinking(body.thinking), page=body.page)
        return {"run": _run_view(run), "chat": state.view(new["chat_id"])}

    @api.post("/turns/{turn_id}/select")
    async def select(turn_id: str, body: SelectTurn) -> dict[str, Any]:
        turn = state.require_turn(turn_id)
        if state.runs.active_for_chat(turn["chat_id"]):
            raise HTTPException(409, "wait for the current answer to finish")
        state.chats.switch(turn_id, body.delta)
        return state.view(turn["chat_id"])
