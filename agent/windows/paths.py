"""Path forms on Windows: what the model is shown, and the `/c/Users/...` forms
it may still type, read as `C:/Users/...`."""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

# ----------------------------------------------------------------- paths --

_MSYS = re.compile(r"^/([A-Za-z])(?:/|$)(.*)$")


_SLASH_DRIVE = re.compile(r"^/([A-Za-z]):[/\\]?(.*)$")


def drive_path(path: str) -> str:
    """`/c/Users/x` or `/C:/Users/x` -> `C:/Users/x`; anything else unchanged.

    Only the drive forms, never other POSIX paths: used on MCP arguments,
    where a string that merely starts with `/` may be a URL path or a pattern.
    """
    if sys.platform != "win32" or not path.startswith("/"):
        return path
    for pattern in (_SLASH_DRIVE, _MSYS):
        if (m := pattern.match(path)) is not None:
            return f"{m.group(1).upper()}:/{m.group(2)}"
    return path


def windows_path(path: str) -> str:
    """`/c/Users/x` or `/C:/Users/x` -> `C:/Users/x`. Anything else unchanged."""
    if sys.platform != "win32":
        return path
    for pattern in (_SLASH_DRIVE, _MSYS):
        if (m := pattern.match(path)) is not None:
            return f"{m.group(1).upper()}:/{m.group(2)}"
    return path if os.path.isabs(path) else os.path.join(os.getcwd(), path)


def model_path(path: str | Path) -> str:
    """How a path is written when the model is told about it: `C:/Users/...`.
    Forward slashes, so a path copied into JSON needs no escaping."""
    p = Path(path).resolve()
    return p.as_posix() if sys.platform == "win32" else str(p)


#: The chat's workspace as the model may write it, in every tool and the policy's checks.
_WORKSPACE_VAR = re.compile(r"^(?:\$ATLAS_WORKSPACE|\$\{ATLAS_WORKSPACE\}|%ATLAS_WORKSPACE%)(?=$|[/\\])")


def expand_workspace(raw: str, workspace: Path) -> str:
    """`$ATLAS_WORKSPACE/x` as the workspace's own path; anything else unchanged.

    `$ATLAS_WORKSPACE/c/Users/.../Downloads/a.pdf` is a full path the model glued to the
    variable: it is that path, not a folder `c` in the workspace. Read as the workspace's,
    a delete in Downloads ran unasked and failed only because no such file was there
    (2026-11-26)."""
    m = _WORKSPACE_VAR.match(raw)
    if m is None:
        return raw
    rest = raw[m.end():].replace("\\", "/")
    glued = drive_path(rest)   # the drive forms only: `/report.docx` stays the workspace's
    if glued != rest and Path(glued).parent.is_dir():
        return glued
    return Path(workspace).as_posix() + raw[m.end():]


def shown_in(workspace: Path):
    """How a chat shows the model a path: a file in the workspace by its name (the
    tools find it there), the workspace itself as `$ATLAS_WORKSPACE`, anything else
    in full. The workspace's own path holds a 32-character chat id, which the model
    copied wrong and landed in another chat's folder (2026-11-05)."""
    ws = Path(workspace).resolve()

    def shown(path: str | Path) -> str:
        p = Path(path).resolve()
        if p == ws:
            return "$ATLAS_WORKSPACE"
        return p.relative_to(ws).as_posix() if ws in p.parents else model_path(p)
    return shown
