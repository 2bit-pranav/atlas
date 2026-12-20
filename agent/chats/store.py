"""The chat tree: its shape, and a display transcript per turn.

Two tables:

    chats(id, title, selected_root, created_at, updated_at)
    turns(id, chat_id, parent_turn_id, user_text, files_json,
          before_snap, after_snap, status, selected_child,
          render_json, stats_json, refs_json, error, created_at)

`before_snap` and `after_snap` are Strands snapshot ids, which are
the model's history owned by Strands itself. `render_json` is what
the *UI* showed for the turn: answer text, reasoning, tool cards with their
results. It is written once when a run ends and never fed back to the model.
It exists so opening a chat is one query.

**The two operations that change the past, and why they differ:**

*Retry* is non-destructive and only allowed on the last turn of the visible
path. It adds a sibling version with the same parent and the same restore
point. Versions are independent branches: every version keeps its own
follow-ups, and `<` / `>` stays usable on any turn that has more than one.

*Edit* is destructive and allowed on any turn. The edited turn, every sibling
version of it, and everything below all of them are deleted -- rows here and
snapshots in Strands' storage -- and the new turn takes their place under the
same parent. An edit rewrites history from that point; keeping the old future
around would mean keeping answers to a question that was never asked.

**Other rules:**

*Only a completed turn can be a parent.* A half-finished tool call must never
be baked into the history a follow-up builds on.

*Sends branch from the selected leaf*, not from whatever turn was on screen
when typing started. Otherwise a send after switching versions silently forks.

*Roots are siblings of each other.* A root has no parent row to hold
`selected_child`, so the chat holds `selected_root`.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

RUNNING = "running"
COMPLETED = "completed"
FAILED = "failed"
CANCELLED = "cancelled"
INTERRUPTED = "interrupted"
TERMINAL = frozenset({COMPLETED, FAILED, CANCELLED, INTERRUPTED})

SCHEMA = """
CREATE TABLE IF NOT EXISTS chats (
    id            TEXT PRIMARY KEY,
    title         TEXT NOT NULL DEFAULT '',
    source        TEXT NOT NULL DEFAULT 'web',
    page_url      TEXT NOT NULL DEFAULT '',
    page_title    TEXT NOT NULL DEFAULT '',
    selected_root TEXT,
    created_at    INTEGER NOT NULL,
    updated_at    INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS turns (
    id             TEXT PRIMARY KEY,
    chat_id        TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    parent_turn_id TEXT REFERENCES turns(id) ON DELETE CASCADE,
    user_text      TEXT NOT NULL,
    files_json     TEXT NOT NULL DEFAULT '[]',
    before_snap    TEXT,
    after_snap     TEXT,
    status         TEXT NOT NULL DEFAULT 'running',
    selected_child TEXT,
    render_json    TEXT,
    stats_json     TEXT,
    refs_json      TEXT NOT NULL DEFAULT '[]',
    error          TEXT,
    created_at     INTEGER NOT NULL
);

-- What the user asked to be remembered, tied to the turn that saved it: it goes
-- when that turn is deleted, and agent/chats/memory.py decides where it is seen.
CREATE TABLE IF NOT EXISTS memories (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id    TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    turn_id    TEXT NOT NULL REFERENCES turns(id) ON DELETE CASCADE,
    text       TEXT NOT NULL,
    replaces   INTEGER,
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_turns_chat ON turns(chat_id, created_at);
CREATE INDEX IF NOT EXISTS idx_turns_parent ON turns(parent_turn_id);
"""


def new_id() -> str:
    return uuid.uuid4().hex


def _now() -> int:
    """Epoch milliseconds, which is what every `created_at` is."""
    return int(time.time() * 1000)


class TreeError(Exception):
    """An operation the tree rules forbid. The API turns it into a 409."""


#: Tools that only read their path: a file they brought into the workspace (a PDF
#: read_file downloaded) is an input of the run, not something it made. The old readers'
#: names stay for chats made before read_file.
_READ_TOOLS = {"read_file", "read_text", "read_image", "read_pdf", "read_docx", "read_xlsx"}


#: A turn's JSON columns, decoded on read into the name without `_json`, with this default when empty.
_JSON = {"files_json": list, "refs_json": list, "render_json": list, "stats_json": lambda: None}


def _decoded(row: dict[str, Any]) -> dict[str, Any]:
    for column, empty in _JSON.items():
        if column in row:
            raw = row.pop(column)
            row[column.removesuffix("_json")] = json.loads(raw) if raw else empty()
    return row


def _downloaded_names(render: list[Any]) -> set[str]:
    """The file names a turn's read tools downloaded from a link (read_file on an https URL).
    Only those are inputs; a file read and then edited is something the run made."""
    names: set[str] = set()
    for part in render:
        if isinstance(part, dict) and part.get("kind") == "tool" and part.get("name") in _READ_TOOLS:
            args = part.get("args")
            path = str(args.get("path") or "").rstrip("/") if isinstance(args, dict) else ""
            if path.lower().startswith(("http://", "https://")):
                names.add(path.split("?")[0].split("/")[-1])
    return names


class ChatStore:
    """SQLite-backed tree. One connection, a lock, short queries.

    WAL mode so a reader never blocks on the writer, and `close()` is called on
    shutdown: a connection held open by a process that outlived its terminal
    was what kept `atlas.db` locked (EBUSY) after a stop.
    """

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode = WAL")
            self._conn.execute("PRAGMA foreign_keys = ON")
            self._conn.executescript(SCHEMA)
            # CREATE TABLE IF NOT EXISTS does not add columns to an existing
            # table, so a database from before `refs_json` gets it here.
            have = {r["name"] for r in self._conn.execute("PRAGMA table_info(turns)")}
            if "refs_json" not in have:
                self._conn.execute("ALTER TABLE turns ADD COLUMN refs_json TEXT NOT NULL DEFAULT '[]'")
            # Where a chat started (`web` or `extension`) and, from the
            # extension, the page it was about.
            have = {r["name"] for r in self._conn.execute("PRAGMA table_info(chats)")}
            # `tainted`: outside content (a web page, a fetch) has entered the
            # chat, so risky tools ask for the rest of it (policy.py, taint).
            for column in ("source TEXT NOT NULL DEFAULT 'web'", "page_url TEXT NOT NULL DEFAULT ''",
                           "page_title TEXT NOT NULL DEFAULT ''", "tainted INTEGER NOT NULL DEFAULT 0"):
                if column.split()[0] not in have:
                    self._conn.execute(f"ALTER TABLE chats ADD COLUMN {column}")
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _rows(self, sql: str, args: tuple = (), *, raw: bool = False) -> list[dict[str, Any]]:
        """Rows as dicts, JSON columns decoded (`raw` keeps them as stored, for export)."""
        with self._lock:
            rows = [dict(r) for r in self._conn.execute(sql, args).fetchall()]
        return rows if raw else [_decoded(r) for r in rows]

    def _row(self, sql: str, args: tuple = ()) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(sql, args).fetchone()
        return _decoded(dict(row)) if row else None

    def _write(self, *statements: tuple[str, tuple]) -> None:
        with self._lock:
            for sql, args in statements:
                self._conn.execute(sql, args)
            self._conn.commit()

    # ------------------------------------------------------------- chats --

    def create_chat(self, title: str = "", *, source: str = "web", page_url: str = "",
                    page_title: str = "") -> dict[str, Any]:
        cid, now = new_id(), _now()
        self._write(("INSERT INTO chats(id, title, source, page_url, page_title, created_at, updated_at) "
                     "VALUES(?,?,?,?,?,?,?)", (cid, title, source, page_url, page_title, now, now)))
        return self.get_chat(cid)  # type: ignore[return-value]

    def list_chats(self) -> list[dict[str, Any]]:
        """Every chat, newest first, with its newest turn's status (the chat list's dot)."""
        return self._rows("SELECT c.*, (SELECT t.status FROM turns t WHERE t.chat_id=c.id "
                          "ORDER BY t.created_at DESC, t.rowid DESC LIMIT 1) AS last_status FROM chats c ORDER BY updated_at DESC")

    def recent_files(self, limit: int = 6) -> list[dict[str, Any]]:
        """Files runs made, newest first, once each: {chat_id, chat_title, name, size, change, created_at}."""
        rows = self._rows("SELECT t.chat_id, c.title, t.stats_json, t.render_json, t.created_at FROM turns t JOIN chats c "
                          "ON c.id=t.chat_id WHERE t.stats_json LIKE '%\"files\"%' ORDER BY t.created_at DESC, t.rowid DESC LIMIT 100")
        out: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        for r in rows:
            downloaded = _downloaded_names(r["render"])
            for f in ((r["stats"] or {}).get("files") or []):
                key = (r["chat_id"], str(f.get("name")))
                if key in seen or not f.get("name") or f["name"] in downloaded:   # an input, not something made
                    continue
                seen.add(key)
                out.append({"chat_id": r["chat_id"], "chat_title": r["title"], "name": f["name"],
                            "size": f.get("size", 0), "change": f.get("change", "created"),
                            "created_at": r["created_at"]})
                if len(out) == limit:
                    return out
        return out

    def get_chat(self, chat_id: str) -> dict[str, Any] | None:
        return self._row("SELECT * FROM chats WHERE id=?", (chat_id,))

    def set_title(self, chat_id: str, title: str, *, only_if_empty: bool = False) -> None:
        sql = "UPDATE chats SET title=? WHERE id=?" + (" AND title=''" if only_if_empty else "")
        self._write((sql, (title, chat_id)))

    def mark_tainted(self, chat_id: str) -> None:
        """Outside content entered this chat; it stays in the history, so the mark stays."""
        self._write(("UPDATE chats SET tainted=1 WHERE id=?", (chat_id,)))

    def is_tainted(self, chat_id: str) -> bool:
        row = self._row("SELECT tainted FROM chats WHERE id=?", (chat_id,))
        return bool(row and row["tainted"])

    def touch(self, chat_id: str) -> None:
        self._write(("UPDATE chats SET updated_at=? WHERE id=?", (_now(), chat_id)))

    def delete_chat(self, chat_id: str) -> list[str]:
        """Delete the chat's rows. Returns its snapshot ids for the caller to remove."""
        snaps = self._snapshots_of([t["id"] for t in self._rows(
            "SELECT id FROM turns WHERE chat_id=?", (chat_id,))])
        self._write(("DELETE FROM turns WHERE chat_id=?", (chat_id,)),
                    ("DELETE FROM chats WHERE id=?", (chat_id,)))
        return snaps

    # ------------------------------------------------------------- turns --

    def get_turn(self, turn_id: str) -> dict[str, Any] | None:
        return self._row("SELECT * FROM turns WHERE id=?", (turn_id,))

    def insert_turn(
        self,
        chat_id: str,
        user_text: str,
        *,
        parent_turn_id: str | None,
        before_snap: str | None,
        files: list[dict[str, Any]] | None = None,
        refs: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Insert a turn and make it the selected version at its position.

        `refs` are passages the user selected in the former preview panel and attached
        to this question: `{"file", "path", "quote"}`.
        """
        tid, now = new_id(), _now()
        select = (("UPDATE turns SET selected_child=? WHERE id=?", (tid, parent_turn_id))
                  if parent_turn_id else
                  ("UPDATE chats SET selected_root=? WHERE id=?", (tid, chat_id)))
        self._write(
            ("""INSERT INTO turns(id, chat_id, parent_turn_id, user_text, files_json,
                                  refs_json, before_snap, status, created_at)
                VALUES(?,?,?,?,?,?,?,?,?)""",
             (tid, chat_id, parent_turn_id, user_text, json.dumps(files or []),
              json.dumps(refs or []), before_snap, RUNNING, now)),
            select,
            ("UPDATE chats SET updated_at=? WHERE id=?", (now, chat_id)),
        )
        return self.get_turn(tid)  # type: ignore[return-value]

    def finish_turn(
        self,
        turn_id: str,
        status: str,
        *,
        after_snap: str | None = None,
        render: list[dict[str, Any]] | None = None,
        stats: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> None:
        if status not in TERMINAL:
            raise ValueError(f"unknown terminal status {status!r}")
        self._write(("""UPDATE turns SET status=?, after_snap=?, render_json=?,
                                         stats_json=?, error=? WHERE id=?""",
                     (status, after_snap,
                      None if render is None else json.dumps(render),
                      None if stats is None else json.dumps(stats),
                      error, turn_id)))

    def mark_interrupted(self) -> list[dict[str, Any]]:
        """Turns left `running` by a crash become `interrupted`; retry recovers them.
        Returns them, so what their trace recorded can be shown."""
        with self._lock:
            rows = [dict(r) for r in self._conn.execute("SELECT id, chat_id FROM turns WHERE status=?", (RUNNING,))]
            self._conn.execute("UPDATE turns SET status=? WHERE status=?", (INTERRUPTED, RUNNING))
            self._conn.commit()
        return rows

    # ------------------------------------------------------------ siblings --

    def versions_of(self, turn_id: str) -> list[dict[str, Any]]:
        """Every version at this turn's position, oldest first."""
        turn = self.get_turn(turn_id)
        if turn is None:
            return []
        if turn["parent_turn_id"] is not None:
            return self._rows("SELECT * FROM turns WHERE parent_turn_id=? ORDER BY created_at",
                              (turn["parent_turn_id"],))
        return self._rows("""SELECT * FROM turns WHERE chat_id=? AND parent_turn_id IS NULL
                             ORDER BY created_at""", (turn["chat_id"],))

    def select(self, turn_id: str) -> None:
        """Make this version the selected one at its position."""
        turn = self.get_turn(turn_id)
        if turn is None:
            raise TreeError(f"no turn {turn_id}")
        if turn["parent_turn_id"]:
            self._write(("UPDATE turns SET selected_child=? WHERE id=?",
                         (turn_id, turn["parent_turn_id"])))
        else:
            self._write(("UPDATE chats SET selected_root=? WHERE id=?",
                         (turn_id, turn["chat_id"])))

    # --------------------------------------------------------------- walk --

    def path(self, chat_id: str) -> list[dict[str, Any]]:
        """Root to leaf, following each selected version. The visible chat."""
        chat = self.get_chat(chat_id)
        if chat is None:
            return []
        row = self.get_turn(chat["selected_root"]) if chat["selected_root"] else None
        out: list[dict[str, Any]] = []
        while row is not None and row["chat_id"] == chat_id:
            out.append(row)
            row = self.get_turn(row["selected_child"]) if row["selected_child"] else None
        return out

    def leaf(self, chat_id: str) -> dict[str, Any] | None:
        path = self.path(chat_id)
        return path[-1] if path else None

    def is_leaf(self, turn_id: str) -> bool:
        turn = self.get_turn(turn_id)
        leaf = self.leaf(turn["chat_id"]) if turn else None
        return bool(leaf and leaf["id"] == turn_id)

    def subtree(self, turn_id: str) -> list[str]:
        """Every turn id under `turn_id`, including itself."""
        out, stack = [], [turn_id]
        while stack:
            current = stack.pop()
            out.append(current)
            stack.extend(r["id"] for r in self._rows(
                "SELECT id FROM turns WHERE parent_turn_id=?", (current,)))
        return out

    # ------------------------------------------------------------ edit/cut --

    def cut_from(self, turn_id: str) -> tuple[dict[str, Any], list[str]]:
        """Delete a turn, all its versions, and everything below them.

        Returns the deleted turn (whose parent and `before_snap` the edit
        reuses) and every snapshot id that belonged to the deleted turns. The
        `before_snap` itself is the parent's `after_snap` and is never in that
        list -- it still belongs to the parent.
        """
        turn = self.get_turn(turn_id)
        if turn is None:
            raise TreeError(f"no turn {turn_id}")
        doomed: list[str] = []
        for version in self.versions_of(turn_id):
            doomed.extend(self.subtree(version["id"]))
        snaps = self._snapshots_of(doomed)
        marks = ",".join("?" * len(doomed))
        clear_pointer = (("UPDATE turns SET selected_child=NULL WHERE id=?", (turn["parent_turn_id"],))
                         if turn["parent_turn_id"] else
                         ("UPDATE chats SET selected_root=NULL WHERE id=?", (turn["chat_id"],)))
        # Children before parents is not needed: ON DELETE CASCADE and one
        # statement over the whole set.
        self._write(clear_pointer, (f"DELETE FROM turns WHERE id IN ({marks})", tuple(doomed)))
        return turn, snaps

    # ------------------------------------------------------ export/import --

    # ---------------------------------------------------------- memories --

    def add_memory(self, chat_id: str, turn_id: str, text: str, replaces: int | None = None) -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO memories(chat_id, turn_id, text, replaces, created_at) VALUES(?,?,?,?,?)",
                (chat_id, turn_id, text, replaces, _now()))
            self._conn.commit()
            return int(cur.lastrowid or 0)

    def memories(self) -> list[dict[str, Any]]:
        """Every memory with its turn's status, newest first."""
        return self._rows("SELECT m.*, t.status FROM memories m JOIN turns t ON t.id=m.turn_id "
                          "ORDER BY m.created_at DESC, m.id DESC")

    def delete_memory(self, memory_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM memories WHERE id=?", (memory_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def export_rows(self, chat_id: str) -> dict[str, Any]:
        chat = self.get_chat(chat_id)
        turns = self._rows("SELECT * FROM turns WHERE chat_id=? ORDER BY created_at", (chat_id,), raw=True)
        return {"chat": chat, "turns": turns}

    def import_rows(self, chat: dict[str, Any], turns: list[dict[str, Any]]) -> str:
        """Insert an exported chat under fresh ids. Returns the new chat id.

        Ids are remapped so importing the same file twice gives two chats
        rather than a primary-key collision. Snapshot ids are kept: they are
        stored under the new chat's session, so they cannot clash either.
        """
        new_chat = new_id()
        ids = {t["id"]: new_id() for t in turns}
        now = _now()
        statements: list[tuple[str, tuple]] = [(
            """INSERT INTO chats(id, title, selected_root, source, page_url, page_title, tainted,
                                 created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?)""",
            (new_chat, chat.get("title") or "Imported chat", ids.get(chat.get("selected_root")),
             chat.get("source") or "web", chat.get("page_url") or "", chat.get("page_title") or "",
             int(bool(chat.get("tainted"))), chat.get("created_at") or now, now))]
        for t in turns:  # created_at order, so a parent is always inserted first
            statements.append((
                """INSERT INTO turns(id, chat_id, parent_turn_id, user_text, files_json,
                                     refs_json, before_snap, after_snap, status, selected_child,
                                     render_json, stats_json, error, created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (ids[t["id"]], new_chat, ids.get(t.get("parent_turn_id")), t.get("user_text", ""),
                 t.get("files_json") or "[]", t.get("refs_json") or "[]",
                 t.get("before_snap"), t.get("after_snap"),
                 t["status"] if t.get("status") in TERMINAL else INTERRUPTED,
                 ids.get(t.get("selected_child")), t.get("render_json"), t.get("stats_json"),
                 t.get("error"), t.get("created_at") or now)))
        self._write(*statements)
        return new_chat

    def _snapshots_of(self, turn_ids: list[str]) -> list[str]:
        if not turn_ids:
            return []
        marks = ",".join("?" * len(turn_ids))
        rows = self._rows(f"SELECT after_snap FROM turns WHERE id IN ({marks})", tuple(turn_ids))
        return [r["after_snap"] for r in rows if r["after_snap"]]


__all__ = ["CANCELLED", "COMPLETED", "ChatStore", "FAILED", "INTERRUPTED", "RUNNING", "SCHEMA", "TERMINAL", "TreeError", "new_id"]
