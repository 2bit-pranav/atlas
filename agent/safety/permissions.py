"""The permission grid: for each mode, zone and action, whether a call runs, asks or is refused.

    zone     workspace (this chat's folder), folders (Settings > Access), upload (a file
             the user attached), elsewhere, system (Windows, Program Files, a drive root).
             Atlas's own files are the floor, refused before the grid is read.
    action   read < create < change < delete
    mode     look (reads only), ask (the default), work (changes in the folders without
             asking; deleting there still asks)

Once a chat has read outside content, every change and delete, and every create outside
the workspace, asks (policy.py).
"""

from __future__ import annotations

from pathlib import Path

from agent.safety.effects import Effect
from agent.safety.scope import Scope, _absolute

ACTIONS = ("read", "create", "change", "delete")
MODES = ("look", "ask", "work")

R, A, X = "run", "ask", "refuse"
#: mode -> zone -> verdict per action, in ACTIONS order.
PERMISSIONS: dict[str, dict[str, tuple[str, str, str, str]]] = {
    "look": {"workspace": (R, R, R, R), "folders": (R, X, X, X),
             "elsewhere": (A, X, X, X), "system": (A, X, X, X), "upload": (R, X, X, X)},
    "ask": {"workspace": (R, R, R, R), "folders": (R, R, A, A),
            "elsewhere": (A, A, A, A), "system": (A, X, X, X), "upload": (R, R, A, A)},
    "work": {"workspace": (R, R, R, R), "folders": (R, R, R, A),
             "elsewhere": (A, A, A, A), "system": (A, X, X, X), "upload": (R, R, A, A)},
}


def zone(effect: Effect, scope: Scope) -> str:
    """Where an effect lands. The readable roots (the skills, the Python install) count as
    folders for reading only."""
    if effect.upload:
        return "upload"
    target = _absolute(effect.path)
    if _within(target, scope.workspace):
        return "workspace"
    if any(_within(target, f) for f in [*scope.folders, *(scope.readable if effect.action == "read" else [])]):
        return "folders"
    return "system" if _system(target) else "elsewhere"


def verdict(mode: str, where: str, action: str) -> str:
    return PERMISSIONS.get(mode, PERMISSIONS["ask"])[where][ACTIONS.index(action)]


def _within(path: Path, root: Path) -> bool:
    root = _absolute(root)
    return path == root or root in path.parents


def _system(path: Path) -> bool:
    """Windows, Program Files, ProgramData, a drive root itself."""
    if path == Path(path.anchor):
        return True
    top = path.parts[1].lower() if len(path.parts) > 1 else ""
    return top in ("windows", "program files", "program files (x86)", "programdata")


__all__ = ["ACTIONS", "PERMISSIONS", "MODES", "verdict", "zone"]
