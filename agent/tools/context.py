"""`ToolContext`: what one turn's tools share. Built once per turn (agent/harness/build.py)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agent.ingest.store import IngestStore
from agent.model.call import ModelCall
from agent.safety.scope import Scope
from agent.tools.result import error

#: A read's budget at least: about 1,500 tokens, the same as the skill readers (skills/_shared.py).
MAX_CHARS = 6000
#: A read shows up to this share of the context: a fixed ~1,500 tokens made a 16-page summary
#: 8+ reads on any model (decisions.md, 2026-12-17). 32k: ~11k characters; 16k: the floor.
READ_SHARE = 0.10


def read_budget(window_tokens: int) -> int:
    """Characters one read may show, for a context window of this many tokens."""
    return max(MAX_CHARS, int(window_tokens * READ_SHARE * 3.5))


@dataclass
class ToolContext:
    """The chat, where its paths land (the scope: the same rule the policy checks), and how much one
    result may show."""

    scope: Scope
    store: IngestStore
    chat: str
    #: A path as the model is shown it (agent/windows/paths.py).
    shown: Callable[[Path], str]
    vision: bool = True
    budget: int = MAX_CHARS
    #: Called when a tool brings outside content in (a PDF downloaded from a link).
    taint: Callable[[], None] | None = None
    #: The model, for tools that ask it one checked question at a time (read_file's fields).
    ask: ModelCall | None = None
    #: The files this turn made (writing/create_file.Drafts): the turn may make them again.
    drafts: set[Path] | None = None
    #: Whether the user pressed Stop, for tools that loop or wait.
    cancelled: Callable[[], bool] = lambda: False

    @property
    def workspace(self) -> Path:
        return self.scope.workspace

    def fit(self, parts: list[str]) -> tuple[list[str], bool]:
        """As many parts as fit in the budget; a first part longer than it is cut."""
        out, size = [], 0
        for part in parts:
            if out and size + len(part) > self.budget:
                return out, True
            if not out and len(part) > self.budget:
                return [part[:self.budget] + " [... cut]"], True
            out.append(part)
            size += len(part) + 2
        return out, False

    def missing(self, target: Path) -> dict[str, Any]:
        return error(f"no file {target.name} at {self.shown(target)}. Name a file in your workspace, "
                     "or give its full path.")


__all__ = ["MAX_CHARS", "ToolContext", "read_budget"]
