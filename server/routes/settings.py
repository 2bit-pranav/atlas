"""Settings, models, and restarting the servers from the UI."""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from agent.config import dirs
from agent.config.settings import (
    TIERS,
    changed_restart_keys,
    flatten,
    parse_settings,
)
from agent.model import local as llama
from agent.skills.catalog import SkillCatalog
from agent.tools.registry import enabled_tools
from agent.tools.web import read_key, write_key


def register(api: Any, backend: Any) -> None:
    # ------------------------------------------------------------ settings --

    def settings_view() -> dict[str, Any]:
        on_disk = json.loads(backend.settings_path.read_text(encoding="utf-8"))
        return {
            "values": flatten(parse_settings(on_disk).model_dump(mode="json")),
            "tiers": {k: t.value for k, t in TIERS.items()},
            "pending_restart": changed_restart_keys(on_disk, backend.launched_restart_values()),
            "tools": {"atlas_tools": enabled_tools(backend.settings)},
            "skills": SkillCatalog(backend.settings).catalogue(),
            "mcp": backend.mcp.describe(),
            "paths": {"root": str(dirs.ROOT), "data": str(dirs.data_dir(backend.settings))},
            "modalities": backend.modalities(),
            # What the running model can do, from its files (thinking shows the composer's switch).
            "model": llama.effective(backend.boot),
            # Whether a key is set, never the key: this view is open to the extension too.
            "web": {"exa_key_set": bool(read_key(dirs.data_dir(backend.settings)))},
        }

    @api.put("/settings/exa-key")
    async def set_exa_key(body: dict[str, Any]) -> dict[str, Any]:
        """Set (or, empty, clear) the Exa key. The web UI's alone (not in EXTENSION_ROUTES);
        kept in the data folder, which the agent can never read."""
        key = body.get("key")
        if not isinstance(key, str) or len(key) > 200 or any(c.isspace() for c in key.strip()):
            raise HTTPException(422, "the key is one line of letters, digits and dashes")
        write_key(dirs.data_dir(backend.settings), key)
        return {"exa_key_set": bool(key.strip())}

    @api.get("/settings")
    async def get_settings() -> dict[str, Any]:
        return settings_view()

    @api.put("/settings")
    async def put_settings(patch: dict[str, Any]) -> dict[str, Any]:
        await backend.save_settings(patch)
        return settings_view()

    # ------------------------------------------------------------- models --

    @api.get("/models")
    async def list_models() -> dict[str, Any]:
        """The models in the models folder, for the Settings picker."""
        found = await asyncio.to_thread(llama.discover, dirs.models_dir(backend.settings))
        return {"models": [m.describe() for m in found], "loaded": backend.boot.model.name,
                "selected": backend.settings.model.name}

    # ------------------------------------------------------------ restart --

    @api.get("/restart")
    async def restart_status() -> dict[str, Any]:
        """How the last restart went: restarting, ready or failed (with why)."""
        status = os.environ.get("ATLAS_RESTART_STATUS")
        available = bool(os.environ.get("ATLAS_RESTART_REQUEST"))
        try:
            data = json.loads(Path(status).read_text(encoding="utf-8")) if status else {}
        except (OSError, json.JSONDecodeError):
            data = {}
        return {"available": available, **data}

    @api.post("/restart")
    async def restart() -> dict[str, Any]:
        """Ask `atlas start` to restart llama-server and this backend.

        The CLI watches for the request file; this process is replaced, so the
        UI polls GET /restart until it answers again.
        """
        request = os.environ.get("ATLAS_RESTART_REQUEST")
        if not request:
            raise HTTPException(409, "Atlas was not started with `atlas start`, so it cannot restart itself. "
                                     "Stop it and start it again by hand.")
        if backend.runs.active():
            raise HTTPException(409, "An answer is being written. Stop it or wait, then restart.")
        Path(request).write_text(str(int(time.time() * 1000)), encoding="utf-8")
        return {"ok": True}

