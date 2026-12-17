"""The version of a file before an edit changed it, so every edit can be undone.

`edit_file` changes a file in place, the way an editor does: a changed copy beside
the original was a second file the model then tried to move back over the original
(64 refused moves in one run, 2026-12-17). Before each change, the file as it was is
kept here; the user's Undo (server/routes/files.py) puts one back, one edit further each time. What an undo
replaces is kept too (marked, never itself the next undo), so nothing is ever lost.

Kept in the chat's workspace under `.versions/` (a dot folder: Atlas's own, left out
of listings and of the files a run changed), so deleting the chat deletes them.
"""

from __future__ import annotations

import json
import os
import shutil
import threading
import time
from pathlib import Path
from typing import Any

from agent.common.ids import new_ulid

FOLDER = ".versions"
#: The index is read, changed and written whole: six edits a model sent at once ran in parallel
#: threads, and one failed on the index's temp file (2026-12-17). One process writes it (the server).
_LOCK = threading.RLock()


class Versions:
    """The saved versions of the files one chat edited, newest last."""

    def __init__(self, workspace: Path, turn: str = "") -> None:
        self.root = workspace / FOLDER
        #: The turn saving versions: the UI undoes one turn's edits of a file.
        self.turn = turn

    @property
    def _index(self) -> Path:
        return self.root / "index.jsonl"

    def records(self) -> list[dict[str, Any]]:
        if not self._index.is_file():
            return []
        out = []
        for line in self._index.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
        return [r for r in out if (self.root / r.get("id", "-")).is_file()]

    def _write(self, records: list[dict[str, Any]]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self._index.with_suffix(".tmp")
        tmp.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
        os.replace(tmp, self._index)

    def save(self, path: Path, undone: bool = False) -> None:
        """Keep `path` as it is now, before it changes. `undone`: what an undo replaced, kept but
        never the next undo."""
        self.root.mkdir(parents=True, exist_ok=True)
        vid = new_ulid()
        shutil.copy2(path, self.root / vid)
        record = {"id": vid, "path": str(path.resolve()), "turn": self.turn, "at": int(time.time() * 1000)}
        with _LOCK:
            self._write([*self.records(), {**record, "undone": True} if undone else record])

    def of(self, path: Path) -> list[dict[str, Any]]:
        """The versions of `path` an undo can put back, oldest first."""
        key = str(path.resolve())
        return [r for r in self.records() if r["path"] == key and not r.get("undone")]

    def restore(self, path: Path, record: dict[str, Any] | None = None) -> dict[str, Any] | None:
        """Put back `record` (default: the newest version of `path`), keeping the file as it is now
        first. The restored version and every later one leave the undo list. None: nothing to undo."""
        with _LOCK:
            return self._restore(path, record)

    def _restore(self, path: Path, record: dict[str, Any] | None) -> dict[str, Any] | None:
        mine = self.of(path)
        if record is None:
            record = mine[-1] if mine else None
        if record is None or record not in mine:
            return None
        later = {r["id"] for r in mine[mine.index(record):]}
        src = self.root / record["id"]
        if path.exists():
            self.save(path, undone=True)     # what the undo replaces is kept, never lost
        tmp = path.with_name(f".atlas-undo-{record['id']}{path.suffix}")
        shutil.copy2(src, tmp)
        os.replace(tmp, path)
        for vid in later:
            (self.root / vid).unlink(missing_ok=True)
        self._write([r for r in self.records() if r["id"] not in later])
        return record

    def first_of_turn(self, path: Path, turn: str) -> dict[str, Any] | None:
        """The version `turn` saved before its first change to `path`: undoing the turn puts it back."""
        return next((r for r in self.of(path) if r.get("turn") == turn), None)


__all__ = ["FOLDER", "Versions"]
