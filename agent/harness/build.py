"""
build_agent: the one place that calls create_harness (agent/AGENTS.md).

Each manager resolves its part of the settings; this file asks them for their
parts and assembles one Strands Agent per turn, so a LIVE setting applies to
the next message. It needs no server.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from strands_harness import build_system_prompt, create_harness

from agent.chats.snapshots import Snapshots
from agent.config import dirs
from agent.config.settings import Settings
from agent.ingest.store import store_for
from agent.model.build import RetryPlan, build_model
from agent.model.call import ModelCall
from agent.model.local import effective
from agent.prompt.system import _compose_instructions, _tool_sources
from agent.recovery.done_check import DoneCheck
from agent.recovery.model_retry import LocalModelRetry
from agent.recovery.tool_failures import ToolFailures
from agent.safety.egress import EgressGuard
from agent.safety.fence import InputFence
from agent.safety.floor import AtlasFiles
from agent.safety.limits import RunLimits
from agent.safety.policy import Approver, ToolPolicy
from agent.safety.provenance import ProvenanceCheck
from agent.safety.scope import Scope, upload_key
from agent.safety.taint import Taint
from agent.skills.catalog import SkillCatalog
from agent.tools.files import file_tools
from agent.tools.find import finding_tools, where_are
from agent.tools.maths.tools import maths_tools
from agent.tools.reading.base import Reader, read_budget
from agent.tools.reading.read_file import read_file_tool
from agent.tools.registry import enabled_tools
from agent.tools.run_skill import skill_run_tools
from agent.tools.web import read_key, web_tools
from agent.tools.writing.create_file import Drafts, document_tools
from agent.windows.paths import shown_in

#: Long-term memory off (decisions.md): all four are required; `memory=False` alone is not enough.
MEMORY_OFF: dict[str, Any] = {
    # Harness long-term memory: writes .agent/memory/*.md and retrieves into
    # every turn.
    "memory": False,
    # The harness context manager's "agentic" mode adds a `retrieve_context`
    # tool and offloads bulky tool results to an external stash. The same family
    # of leak as memory: the stash is not part of any snapshot, so restore
    # cannot rewind it.
    "context_manager": False,
    # Vends `strands_manage_background_task`. It survives turning off memory,
    # the context manager, built-in tools and plugins; only this removes it.
    "background_tasks": False,
    # The `todos` plugin vends `todo_write`; `environment` vends its own tools.
    # Neither is persistent, but every tool schema costs prompt tokens.
    "builtin_plugins": [],
}


def build_conversation_manager(settings: Settings) -> Any:
    """Earlier tool results shortened near the window ("trim", runtime/context.py), or nothing trimmed ("null")."""
    from strands.agent.conversation_manager import NullConversationManager

    from agent.harness.trim import ContextTrimmer

    c = settings.context
    if c.conversation_manager == "null":
        return NullConversationManager()
    return ContextTrimmer(c.window or settings.model.context_size, c.prune_trigger_ratio, c.prune_target_ratio)


def build_agent(
    settings: Settings,
    *,
    chat_id: str,
    thinking: bool = False,
    restore_snapshot_id: str | None = None,
    session_manager: Any = None,
    tools: list | None = None,
    retry: RetryPlan | None = None,
    observer: Callable[[dict[str, Any]], None] | None = None,
    approver: Approver | None = None,
    sensitive: Callable[[str], bool] | None = None,
    chat_grants: list | None = None,
    taint: Taint | None = None,
    uploads: Iterable[Path | str] = (),
    request: str = "",
) -> Any:
    """Build one Strands `Agent` for one turn.

    Args:
        restore_snapshot_id: rewind to this snapshot before returning. The
            agent is built empty and then restored, never the other way round.
        tools: extra tools (MCP) added beside the built-ins.
        retry: set on a retried turn, to widen sampling.
        observer: receives model-call stats and retry notices for the run.
        approver: asks the user (installs, paths outside the allowed folders,
            sensitive MCP tools). Without one, those calls are refused with an
            explanation.
        sensitive: whether a tool, by its agent-facing name, must ask first.
        chat_grants: the chat's "Allow for this chat" answers, kept across turns.
        taint: whether outside content is in the chat (safety/taint.py); a fresh one if not given.
        uploads: the files the user attached to this chat: changing or deleting one asks.
        request: the user's message, for the done check (what it asked to be made).
    """
    workspace_dir = dirs.workspace(settings, chat_id)
    taint = taint or Taint()
    skill_manager = SkillCatalog(settings)

    if session_manager is None:
        session_manager = Snapshots(settings, chat_id).manager()

    model = build_model(settings, thinking=thinking, retry=retry, observer=observer)

    # settings.system_prompt is an *extension*: `instructions=` appends to the
    # harness prompt, so the harness guidance is always retained.
    skills = skill_manager.enabled()
    enabled = set(enabled_tools(settings))
    scope = _scope(settings, workspace_dir, uploads)
    # The tools place a path exactly as the policy checks it: one rule (Scope.place).
    resolve = scope.place
    shown = shown_in(workspace_dir)
    store = store_for(dirs.data_dir(settings))
    # Stop reaches a tool that loops (read_file's fields, run_skill) through the agent's cancel signal.
    built: dict[str, Any] = {}

    def cancelled() -> bool:
        return "agent" in built and built["agent"].cancel_signal.is_set()

    # The reads that loop (read_file's fields) ask the model through ModelCall: the run's limits, Stop
    # and trace hold.
    limits = RunLimits(settings.limits, observer=observer)
    ask = ModelCall(settings, observer=observer, limits=limits, cancelled=cancelled)
    # Files the writing tools made this turn: the turn may make them again (documents/tool._free).
    drafts = Drafts()

    writers = document_tools(workspace_dir, shown, resolve, store, chat_id, drafts, place_new=scope.place_new)
    atlas_tools = [t for t in (*finding_tools(scope, resolve, shown, store),
                               read_file_tool(Reader(
                                   store, chat_id, resolve, shown, workspace_dir, bool(effective(settings)["vision"]),
                                   # Sized for the served window (server/state.py).
                                   read_budget(settings.context.window or settings.model.context_size),
                                   taint.set, ask, scope.place_new, drafts)),
                               writers["create_file"],
                               *file_tools(resolve, shown, scope.place_target),
                               # Not offered without a key: a tool that only fails wastes a turn.
                               *(web_tools(dirs.data_dir(settings)) if read_key(dirs.data_dir(settings)) else []),
                               *maths_tools(),
                               *skill_run_tools(dirs.skills_dir(settings), lambda: {s["name"] for s in skills},
                                                # A bare name is the workspace's: placed like a read, the
                                                # output name met an old download of that name and was
                                                # merged in as an input (2026-11-21).
                                                workspace_dir, scope.place_new, cancelled))
                   if t.tool_name in enabled]
    instructions = _compose_instructions(settings, chat_id, _tool_sources(
        [t.tool_name for t in atlas_tools], [s["name"] for s in skills], list(tools or [])))

    agent = create_harness(
        model=model,
        instructions=instructions or None,
        session=session_manager,
        skills=[s["path"] for s in skills] or False,
        tools=[*atlas_tools, *(tools or [])],
        builtin_tools={"*": False},
        # The four off-switches, together. Any one of them alone is not enough.
        **MEMORY_OFF,
        conversation_manager=build_conversation_manager(settings),
        caching=False,
        # Strands' default handler prints every streamed token to stdout. Under
        # `atlas start` that console is cp1252, so an emoji or an arrow in an
        # answer raised UnicodeEncodeError and failed the whole run. Atlas
        # reads the stream itself and never wants the printout.
        callback_handler=None,
        # Recovery is hooks, not prompt text: see agent/recovery/.
        retry_strategy=LocalModelRetry(settings.recovery, observer=observer),
        # Before a tool runs: the run's limits, then one ordered policy
        # (policy.py), so a refused repeat never shows a card. After: recovery.
        # The input fence first: after-tool callbacks run in reverse, so it wraps results last.
        hooks=[InputFence(taint, observer), limits,
               # Everything that leaves the machine, before the policy could show a card for it.
               EgressGuard(store=store, chat=chat_id, request=request, taint=taint, observer=observer),
               ToolPolicy(scope, approver=approver, observer=observer,
                          ask_outside=settings.access.ask_outside, sensitive=sensitive, taint=taint,
                          mode=settings.access.mode, chat_grants=chat_grants),
               ToolFailures(settings.recovery, observer=observer,
                                   where=lambda args: where_are(scope, shown, args)),
               # End-of-turn callbacks run in reverse: the provenance rail after the done check,
               # so a turn the done check sent back is not sent back twice.
               ProvenanceCheck(observer=observer, documents=lambda: [t for _n, t in store.texts(chat_id)], request=request),
               DoneCheck(workspace_dir, request, observer=observer, place=scope.place_new),
               taint],
    )

    built["agent"] = agent
    if restore_snapshot_id:
        _restore(agent, session_manager, restore_snapshot_id, instructions)

    return agent


def _scope(settings: Settings, workspace: Path, uploads: Iterable[Path | str] = ()) -> Scope:
    """What a turn may touch without asking: its workspace and the allowed folders.

    Readable as well: the skills (their SKILL.md and scripts) and the Python
    environment that runs them.
    """
    import sys

    return Scope(
        workspace=workspace,
        folders=[Path(f).expanduser() for f in settings.access.folders if f.strip()],
        readable=[dirs.skills_dir(settings), Path(sys.executable).resolve().parents[1]],
        protected=AtlasFiles(root=dirs.ROOT, data=dirs.data_dir(settings),
                            mcp_config=dirs.mcp_config(settings), venv=Path(sys.prefix),
                            skills=dirs.skills_dir(settings), workspace=workspace),
        uploads=frozenset(upload_key(u) for u in uploads),
    )


def _restore(
    agent: Any, session_manager: Any, snapshot_id: str, instructions: str
) -> None:
    """Restore a snapshot, then re-apply what the snapshot may have overridden.

    The snapshot's stored `system_prompt` wins over the one passed to
    `create_harness`, so the prompt is set again afterwards. Without this, an
    edited prompt would have no effect on any chat that already has history.

    The prompt is **recomposed** with `build_system_prompt`, the harness's own
    function: assigning our text raw dropped the harness guidance, leaving only
    our text on the first restored turn.
    """
    ok = _run(session_manager.restore_snapshot(agent, snapshot_id=snapshot_id))
    if not ok:
        raise ValueError(
            f"restore_snapshot({snapshot_id}) failed. The id is unknown, or the "
            "snapshot file was pruned. Retrying is not possible; the chat tree "
            "points at a snapshot that does not exist."
        )
    agent.system_prompt = _harness_prompt(instructions)


def _harness_prompt(instructions: str) -> str:
    """The harness prompt with our instructions appended, as the harness would.

    Returns an empty string when there is nothing to append, which leaves the
    agent on the harness default.
    """
    if not instructions or not instructions.strip():
        return ""
    return str(build_system_prompt(instructions=instructions))


def _run(coro: Any) -> Any:
    """Run a coroutine from sync code, whether or not a loop is already running."""
    import asyncio

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    # Called on a thread with a running loop: run in a private loop on another
    # thread. The server calls `build_agent` via `asyncio.to_thread`, so it
    # normally takes the `asyncio.run` path above.
    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


__all__ = ["MEMORY_OFF", "build_agent", "build_conversation_manager"]
