"""The backend (`Backend`): settings, the chat store, runs, MCP; and the run
body: building the agent, streaming it, recording the turn."""


from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from agent.chats import trace
from agent.chats.chats import Chats
from agent.chats.memory import Memory
from agent.chats.snapshots import Snapshots
from agent.chats.store import CANCELLED, COMPLETED, FAILED, INTERRUPTED, ChatStore
from agent.config import dirs
from agent.config.settings import (
    TIERS,
    Settings,
    SettingsError,
    load_settings,
    parse_settings,
    restart_tier_values,
    set_path,
    write_settings,
)
from agent.extension.basket import Basket
from agent.harness.build import build_agent
from agent.ingest.folders import FolderIndex
from agent.ingest.store import store_for
from agent.mcp.pool import McpPool
from agent.model import local as llama
from agent.model.build import RetryPlan
from agent.prompt.notes import clock_note, retry_hint
from agent.prompt.page import inline_limit, page_hash, page_note
from agent.safety.taint import Taint
from agent.tools.citations import source_list
from agent.tools.page import page_file_name, page_tools
from agent.windows.paths import model_path
from server.run.events import _aiter, from_strands
from server.run.prompt import (
    _agent_text,
    _link_guidance,
    _media_blocks,
    _media_kind,
    _mention_guidance,
    _strip_hint,
)
from server.run.run import Run, RunConflict, RunManager
from server.run.transcript import Transcript
from server.schemas import Page
from server.workspace import _changed, _scan

logger = logging.getLogger(__name__)


def turn_view(turn: dict[str, Any], versions: list[str]) -> dict[str, Any]:
    """What the API returns for a turn."""
    return {
        "id": turn["id"],
        "parent_id": turn["parent_turn_id"],
        "user_text": turn["user_text"],
        "files": turn["files"],
        "refs": turn["refs"],
        "status": turn["status"],
        "created_at": turn["created_at"],
        "render": turn["render"],
        "stats": turn["stats"],
        "error": turn["error"],
        "version": versions.index(turn["id"]) if turn["id"] in versions else 0,
        "versions": versions,
    }


def _live_settings(on_disk: dict[str, Any], boot: Settings) -> Settings:
    """The file's LIVE values, with RESTART values held at what the process started with."""
    merged = json.loads(json.dumps(on_disk))
    for key, value in restart_tier_values(boot.model_dump(mode="json")).items():
        set_path(merged, key, value)
    return parse_settings(merged)


class Backend:
    """The backend's state, held outside the app for testability."""

    def __init__(self, settings_path: Path) -> None:
        self.settings_path = Path(settings_path)
        # Restart tier keys keep their values for the life of the process even after settings.json changes
        self.boot = load_settings(self.settings_path)
        self.settings = self.boot
        self.store = ChatStore(dirs.database(self.settings))
        self.chats = Chats(self.settings, self.store)
        self.runs = RunManager()
        # Mcp connections are per-process, not per-turn
        self.mcp = McpPool(self.settings)
        self._props: dict[str, Any] | None = None
        # "Allow for this chat" answers, per chat. In memory: a restart asks again.
        self.chat_grants: dict[str, list] = {}
        #: Files Fill found for upload fields, as cards the extension drags onto a page (in memory).
        self.basket = Basket()
        #: The allowed folders' documents, kept in the ingest store in the background.
        self.index = FolderIndex(store_for(dirs.data_dir(self.settings)),
                                 folders=lambda: [Path(f).expanduser() for f in self.settings.access.folders if f.strip()],
                                 enabled=lambda: self.settings.access.index_folders)
        self.index.start()
        if left := self.store.mark_interrupted():
            logger.info("%d turn(s) left running by a previous process are now interrupted", len(left))
            for row in left:
                self.recover_interrupted(row["id"], row["chat_id"])
        logger.info("backend ready (root=%s, db=%s)", dirs.ROOT, self.store.db_path)

    def recover_interrupted(self, turn_id: str, chat_id: str) -> None:
        """What a crashed run had done, from its trace: the turn shows it instead of nothing."""
        path = trace.for_turn(dirs.data_dir(self.settings), chat_id, turn_id)
        if path is None:
            return
        try:
            records = trace.read(path)
            folded = Transcript(self.settings.model.context_size)
            for r in records:
                if r.get("type") == "event" and isinstance(r.get("event"), dict):
                    folded.fold(r["event"])
            run_id = path.stem.split("-", 1)[-1]
            self.store.finish_turn(turn_id, INTERRUPTED, render=folded.parts,
                                   stats={**folded.stats, "run_id": run_id},
                                   error="Atlas stopped while this answer was being written. What it had done "
                                         "is above; retry to run it again.")
        except Exception:  # noqa: BLE001 - a bad trace must not stop the backend starting
            logger.warning("could not show interrupted turn %s from its trace", turn_id, exc_info=True)

    def _served(self) -> dict[str, Any]:
        """llama-server's /props, asked once it answers and remembered: what it serves changes
        only with a restart, which starts a new backend. Empty while it is still loading."""
        if self._props is None:
            try:
                import httpx

                response = httpx.get(f"http://127.0.0.1:{self.boot.ports.llama}/props", timeout=2,
                                     headers=llama.auth_headers())
                props = response.json() if response.status_code == 200 else None
            except Exception:  # noqa: BLE001 - not up yet: ask again next time
                return {}
            # The backend starts beside the model: while it loads, /props answers
            # 503 with no modalities. Remembering that hid the mic for the whole run.
            if not isinstance(props, dict) or not isinstance(props.get("modalities"), dict):
                return {}
            self._props = props
        return self._props

    def modalities(self) -> dict[str, bool]:
        """What the loaded model can take in (vision, audio), from llama-server."""
        return {k: bool(v) for k, v in (self._served().get("modalities") or {}).items()}

    def served_settings(self) -> Settings:
        """The settings with the context llama-server actually gave. The launcher lets it fit
        `model.context_size` down to the GPU (`launcher/services.py`); a window larger than what
        it holds would send requests it refuses."""
        s = self.settings
        n_ctx = (self._served().get("default_generation_settings") or {}).get("n_ctx")
        if not isinstance(n_ctx, int) or not 0 < n_ctx < s.model.context_size:
            return s
        return s.model_copy(update={
            "model": s.model.model_copy(update={"context_size": n_ctx}),
            "context": s.context.model_copy(update={"window": min(s.context.window, n_ctx)}),
        })

    def close(self) -> None:
        self.index.stop()
        self.mcp.stop_all()
        self.store.close()

    def launched_restart_values(self) -> dict[str, Any]:
        """What the running servers were started with.

        launched.json when the CLI wrote one (its `restart_settings` block is flat,
        `{"model.path": ...}`), otherwise this process's own start-up values.
        """
        launched = Path(os.environ.get("ATLAS_LAUNCHED") or dirs.ROOT / "launched.json")
        if launched.is_file():
            try:
                flat = json.loads(launched.read_text(encoding="utf-8")).get("restart_settings")
                if isinstance(flat, dict) and flat:
                    return flat
            except (OSError, json.JSONDecodeError):
                pass
        return restart_tier_values(self.boot.model_dump(mode="json"))

    async def save_settings(self, patch: dict[str, Any]) -> None:
        """Write dotted keys to settings.json. LIVE keys apply on the next turn; RESTART keys
        at the next `atlas start`. Every settings change goes through here."""
        unknown = sorted(k for k in patch if k not in TIERS)
        if unknown:
            raise HTTPException(422, f"unknown setting(s): {unknown}")
        on_disk = json.loads(self.settings_path.read_text(encoding="utf-8"))
        for dotted, value in patch.items():
            set_path(on_disk, dotted, value)
        try:
            write_settings(self.settings_path, on_disk)
        except SettingsError as exc:
            raise HTTPException(422, str(exc)) from exc
        self.settings = _live_settings(on_disk, self.boot)
        # Servers whose arguments hold {atlas:folders} reconnect with the new list.
        await asyncio.to_thread(self.mcp.set_settings, self.settings)
        if any(k.startswith("access.") for k in patch):
            self.index.wake()   # new folders are indexed now, not in ten minutes

    def require_chat(self, chat_id: str) -> dict[str, Any]:
        chat = self.store.get_chat(chat_id)
        if chat is None:
            raise HTTPException(404, f"no chat {chat_id}")
        return chat

    def require_turn(self, turn_id: str) -> dict[str, Any]:
        turn = self.store.get_turn(turn_id)
        if turn is None:
            raise HTTPException(404, f"no turn {turn_id}")
        return turn

    def workspace(self, chat_id: str) -> Path:
        return self.chats.workspace(chat_id)

    def ensure_run_slot(self) -> None:
        try:
            self.runs.ensure_available()
        except RunConflict as exc:
            raise HTTPException(409, str(exc)) from exc

    def thinking(self, override: bool | None) -> bool:
        return self.settings.sampling.thinking if override is None else override

    def view(self, chat_id: str) -> dict[str, Any]:
        """The visible path with everything the UI needs to draw it. No snapshots read."""
        chat = self.require_chat(chat_id)
        run = self.runs.active_for_chat(chat_id)
        turns = []
        for turn in self.store.path(chat_id):
            versions = [v["id"] for v in self.store.versions_of(turn["id"])]
            turns.append(turn_view(turn, versions))
        return {**chat, "turns": turns, "active_run": run.view() if run else None}


    def launch(
        self, turn: dict[str, Any], *, thinking: bool, retry: RetryPlan | None = None,
        page: Page | None = None,
    ) -> Run:
        try:
            run = self.runs.start(turn["chat_id"], turn["id"],
                                  context_size=self.served_settings().model.context_size)
        except RunConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        run.page = page.model_dump() if page else None
        try:
            run.trace = trace.open_trace(dirs.data_dir(self.settings), turn["chat_id"], turn["id"], run.id)
            run.trace.write("run", chat=turn["chat_id"], turn=turn["id"], run=run.id, thinking=thinking,
                            model=self.settings.model.name, retry=bool(retry), mode=self.settings.access.mode,
                            page=(run.page or {}).get("url"))
        except OSError:
            logger.warning("could not open the trace for run %s", run.id, exc_info=True)
        run.taint = self.taint_for(run)
        run.task = asyncio.create_task(self.execute(run, turn, thinking=thinking, retry=retry))
        return run

    def _page_tools(self, run: Run) -> list[Any]:
        """The page tools, for a turn sent from the side panel with its tab attached."""
        if not run.page:
            return []

        workspace = self.workspace(run.chat_id)
        return page_tools(run.page_call, workspace, lambda p: model_path(str(p)),
                          on_read=lambda: self.taint(run))

    def _page_text(self, run: Run, turn: dict[str, Any], workspace: Path) -> str:
        """The page sent with the message, for the model: inline, or noted as already given."""
        page = run.page or {}
        content = str(page.get("content") or "")
        if not content.strip():
            return page_note(page)
        digest = page_hash(content)
        run.transcript.stats["page_hash"] = digest
        self.taint(run)   # page content is in the message: outside content from the start
        if digest in self._earlier_page_hashes(turn):
            return page_note(page, already_sent=True)
        saved = None
        if len(content) > inline_limit(str(page.get("kind") or "")):
            workspace.mkdir(parents=True, exist_ok=True)
            path = workspace / page_file_name(str(page.get("title") or ""))
            path.write_text(f"# {page.get('title') or ''}\n\nSource: {page.get('url') or ''}\n\n{content}", encoding="utf-8")
            saved = model_path(str(path))
        return page_note(page, saved_as=saved)

    def _earlier_page_hashes(self, turn: dict[str, Any]) -> set[str]:
        """Pages already in this turn's history: sent with a completed turn above it."""
        seen: set[str] = set()
        row = self.store.get_turn(turn["parent_turn_id"]) if turn.get("parent_turn_id") else None
        while row is not None:
            if row["status"] == "completed":
                seen.add(str((row["stats"] or {}).get("page_hash") or ""))
            row = self.store.get_turn(row["parent_turn_id"]) if row["parent_turn_id"] else None
        seen.discard("")
        return seen

    def taint_for(self, run: Run) -> Taint:
        """The run's taint: set already if an earlier turn read outside content (it is in the history)."""
        def on_set() -> None:
            run.emit({"type": "tainted"})   # the UI says so from now on
            self.store.mark_tainted(run.chat_id)

        return Taint(self.store.is_tainted(run.chat_id), on_set, self.mcp.is_untrusted)

    def taint(self, run: Run) -> None:
        run.taint.set()

    async def execute(
        self, run: Run, turn: dict[str, Any], *, thinking: bool, retry: RetryPlan | None,
    ) -> None:
        """The run body. One task per run; the frontend is not involved."""
        # Everything that can fail is inside the `try`, preparing the prompt
        # included: an exception before it once left the run holding the only
        # slot, and every later message got 409 until a restart.
        try:
            settings = self.served_settings()
            files = turn["files"]
            # A passage selected in the preview names its file relative to the
            # workspace; the model is given the full path, ready for edit_document.
            workspace = self.workspace(run.chat_id)
            refs = [{**r, "path": r.get("path") or str(workspace / str(r.get("file", "")))}
                    for r in turn["refs"] if isinstance(r, dict)]
            media = [f for f in files if _media_kind(f) and Path(str(f.get("path", ""))).is_file()]
            text = _agent_text(turn["user_text"], files, refs, workspace=workspace)
            if guidance := _mention_guidance(turn["user_text"], settings, self.mcp, workspace):
                text = f"{text}\n\n{guidance}".strip()
            if links := _link_guidance(turn["user_text"], settings):
                text = f"{text}\n\n{links}".strip()
            if run.page:
                text = f"{text}\n\n{self._page_text(run, turn, workspace)}".strip()
            # Only the model sees this; the chat shows the user's own text.
            text = f"{text}\n\n{clock_note()}".strip()
            hint = retry_hint(settings, retry) if retry else ""
            sm = Snapshots(settings, run.chat_id)
            # Recorded per turn, so each version shows the model that wrote it.
            run.transcript.stats["model"] = settings.model.name
            # What the workspace held before the run, so the files this turn
            # created or changed can be offered as downloads afterwards.
            run.workspace_before = _scan(self.workspace(run.chat_id))
            manager = sm.manager()
            # Building restores a snapshot from disk: blocking work that would
            # stall every open SSE stream if it ran on the event loop.
            agent = await asyncio.to_thread(
                build_agent, settings, chat_id=run.chat_id, thinking=thinking,
                restore_snapshot_id=turn["before_snap"], session_manager=manager,
                retry=retry, observer=run.observe, tools=self.mcp.agent_tools() + self._page_tools(run),
                approver=lambda kind, detail: run.request_approval(
                    kind, detail, settings.approvals.timeout),
                sensitive=lambda name: name in settings.tools.ask or self.mcp.is_sensitive(name),
                chat_grants=self.chat_grants.setdefault(run.chat_id, []),
                taint=run.taint,
                uploads=[f["path"] for row in self.store.path(run.chat_id)
                         for f in row["files"] if isinstance(f, dict) and f.get("path")],
                request=turn["user_text"],
                memory=Memory(self.store, run.chat_id, run.turn_id, run.taint),
            )
            run.agent = agent
            if run.cancel.is_set():
                raise asyncio.CancelledError
            run.emit({"type": "run_started", "chat_id": run.chat_id, "turn_id": run.turn_id})

            start = len(agent.messages)
            prompt_text = f"{text}\n\n{hint}" if hint else text
            # Images and recordings go to the model as content, after the text
            # and in separate blocks (a combined block silently drops the text).
            prompt: Any = prompt_text
            if media:
                blocks = await asyncio.to_thread(_media_blocks, media)
                prompt = ([{"text": prompt_text}] if prompt_text else []) + blocks
            async for out in from_strands(_aiter(agent.stream_async(prompt))):
                if run.cancel.is_set():
                    raise asyncio.CancelledError
                run.emit(out)
            # Strands ends its stream quietly on Stop: a stopped turn was saved as completed (2026-11-21).
            if run.cancel.is_set():
                raise asyncio.CancelledError

            said = "\n".join(p["text"] for p in run.transcript.parts if p["kind"] == "text")
            if links := source_list(said, store_for(dirs.data_dir(settings)).sources(run.chat_id)):
                run.emit({"type": "text_delta", "text": f"\n\n**Sources**\n\n{links}"})

            if hint:
                _strip_hint(agent.messages, start, hint)
            snap = await manager.save_snapshot(agent, is_latest=False)
            self._finish(run, COMPLETED, after_snap=snap)

        except (asyncio.CancelledError, KeyboardInterrupt):
            # No snapshot: a cancelled turn can be retried or edited, never
            # continued, so a half-finished tool call is never built upon.
            self._finish(run, CANCELLED)

        except Exception as exc:  # noqa: BLE001
            logger.exception("run %s failed", run.id)
            self._finish(run, FAILED, error=f"{type(exc).__name__}: {exc}")

        finally:
            run.agent = None
            self.runs.release(run)

    def _finish(self, run: Run, status: str, *, after_snap: str | None = None,
                error: str | None = None) -> None:
        stats = {**run.transcript.final_stats(), "run_id": run.id}
        try:
            stats["files"] = _changed(run.workspace_before,
                                      _scan(self.workspace(run.chat_id)), self.workspace(run.chat_id))
        except OSError:
            logger.warning("could not scan the workspace of chat %s", run.chat_id, exc_info=True)
        try:
            self.store.finish_turn(run.turn_id, status, after_snap=after_snap,
                                   render=run.transcript.parts, stats=stats, error=error)
            self.store.touch(run.chat_id)
            title = (self.store.get_chat(run.chat_id) or {}).get("title") or "untitled"
            logger.info("run %s %s · chat “%s” · %s model calls · %.1fs", run.id[:4], status,
                        title, stats.get("model_calls", 0), (stats.get("duration_ms") or 0) / 1000)
        except Exception:  # noqa: BLE001 - the turn may have been cut by an edit
            logger.exception("could not record the end of turn %s", run.turn_id)
        run.finish(status, error)


__all__ = ["Backend", "turn_view"]
