"""What every reader shares: the chat it reads for, the read budget, and opening a parsed document."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agent.ingest.store import IngestStore, kind_of
from agent.model.call import ModelCall
from agent.tools.result import error

#: A read's budget at least: about 1,500 tokens, the same as the skill readers (skills/_shared.py).
MAX_CHARS = 6000
#: A read shows up to this share of the context: a fixed ~1,500 tokens made a 16-page summary
#: 8+ reads on any model (decisions.md, 2026-12-17). 32k: ~11k characters; 16k: the floor.
READ_SHARE = 0.10
#: Every map starts with this; the trimmer keeps a map when it stubs the result around it.
MAP_MARK = "Map of "
#: About 300 tokens: a contract with 200 headings must not fill the window on every read.
MAP_CHARS = 1200
#: How long a read waits for the text pass of a document.
WAIT_TEXT = 30.0


def read_budget(window_tokens: int) -> int:
    """Characters one read may show, for a context window of this many tokens."""
    return max(MAX_CHARS, int(window_tokens * READ_SHARE * 3.5))


@dataclass
class Reader:
    """One chat's reading: where paths land, how they are shown, and how much one read shows."""

    store: IngestStore
    chat: str
    resolve: Callable[[str], Path]
    shown: Callable[[Path], str]
    workspace: Path
    vision: bool = True
    budget: int = MAX_CHARS
    #: Called when a read brings outside content in (a PDF downloaded from a link).
    taint: Callable[[], None] | None = None
    #: For `fields`: the model, one checked question per file, and where its CSV is saved.
    ask: ModelCall | None = None
    place_new: Callable[[str], Path] | None = None
    #: The files this turn made (writing/create_file.Drafts): `fields` may write its CSV again.
    drafts: set[Path] | None = None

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

    def open_document(self, path: str, kind: str) -> tuple[Path, dict[str, Any]] | dict[str, Any]:
        """The document's parsed entry, waited for, or an error result. The file was parsed at upload
        (agent/ingest/); one not ingested yet (an allowed folder, a script's output) is submitted now."""
        if not path.strip():
            # The model searched without naming the file; with one such file there is no doubt.
            only = [p for p in self.workspace.glob("*") if p.is_file() and kind_of(p) == kind]
            if len(only) != 1:
                return error(f"say which file: path is empty and the workspace has {len(only)} .{kind} files.")
            path = only[0].name
        if kind == "pdf" and path.lower().startswith(("http://", "https://")):
            from skills._shared import LinkError, save_link

            try:
                target, _ = save_link(path, ".pdf", b"%PDF", "PDF", self.workspace)
            except LinkError as exc:
                return error(str(exc))
            if self.taint is not None:
                self.taint()  # a web document can carry instructions, like a web page
        elif "://" in path:
            # file:// would bypass the access check, which reads paths, not links.
            return error("give the file's path, not a link (only http(s) links are downloaded)")
        else:
            target = self.resolve(path)
        if kind_of(target) != kind:
            return error(f"{target.name} is not a .{kind} file.")
        if not target.is_file():
            names = sorted(p.name for p in self.workspace.glob("*") if p.is_file() and not p.name.startswith("."))
            return error(f"no file {target.name}. Files in your workspace: {', '.join(names) or 'none'}.")
        sha = self.store.submit(target, self.chat)
        e = self.store.wait(sha, lambda e: e["status"] != "queued", WAIT_TEXT) if sha else None
        if e is None:
            return error(f"{target.name} is still being read; try again in a moment.")
        if e["status"] == "failed":
            return error(f"{target.name} could not be read: {e['error']}")
        return target, e


def decode(data: bytes) -> str | None:
    """Text, or None for a binary file."""
    if b"\x00" in data[:8192]:
        return None
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def copy_hint(name: str, example: str) -> str:
    """Said with every table the readers show. Asked to put rows or a total in a document, the
    model retyped them: an order left out, totals made up (decisions.md, 2026-11-14)."""
    table = Path(name).stem
    return (f"To put these rows or a total in a document, never retype them: put a reference on its own line "
            f"in create_file, and the rows are copied in exactly: "
            f"{{{{{name} sql: {example.format(table=table)}}}}}. A total the same way, on its own line: "
            f"{{{{{name} sql: SELECT ROUND(SUM(<number column>), 2) AS total FROM {table if name.endswith('.csv') else '<sheet>'} ...}}}}.")


def size_text(n: int) -> str:
    return f"{n:,} bytes" if n < 1024 else f"{n / 1024:,.0f} KB" if n < 1024 * 1024 else f"{n / 1024 / 1024:,.1f} MB"


def listing(items: list[str], budget: int, sep: str = " · ") -> str:
    """As many items as fit in `budget` characters, then how many are left out."""
    out, used = [], 0
    for i, item in enumerate(items):
        if out and used + len(item) + len(sep) > budget:
            return sep.join(out) + f"{sep}... and {len(items) - i} more"
        out.append(item)
        used += len(item) + len(sep)
    return sep.join(out)


def first_line(text: str, width: int = 60) -> str:
    line = next((ln.strip() for ln in str(text).splitlines() if ln.strip()), "")
    return line if len(line) <= width else line[:width - 3].rstrip() + "..."


__all__ = ["MAP_CHARS", "MAP_MARK", "MAX_CHARS", "Reader", "copy_hint", "decode", "first_line", "listing",
           "read_budget", "size_text"]
