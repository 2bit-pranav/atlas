"""Search by meaning, beside search by words: "refund" finds "the deposit is returned", and
"my dog" finds IMG_2034.jpg.

Every block of a parsed document gets a vector (embed.py), and so do the pictures and text
files in the allowed folders, which are not parsed. One background thread makes them, a
chat's own files first; what has none yet is still found by its words. A search compares the
question with every vector: at this size plain arithmetic needs no vector database.

Words and meaning are added up (`fuse`). Ranks alone (reciprocal rank fusion) let a poor word
match outrank a good match by meaning (docs/decisions.md).
"""

from __future__ import annotations

import logging
import sqlite3
import sys
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

import numpy as np

from agent.ingest.embed import Embedder, installed

logger = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS vectors (sha TEXT, seq INTEGER, v BLOB, PRIMARY KEY (sha, seq));
CREATE TABLE IF NOT EXISTS loose (path TEXT, part INTEGER, size INTEGER, mtime REAL, v BLOB, PRIMARY KEY (path, part));
CREATE TRIGGER IF NOT EXISTS block_gone AFTER DELETE ON blocks
    BEGIN DELETE FROM vectors WHERE sha=OLD.sha AND seq=OLD.seq; END;
"""
PICTURES = {".png", ".jpg", ".jpeg", ".gif", ".webp"}
NOTES = {".txt", ".md"}
#: Below this nothing is close. Of 150 questions 99% had their answer above 0.65; a passage picked
#: at random is near 0.58. An unrelated best passage can reach 0.74, so a result says how it was found.
CLOSE = 0.62
#: Passages or files added by meaning alone, per search.
MOST = 5
NOTE_CHARS, NOTE_PARTS = 1200, 20
BATCH = 8

# A sheet is described by its first rows; the others are data, which words and SQL find.
TODO = """
SELECT b.sha, b.seq, b.text, b.section, EXISTS (SELECT 1 FROM owners o WHERE o.sha=b.sha AND o.chat != '_folders') AS chat
FROM blocks b LEFT JOIN vectors v ON v.sha=b.sha AND v.seq=b.seq
WHERE v.sha IS NULL AND b.kind != 'image' AND b.text != '' AND (b.kind != 'rows' OR b.id LIKE '%!A1:%' OR b.id LIKE '%!A2:%')
ORDER BY chat DESC, b.sha, b.seq LIMIT ?"""


def fuse(near: dict[Any, float], words: dict[Any, float]) -> list[Any]:
    """The keys of both, best first: how far a closeness stands out from the others, plus the
    word score as a share of the best one."""
    values = np.array(list(near.values()) or [0.0])
    mean, spread = float(values.mean()), float(values.std()) or 1.0
    most = max(words.values(), default=0.0) or 1.0

    def score(k: Any) -> float:
        return ((near[k] - mean) / spread if k in near else 0.0) + words.get(k, 0.0) / most

    closest = sorted((k for k in near if near[k] >= CLOSE), key=lambda k: -near[k])[:MOST]
    return sorted(dict.fromkeys([*words, *closest]), key=lambda k: -score(k))


def _pack(v: np.ndarray | None) -> bytes | None:
    return None if v is None else v.astype(np.float16).tobytes()


def _closeness(question: np.ndarray, blobs: list[bytes]) -> list[float]:
    return (np.frombuffer(b"".join(blobs), np.float16).reshape(len(blobs), -1).astype(np.float32) @ question).tolist()


class Meaning:
    def __init__(self, db: sqlite3.Connection, changed: threading.Condition) -> None:
        self.db, self.changed = db, changed   # the store's, lock included
        db.executescript(SCHEMA)
        self.embedder: Any = None
        self.loose: deque[Path] = deque()
        self._loading = threading.Lock()
        self._turn = False
        self._folder: Path | None = None   # the model's, when it is there
        self._worker: threading.Thread | None = None

    def use(self, models: Path) -> None:
        """Search by meaning from now on, if the model is in this folder."""
        self._folder = installed(models)
        self.start()

    def _model(self) -> Any:
        with self._loading:
            if self.embedder is None and self._folder is not None:
                try:
                    self.embedder = Embedder(self._folder)
                except Exception:  # noqa: BLE001 - a broken download must not take search by words with it
                    logger.exception("search by meaning is off: its model could not be loaded")
                    self._folder = None
        return self.embedder

    # ------------------------------------------------------------- searching --

    def _question(self, query: str) -> np.ndarray | None:
        try:
            return model.question(query) if (model := self._model()) is not None else None
        except Exception:  # noqa: BLE001 - as above
            logger.exception("search by meaning failed; words only")
            return None

    def blocks(self, sha: str, query: str) -> dict[int, float]:
        """How close each block of a file is to the question."""
        with self.changed:
            rows = self.db.execute("SELECT seq, v FROM vectors WHERE sha=? AND v IS NOT NULL", (sha,)).fetchall()
        if not rows or (question := self._question(query)) is None:
            return {}
        return dict(zip((r["seq"] for r in rows), _closeness(question, [r["v"] for r in rows]), strict=True))

    def files(self, query: str) -> dict[str, float]:
        """How close the closest part of each file is. The caller keeps only paths it may search.
        shortcut: reads every vector per search, 1.5 KB a block; keep them in memory past about 100,000 blocks."""
        with self.changed:
            rows = self.db.execute("SELECT p.path, v.v FROM vectors v JOIN paths p ON p.sha=v.sha WHERE v.v IS NOT NULL "
                                   "UNION ALL SELECT path, v FROM loose WHERE v IS NOT NULL").fetchall()
        if not rows or (question := self._question(query)) is None:
            return {}
        out: dict[str, float] = {}
        for r, c in zip(rows, _closeness(question, [r["v"] for r in rows]), strict=True):
            out[r["path"]] = max(c, out.get(r["path"], -1.0))
        return out

    # ---------------------------------------------------------------- making --

    def offer(self, paths: list[Path]) -> None:
        """The pictures and text files a folder scan saw."""
        with self.changed:
            self.loose = deque(paths)
            self.changed.notify_all()

    def start(self) -> None:
        if (self._folder or self.embedder) and (self._worker is None or not self._worker.is_alive()):
            self._worker = threading.Thread(target=self._run, name="atlas-meaning", daemon=True)
            self._worker.start()

    def _run(self) -> None:
        if sys.platform == "win32":
            import ctypes

            k = ctypes.windll.kernel32
            k.GetCurrentThread.restype = ctypes.c_void_p
            k.SetThreadPriority(ctypes.c_void_p(k.GetCurrentThread()), -2)   # lowest: the user's work first
        while True:
            began = time.monotonic()
            try:
                did = self.step()
            except Exception:  # noqa: BLE001 - one bad file must not end the thread
                logger.exception("making vectors failed")
                did = ""
            if not did:
                with self.changed:
                    self.changed.wait(60)
            elif did == "folder":   # nobody waits for these: half the time off keeps a laptop cool
                time.sleep(min(time.monotonic() - began, 10))

    def step(self) -> str:
        """The next few vectors; whose they were: "chat", "folder", or "" when there is nothing to do."""
        with self.changed:
            rows = self.db.execute(TODO, (BATCH,)).fetchall()
            # Pictures take turns with the folders' documents, which can need an hour the first time.
            self._turn = not self._turn
            path = self.loose.popleft() if self.loose and not (rows and (rows[0]["chat"] or self._turn)) else None
        if not rows and path is None:
            if self.embedder is not None:
                self.embedder.rest()
            return ""
        if (model := self._model()) is None:
            return ""
        if path is not None:
            self._file(model, path)
            return "folder"
        for r in rows:
            v = self._try(model.passage, r["text"], r["section"] or "")
            with self.changed:   # the block may have been read again (OCR) or dropped meanwhile
                self.db.execute("INSERT OR REPLACE INTO vectors SELECT sha, seq, ? FROM blocks WHERE sha=? AND seq=? AND text=?",
                                (_pack(v), r["sha"], r["seq"], r["text"]))
        return "chat" if rows[0]["chat"] else "folder"

    def _file(self, model: Any, path: Path) -> None:
        try:
            st = path.stat()
        except OSError:
            return
        with self.changed:
            row = self.db.execute("SELECT size, mtime FROM loose WHERE path=?", (str(path),)).fetchone()
        if row and (row["size"], row["mtime"]) == (st.st_size, st.st_mtime):
            return
        if path.suffix.lower() in PICTURES:
            made = [self._try(model.picture, path)]
        else:
            text = path.read_text(encoding="utf-8", errors="replace")
            made = [self._try(model.passage, text[i:i + NOTE_CHARS], path.stem)
                    for i in range(0, min(len(text), NOTE_CHARS * NOTE_PARTS), NOTE_CHARS) if text[i:i + NOTE_CHARS].strip()]
        with self.changed:   # one without a vector is kept too, so that it is not tried on every scan
            self.db.execute("DELETE FROM loose WHERE path=?", (str(path),))
            self.db.executemany("INSERT INTO loose VALUES (?,?,?,?,?)", [
                (str(path), i, st.st_size, st.st_mtime, _pack(v)) for i, v in enumerate(made or [None])])

    def _try(self, make: Any, *args: Any) -> np.ndarray | None:
        try:
            return make(*args)
        except Exception as exc:  # noqa: BLE001 - an unreadable picture or text has no vector
            logger.info("no vector: %s: %s", type(exc).__name__, exc)
            return None


__all__ = ["CLOSE", "NOTES", "PICTURES", "Meaning", "fuse"]
