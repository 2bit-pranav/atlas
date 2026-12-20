"""Chats: list, create, read, rename, delete, export and import; and the memories they saved."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from agent.config import dirs
from server.schemas import (
    CreateChat,
    RenameChat,
)


def register(api: Any, backend: Any) -> None:

    @api.get("/chats")
    async def list_chats() -> list[dict[str, Any]]:
        return backend.store.list_chats()

    @api.get("/files/recent")
    async def list_recent_files() -> list[dict[str, Any]]:
        """Files runs made lately, across chats, for the home page. Still on disk only.
        The web UI's alone: not in the extension's routes."""
        files = backend.store.recent_files(limit=12)
        return [f for f in files if (dirs.workspace(backend.settings, f["chat_id"]) / f["name"]).is_file()][:6]

    @api.get("/memories")
    async def list_memories() -> list[dict[str, Any]]:
        """Every saved memory with its chat's title, newest first. The web UI's alone."""
        titles = {c["id"]: c.get("title") or "" for c in backend.store.list_chats()}
        return [{"id": m["id"], "text": m["text"], "chat_id": m["chat_id"], "chat_title": titles.get(m["chat_id"], ""),
                 "replaces": m["replaces"], "created_at": m["created_at"]} for m in backend.store.memories()]

    @api.delete("/memories/{memory_id}")
    async def delete_memory(memory_id: int) -> dict[str, int]:
        if not backend.store.delete_memory(memory_id):
            raise HTTPException(404, "no such memory")
        return {"deleted": memory_id}

    @api.post("/chats")
    async def create_chat(body: CreateChat | None = None) -> dict[str, Any]:
        if body is None:
            return backend.store.create_chat("")
        source = body.source if body.source in ("web", "extension") else "web"
        return backend.store.create_chat(body.title or "", source=source, page_url=body.page_url[:2000],
                                       page_title=body.page_title[:300])

    @api.get("/chats/{chat_id}")
    async def get_chat(chat_id: str) -> dict[str, Any]:
        return backend.view(chat_id)

    @api.patch("/chats/{chat_id}")
    async def rename_chat(chat_id: str, body: RenameChat) -> dict[str, Any]:
        backend.require_chat(chat_id)
        backend.store.set_title(chat_id, body.title.strip()[:200])
        return backend.store.get_chat(chat_id)  # type: ignore[return-value]

    @api.delete("/chats/{chat_id}")
    async def delete_chat(chat_id: str) -> dict[str, Any]:
        backend.require_chat(chat_id)
        if backend.runs.active_for_chat(chat_id):
            raise HTTPException(409, "cannot delete a chat with an active run")
        backend.chat_grants.pop(chat_id, None)
        await backend.chats.delete(chat_id)
        return {"deleted": chat_id}

    @api.get("/chats/{chat_id}/export")
    async def export_chat(chat_id: str) -> dict[str, Any]:
        backend.require_chat(chat_id)
        return await backend.chats.export(chat_id)

    @api.post("/chats/import")
    async def import_chat(body: dict[str, Any]) -> dict[str, Any]:
        return await backend.chats.import_(body)
