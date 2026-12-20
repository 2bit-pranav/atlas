"""Settings as the running backend sees them: saved values merged with what
the running servers were started with."""


from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from agent.config import dirs as paths
from agent.config.settings import (
    TIERS,
    Settings,
    SettingsError,
    parse_settings,
    restart_tier_values,
    set_path,
    write_settings,
)
from server.state import Atlas

# ---------------------------------------------------------------- helpers --


def _live_settings(on_disk: dict[str, Any], boot: Settings) -> Settings:
    """The file's LIVE values, with RESTART values held at what the process started with."""
    merged = json.loads(json.dumps(on_disk))
    for key, value in restart_tier_values(boot.model_dump(mode="json")).items():
        set_path(merged, key, value)
    return parse_settings(merged)


def _launched_restart_values(state: Atlas) -> dict[str, Any]:
    """What the running servers were started with.

    launched.json when the CLI wrote one (its `restart_settings` block is flat,
    `{"model.path": ...}`), otherwise this process's own start-up values.
    """
    launched = Path(os.environ.get("ATLAS_LAUNCHED") or paths.ROOT / "launched.json")
    if launched.is_file():
        try:
            flat = json.loads(launched.read_text(encoding="utf-8")).get("restart_settings")
            if isinstance(flat, dict) and flat:
                return flat
        except (OSError, json.JSONDecodeError):
            pass
    return restart_tier_values(state.boot.model_dump(mode="json"))


async def save(state: Atlas, patch: dict[str, Any]) -> None:
    """Write dotted keys to settings.json. LIVE keys apply on the next turn; RESTART keys
    at the next `atlas start`. Every settings change goes through here."""
    unknown = sorted(k for k in patch if k not in TIERS)
    if unknown:
        raise HTTPException(422, f"unknown setting(s): {unknown}")
    on_disk = json.loads(state.settings_path.read_text(encoding="utf-8"))
    for dotted, value in patch.items():
        set_path(on_disk, dotted, value)
    try:
        write_settings(state.settings_path, on_disk)
    except SettingsError as exc:
        raise HTTPException(422, str(exc)) from exc
    state.settings = _live_settings(on_disk, state.boot)
    # Servers whose arguments hold {atlas:folders} reconnect with the new list.
    await asyncio.to_thread(state.mcp.set_settings, state.settings)
    if any(k.startswith("access.") for k in patch):
        state.index.wake()   # new folders are indexed now, not in ten minutes
