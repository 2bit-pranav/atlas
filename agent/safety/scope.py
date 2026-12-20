"""What a turn may touch without asking: its workspace and the allowed folders, and
where a relative path lands (`locate`: the one rule every tool and check uses)."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from agent.safety.floor import AtlasFiles
from agent.windows.paths import expand_workspace, windows_path

#: The workspace variable and its separator, as the model writes it.
_WORKSPACE_PREFIX = re.compile(r"^(?:\$ATLAS_WORKSPACE|\$\{ATLAS_WORKSPACE\}|%ATLAS_WORKSPACE%)[/\\]+")


@dataclass
class Scope:
    """What a turn may touch without asking."""

    workspace: Path
    folders: list[Path] = field(default_factory=list)
    #: Read-only additions: the skills folder and the Python install that runs
    #: their scripts.
    readable: list[Path] = field(default_factory=list)
    #: Atlas's own files, refused whatever the folders allow (protected.py).
    protected: AtlasFiles | None = None
    #: The files the user attached to this chat (`upload_key` of each). They sit in
    #: the workspace, where everything runs unasked: changing or deleting one asks.
    uploads: frozenset[str] = frozenset()

    def is_upload(self, path: Path) -> bool:
        return bool(self.uploads) and upload_key(path) in self.uploads

    def place(self, raw: str) -> Path:
        """Where a file tool's `path` argument lands: an absolute path as given,
        a relative one where the tools put it (`placement.locate`, else the
        workspace). The access check runs on this, so `../` cannot slip past.
        `$ATLAS_WORKSPACE/x` is the workspace's x, here as in the shell."""
        expanded = expand_workspace(raw, self.workspace)
        rest = _WORKSPACE_PREFIX.sub("", raw)
        if expanded != raw and rest != raw and not Path(windows_path(expanded)).exists():
            # `$ATLAS_WORKSPACE/Downloads/x.pdf` with no such folder in the workspace is placed like
            # `Downloads/x.pdf`: placed in the workspace, a delete ran unasked and failed only because
            # no such file was there (2026-11-27).
            if found := locate(rest, self.workspace, self.folders):
                return found
        raw = expanded
        if raw.startswith("/") or Path(raw).is_absolute():
            return Path(windows_path(raw))
        return locate(raw, self.workspace, self.folders) or self.workspace / raw

    def place_new(self, raw: str) -> Path:
        """Where a file a tool creates lands. A bare name is the workspace's: placed like a
        read, an `invoices.xlsx` that already existed in Downloads drew the new one there as
        invoices-2.xlsx, out of the chat (2026-11-15). A path naming a folder is placed as usual."""
        expanded = expand_workspace(raw, self.workspace)
        if not Path(expanded).is_absolute() and not expanded.startswith("/") and "/" not in expanded.replace("\\", "/"):
            return self.workspace / expanded
        return self.place(raw)

    def place_target(self, raw: str) -> Path:
        """Where copy_file and move_file put `destination`: a folder that exists, else a new file
        (`place_new`). Placed like a read, a rename to a bare name met the user's earlier download
        of that name in Downloads and was refused as "already exists" (2026-11-19)."""
        found = self.place(raw)
        return found if found.is_dir() else self.place_new(raw)


def upload_key(path: Path | str) -> str:
    """One spelling per file, so a path the model typed matches the one that was saved."""
    return os.path.normcase(os.path.realpath(path))


def _absolute(path: Path) -> Path:
    try:
        return Path(path).expanduser().resolve()
    except OSError:
        return Path(path).expanduser().absolute()


def locate(path: str, workspace: Path, folders: list[Path]) -> Path | None:
    """Where a relative path belongs: the workspace first, then each allowed
    folder. An existing file wins; a new one (`Demo/Reports/x.xlsx`) goes
    where its folder already exists. None when the path is absolute, or names
    nothing anywhere (the caller then uses the workspace).

    The one rule for relative paths: the file and document tools, the
    skill scripts and the policy's checks all find the same
    `Demo/Invoices/x.pdf`, not the chat's workspace only.

    A candidate that leaves its folder (`../settings.json`) is never returned:
    a relative path only ever names something inside the folder it is found in.
    """
    if not path or path.startswith("/") or os.path.isabs(path):
        return None
    roots = [Path(workspace), *map(Path, folders)]
    inside = [(root, root / path) for root in roots if _within(root / path, root)]
    # "Downloads/demo/x.xlsx" or "Downloads", as the user says it: the allowed folder named so
    # (2026-11-19: "no folder Downloads/demo" cost a turn three calls).
    head, _, rest = path.replace("\\", "/").partition("/")
    inside += [(f, f / rest) for f in map(Path, folders)
               if f.name.lower() == head.lower() and _within(f / rest, f)]
    for _, candidate in inside:
        if candidate.exists():
            return candidate
    if Path(path).parent != Path("."):
        for _, candidate in inside:
            if candidate.parent.is_dir():
                return candidate
    return None


def _within(path: Path, root: Path) -> bool:
    """`path` is `root` or below it once `..` is resolved."""
    try:
        return Path(os.path.abspath(path)).is_relative_to(os.path.abspath(root))
    except (OSError, ValueError):
        return False


__all__ = ["Scope", "locate", "upload_key"]
