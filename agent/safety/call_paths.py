"""Which paths a tool call touches (file tools, shell, MCP), and the path
rewrites made before the checks see them."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from strands.tools.mcp.mcp_agent_tool import MCPAgentTool

from agent.platform.winpaths import drive_path, windows_path
from agent.safety.scope import Scope
from agent.tools.documents.references import referenced

#: What each of Atlas's file tools does to its `path`, for the floor and the grid. The
#: harness `write` is not here: it creates or changes, by whether the file exists.
TOOL_ACTIONS = {
    **{name: "read" for name in ("read_text", "read_image", "read_pdf", "read_docx", "read_xlsx",
                                 "find_files", "list_folder", "copy_file")},
    "create_document": "create", "edit_docx": "change", "set_cell": "change", "edit": "change",
    "move_file": "change", "delete_file": "delete",
    # The pipelines (tools/pipelines.py) create `path`; their inputs are in PIPELINE_INPUTS.
    "extract_table": "create", "write_summary": "create", "compare_documents": "create", "fill_template": "create",
}
#: The pipelines' input arguments: every file they name is read.
PIPELINE_INPUTS = {"extract_table": ("files",), "write_summary": ("file",), "compare_documents": ("old", "new"),
                   "fill_template": ("template",),
                   # replace_text reads `files` and writes changed copies into the workspace only
                   # (documents/tool.py); grid.py adds its "change", so a tainted chat asks first.
                   "replace_text": ("files",)}


def pipeline_inputs(name: str, args: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for key in PIPELINE_INPUTS.get(name, ()):
        value = args.get(key)
        out += [str(v) for v in (value if isinstance(value, list) else [value]) if isinstance(v, str) and v]
    return out
#: Tools that also create their `destination` (copy_file reads its `path`, move_file changes it).
DESTINATION_TOOLS = {"copy_file", "move_file"}


#: Absolute Windows paths inside a shell command: `/c/...`, `C:/...` or `C:\\...`,
#: optionally quoted. POSIX system paths (`/tmp`, `/usr/bin`) are the shell's
#: own and are not checked.
_DRIVE = r"""(?:/[A-Za-z]/|[A-Za-z]:[/\\])"""


_SHELL_PATH = re.compile(
    rf'''"({_DRIVE}[^"]*)"|'({_DRIVE}[^']*)'|(?:^|(?<=[\s=]))({_DRIVE}[^\s"';|&<>]*)''')


def _shell_paths(command: str) -> list[str]:
    """Quoted paths whole (they may contain spaces), unquoted ones up to a space."""
    return [next(g for g in m if g) for m in _SHELL_PATH.findall(command)]


# ---------------------------------------------------------------- helpers --


_QUOTED = re.compile(r"""("(?:[^"\\]|\\.)*"|'[^']*')""")


_BARE_DRIVE = re.compile(r"""(?<![\w/])([A-Za-z]):\\([^\s"'|;&<>()]*)""")


def _unbackslash(command: str) -> str:
    """Unquoted `C:\\Users\\x` in a bash command, as `C:/Users/x`.

    Bash takes a backslash outside quotes as an escape, so the model's
    `python C:\\Users\\...\\merge_pdf.py` ran as `C:UserspranaDesktop...` and failed.
    Forward slashes mean the same path to bash and to Windows programs. Quoted
    paths are left alone: there the backslashes survive.
    """
    parts = _QUOTED.split(command)
    for i in range(0, len(parts), 2):  # even parts are outside quotes
        parts[i] = _BARE_DRIVE.sub(lambda m: f"{m[1]}:/" + m[2].replace("\\", "/"), parts[i])
    return "".join(parts)


#: MCP argument names that hold a path (the filesystem server's, and common ones).
_PATH_KEYS = {"path", "paths", "source", "destination", "file", "filename", "directory", "dir"}


def _rewrite(value: Any) -> Any:
    if isinstance(value, str):
        return drive_path(value)
    if isinstance(value, list):
        return [_rewrite(v) for v in value]
    if isinstance(value, dict):
        return {k: _rewrite(v) for k, v in value.items()}
    return value


def _paths_of(name: str, args: dict[str, Any], tool: Any, scope: Scope) -> list[tuple[Path, bool]]:
    """The paths a call touches, and whether it writes. Relative paths too: they
    are placed as the tool will place them (`Scope.place`), so `../x` is checked."""
    out: list[tuple[Path, bool]] = []
    if (name in TOOL_ACTIONS or name == "write") and isinstance(args.get("path"), str) and args["path"]:
        # A tool that creates places its new file as it does: a bare name in the workspace.
        place = scope.place_new if TOOL_ACTIONS.get(name) == "create" else scope.place
        out.append((place(args["path"]), TOOL_ACTIONS.get(name) != "read"))
    if name in DESTINATION_TOOLS and isinstance(args.get("destination"), str) and args["destination"]:
        out.append((scope.place_target(args["destination"]), True))
    out += [(scope.place(f), False) for f in pipeline_inputs(name, args)]
    if name == "run_skill" and isinstance(args.get("args"), list):
        from agent.tools.skills_run import skill_effects

        out += [(p, action != "read") for action, p in skill_effects(args["args"], scope.place_new)]
    if name == "create_document":
        out += [(scope.place(f), False) for f in referenced(str(args.get("content", "")))]
        # Images in the Markdown are files it reads and embeds: checked like any read,
        # or a document could carry any picture on the disk (or Atlas's own files).
        for src in _IMAGE.findall(str(args.get("content", ""))):
            src = src.strip().strip("<>")
            if src.startswith(("asset:", "http://", "https://", "data:")):
                continue  # asset: resolves only for the chat that owns it (ingest/store.py)
            p = Path(windows_path(src)) if src.startswith("/") else Path(src)
            out.append((p if p.is_absolute() else scope.workspace / p, False))  # as create() places it
    elif name == "shell":
        for raw in _shell_paths(str(args.get("command", ""))):
            out.append((Path(windows_path(_trim(raw))), False))
    elif isinstance(tool, MCPAgentTool):
        for raw in _strings(args):
            if re.match(r"^(?:[A-Za-z]:[/\\]|/[A-Za-z]/)", raw):
                out.append((Path(windows_path(drive_path(raw))), True))
    return out


#: A Markdown image's source: `![caption](source)`.
_IMAGE = re.compile(r"!\[[^\]]*\]\(([^)]+)\)")


def _trim(raw: str) -> str:
    """Punctuation after a path in prose or a command (`a.txt,` `(x.pdf)` `end.`),
    never a path's own `..`: stripping it turned `allowed/..` into `allowed/`."""
    raw = raw.rstrip(",)")
    return raw[:-1] if raw.endswith(".") and not raw.endswith(("/.", "\\.", "..")) else raw


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [s for v in value for s in _strings(v)]
    if isinstance(value, dict):
        return [s for v in value.values() for s in _strings(v)]
    return []


__all__ = ["DESTINATION_TOOLS", "TOOL_ACTIONS"]
