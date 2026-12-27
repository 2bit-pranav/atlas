"""A chat's files: uploads, the workspace, downloads."""

from __future__ import annotations

import asyncio
import io
import mimetypes
import zipfile
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, Response

from agent.config import dirs
from agent.ingest.store import PENDING, store_for
from server.workspace import _scan, safe_name, unique_path

#: The largest file one upload may hold.
MAX_UPLOAD_BYTES = 200 * 1024 * 1024
#: The most a folder may hold to be downloaded as one zip (it is built in memory).
MAX_ZIP_BYTES = 500 * 1024 * 1024


def zip_folder(folder: Path) -> bytes:
    """A workspace folder as a zip, named as in the folder. Dot-files are Atlas's own and left out."""
    files = _scan(folder)
    if sum(size for size, _mtime in files.values()) > MAX_ZIP_BYTES:
        raise HTTPException(413, "the folder is too large to download as one zip")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name in sorted(files):
            z.write(folder / name, f"{folder.name}/{name}")
    return out.getvalue()


def register(api: Any, backend: Any) -> None:
    # --------------------------------------------------------------- files --

    @api.post("/chats/{chat_id}/files")
    async def upload(chat_id: str, request: Request) -> dict[str, Any]:
        backend.require_chat(chat_id)
        form = await request.form()
        upload_file = form.get("file")
        if upload_file is None or isinstance(upload_file, str):
            raise HTTPException(422, "no file part")
        folder = backend.workspace(chat_id)
        folder.mkdir(parents=True, exist_ok=True)
        target = unique_path(folder, safe_name(upload_file.filename or ""))
        name = target.name

        # Saved off the event loop (blocking I/O must not freeze an active run's
        # stream), then queued for ingest: a document is parsed while the user
        # is still typing, so the read tools only fetch.
        def _save() -> bool:
            written = 0
            with target.open("wb") as fh:
                while chunk := upload_file.file.read(1 << 20):
                    written += len(chunk)
                    if written > MAX_UPLOAD_BYTES:
                        break
                    fh.write(chunk)
            if written > MAX_UPLOAD_BYTES:
                target.unlink(missing_ok=True)
                return False
            return True

        if not await asyncio.to_thread(_save):
            raise HTTPException(413, f"the file is larger than {MAX_UPLOAD_BYTES >> 20} MB")
        await asyncio.to_thread(store_for(dirs.data_dir(backend.settings)).submit, target, chat_id)
        return {"name": name, "path": str(target), "size": target.stat().st_size,
                "type": mimetypes.guess_type(name)[0] or "application/octet-stream"}

    def workspace_file(chat_id: str, name: str) -> Path:
        backend.require_chat(chat_id)
        root = dirs.workspace(backend.settings, chat_id).resolve()
        target = (root / name).resolve()
        if root not in target.parents:
            raise HTTPException(400, "path escapes the chat directory")
        if not target.is_file():
            raise HTTPException(404, "no such file")
        return target

    @api.get("/chats/{chat_id}/ingest")
    async def ingest_status(chat_id: str, names: str = "") -> dict[str, Any]:
        """How far parsing has got for each named attachment (the composer's chips).

        `{name: {status, done, total}}`: `status` is queued, reading, ready or
        failed; `done`/`total` count a PDF's pages. A name that is not a parsed
        type, or not in this chat's workspace, is left out.
        """
        store = store_for(dirs.data_dir(backend.settings))

        def _one(name: str) -> dict[str, Any] | None:
            try:
                target = workspace_file(chat_id, name)
            except HTTPException:
                return None
            sha = store.submit(target, chat_id)   # owned already; queued again if it was lost
            if sha is None:
                return None
            e = store.entry(sha)
            if e is None:
                return {"status": "queued", "done": 0, "total": 0}
            pages = e["page_status"] or []
            done = sum(1 for s in pages if s not in PENDING)
            status = {"partial": "reading"}.get(e["status"], e["status"])
            return {"status": status, "done": done, "total": len(pages)}

        backend.require_chat(chat_id)
        wanted = [n for n in names.split(",") if n.strip()][:50]
        found = await asyncio.to_thread(lambda: {n: _one(n) for n in wanted})
        return {n: s for n, s in found.items() if s is not None}

    @api.delete("/chats/{chat_id}/files/{name:path}")
    async def remove_upload(chat_id: str, name: str) -> dict[str, Any]:
        """Remove an upload the user took off a message before sending it.

        Refused for a file any sent message used: that message's history, and
        any document made from it, still point at it.
        """
        target = workspace_file(chat_id, name)
        for row in backend.store.export_rows(chat_id)["turns"]:
            if any(f.get("name") == target.name for f in row["files"]):
                raise HTTPException(409, f"{target.name} was sent with a message and is kept")
        target.unlink()
        return {"deleted": name}

    @api.get("/chats/{chat_id}/files")
    async def list_chat_files(chat_id: str) -> list[dict[str, Any]]:
        """Every file in the chat's workspace, newest first. Outlives any edit."""
        backend.require_chat(chat_id)
        root = backend.workspace(chat_id)
        entries = [{"name": name, "size": size, "path": str(root / name),
                    "modified": mtime // 1_000_000,
                    "type": mimetypes.guess_type(name)[0] or "application/octet-stream"}
                   for name, (size, mtime) in _scan(root).items()]
        return sorted(entries, key=lambda e: e["modified"], reverse=True)

    @api.get("/chats/{chat_id}/files/{name:path}")
    async def download(chat_id: str, name: str, download: bool = False) -> Response:
        """A workspace file, downloaded. Raster images are shown inline (attachment
        thumbnails); nothing else is, so a file the agent wrote (HTML, SVG) never
        runs as a page on Atlas's own origin. A folder (the changed copies of several
        files, tools/run_skill.py) comes as one zip."""
        backend.require_chat(chat_id)
        root = dirs.workspace(backend.settings, chat_id).resolve()
        folder = (root / name).resolve()
        if root in folder.parents and folder.is_dir():
            data = await asyncio.to_thread(zip_folder, folder)
            return Response(data, media_type="application/zip", headers={
                "Content-Disposition": f'attachment; filename="{safe_name(folder.name)}.zip"',
                "X-Content-Type-Options": "nosniff"})
        target = workspace_file(chat_id, name)
        kind = mimetypes.guess_type(target.name)[0] or ""
        if download or not kind.startswith("image/") or kind == "image/svg+xml":
            return FileResponse(target, filename=target.name, headers={"X-Content-Type-Options": "nosniff"})
        return FileResponse(target, headers={"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"})
