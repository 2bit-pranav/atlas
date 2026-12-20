"""What a tool call touches: every path, what it does there, and whether that path is
a file the user attached. The floor and the permission grid both read this one
description, so they cannot disagree about a call."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from strands.tools.mcp.mcp_agent_tool import MCPAgentTool

from agent.safety.placement import locate
from agent.safety.scope import Scope
from agent.tools.writing.references import referenced
from agent.windows.paths import drive_path, windows_path

#: What each of Atlas's file tools does to its `path`.
TOOL_ACTIONS = {
    **{name: "read" for name in ("read_file", "find_files", "list_folder", "copy_file")},
    "create_file": "create",
    "move_file": "change", "delete_file": "delete",
}
#: Tools that also create their `destination` (copy_file reads its `path`, move_file changes it).
DESTINATION_TOOLS = {"copy_file", "move_file"}
#: MCP argument names that hold a path (the filesystem server's, and common ones).
MCP_PATH_KEYS = {"path", "paths", "source", "destination", "file", "filename", "directory", "dir"}

#: A Markdown image's source: `![caption](source)`.
_IMAGE = re.compile(r"!\[[^\]]*\]\(([^)]+)\)")
_DRIVE = re.compile(r"^(?:[A-Za-z]:[/\\]|/[A-Za-z]/)")


@dataclass(frozen=True)
class Effect:
    """One thing a call does: an action (read < create < change < delete) at a path."""

    action: str
    path: Path
    #: It changes or deletes a file the user attached: asks in every mode.
    upload: bool = False

    @property
    def writes(self) -> bool:
        return self.action != "read"


def effects(name: str, args: dict[str, Any], tool: Any, scope: Scope) -> list[Effect]:
    """Every path the call touches, placed exactly as the tool will place it. Tools with
    no file effect (calculate, the page tools) have none."""
    found = [Effect(action, path) for action, path in _touched(name, args, tool, scope)]
    return [Effect(e.action, e.path, upload=True) if e.action in ("change", "delete") and scope.is_upload(e.path)
            else e for e in found]


def _touched(name: str, args: dict[str, Any], tool: Any, scope: Scope) -> list[tuple[str, Path]]:
    out: list[tuple[str, Path]] = []
    raw = args.get("path")
    if name in TOOL_ACTIONS and isinstance(raw, str) and raw:
        action = TOOL_ACTIONS[name]
        out.append((action, scope.place_new(raw) if action == "create" else scope.place(raw)))
        dest = args.get("destination")
        if name in DESTINATION_TOOLS and isinstance(dest, str) and dest:
            out.append(("create", scope.place_target(dest)))
    if name == "read_file":
        out += [("read", scope.place(f)) for f in _strings(args.get("against"))]   # the version it compares with
        if args.get("fields") and isinstance(raw, str) and raw:
            from agent.tools.reading.read_file import fields_output

            out.append(("create", scope.place_new(fields_output(raw))))   # the table it saves
    if name == "run_skill" and isinstance(args.get("args"), list):
        from agent.tools.run_skill import skill_effects

        out += skill_effects(args["args"], scope.place_new)
    if name == "create_file":
        content = str(args.get("content", ""))
        out += [("read", scope.place(f)) for f in referenced(content)]   # a reference copies from it
        # Embedded pictures are read too, or a document could carry any picture on the disk.
        for src in _IMAGE.findall(content):
            src = src.strip().strip("<>")
            if src.startswith(("asset:", "http://", "https://", "data:")):
                continue   # asset: resolves only for the chat that owns it (ingest/store.py)
            p = Path(windows_path(src)) if src.startswith("/") else Path(src)
            out.append(("read", p if p.is_absolute() else scope.workspace / p))
    elif isinstance(tool, MCPAgentTool):
        # An MCP tool is a change unless the server says it only reads; any string that looks
        # like a drive path is one, so Atlas's own files stay out of reach of every server.
        notes = getattr(tool.mcp_tool, "annotations", None)
        action = ("read" if getattr(notes, "read_only_hint", False)
                  else "delete" if getattr(notes, "destructive_hint", False) else "change")
        out += [(action, Path(windows_path(drive_path(s)))) for s in _strings(args) if _DRIVE.match(s)]
    return out


def mcp_args(args: Any, scope: Scope) -> Any:
    """An MCP call's arguments as its server needs them: Windows drive paths (the filesystem
    server read `/c/Users/x` as `C:\\c\\Users\\x`) and relative paths placed like every
    other tool's (it resolved them against its first folder, Atlas's chats folder)."""
    fixed = _drive_paths(args)
    if isinstance(fixed, dict):
        fixed = {k: _placed(v, scope) if k in MCP_PATH_KEYS else v for k, v in fixed.items()}
    return fixed


def _drive_paths(value: Any) -> Any:
    if isinstance(value, str):
        return drive_path(value)
    if isinstance(value, list):
        return [_drive_paths(v) for v in value]
    if isinstance(value, dict):
        return {k: _drive_paths(v) for k, v in value.items()}
    return value


def _placed(value: Any, scope: Scope) -> Any:
    if isinstance(value, list):
        return [_placed(v, scope) for v in value]
    if isinstance(value, str) and value.strip():
        found = locate(value, scope.workspace, scope.folders)
        return str(found) if found is not None else value
    return value


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value] if value else []
    if isinstance(value, list):
        return [s for v in value for s in _strings(v)]
    if isinstance(value, dict):
        return [s for v in value.values() for s in _strings(v)]
    return []


__all__ = ["DESTINATION_TOOLS", "TOOL_ACTIONS", "Effect", "effects", "mcp_args"]
