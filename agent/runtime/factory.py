"""
build_agent: the one place that calls create_harness (agent/AGENTS.md).

Each manager resolves its part of the settings; this file asks them for their
parts and assembles one Strands Agent per turn, so a LIVE setting applies to
the next message. It needs no server.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from strands_harness import create_harness

from agent.config import paths
from agent.config.settings import Settings
from agent.extension.form_fill import read_profile
from agent.ingest.store import store_for
from agent.integrations.skills.catalog import SkillManager
from agent.model.sampling import RetryPlan, build_model
from agent.model.server import effective as effective_caps
from agent.platform.windows_shell import WindowsLocalEnvironment, default_environment
from agent.platform.winpaths import shown_in
from agent.prompt.system import _compose_instructions, _tool_sources
from agent.recovery.done_check import DoneCheck
from agent.recovery.model_retry import LocalModelRetry
from agent.recovery.tool_recovery import ToolFailureRecovery
from agent.runtime.memory import MemoryManager
from agent.runtime.model_call import ModelCall
from agent.runtime.restore import _restore
from agent.runtime.skill_tools import SkillTools
from agent.safety.approvals import Approver
from agent.safety.egress import EgressGuard
from agent.safety.limits import RunLimits
from agent.safety.policy import TaintTracker, ToolPolicy
from agent.safety.protected import Protected
from agent.safety.provenance import Provenance
from agent.safety.rails import InputFence, own_words
from agent.safety.scope import Scope, upload_key
from agent.store.snapshots import SessionManager
from agent.tools.documents.tool import Drafts, document_tools
from agent.tools.edit_text import edit_text
from agent.tools.files import file_tools
from agent.tools.finding import finding_tools, where_are
from agent.tools.manager import ToolManager
from agent.tools.maths.tool import maths_tools
from agent.tools.read_file import read_file_tool
from agent.tools.skills_run import skill_run_tools
from agent.tools.web import read_key, web_tools

#: Where Atlas's own notes start in a user message (server/services/prompt.py, prompt/notes.py).
_ATLAS_NOTES = re.compile(r"\n*(?:Files attached to this message|\[Context, not to repeat)")


def build_conversation_manager(settings: Settings) -> Any:
    """Earlier tool results shortened near the window ("trim", runtime/context.py), or nothing trimmed ("null")."""
    from strands.agent.conversation_manager import NullConversationManager

    from agent.runtime.context import TrimToolResults

    c = settings.context
    if c.conversation_manager == "null":
        return NullConversationManager()
    return TrimToolResults(c.window or settings.model.context_size, c.prune_trigger_ratio, c.prune_target_ratio)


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
    tainted: Callable[[], bool] | None = None,
    untrusted: Callable[[str], bool] | None = None,
    on_taint: Callable[[], None] | None = None,
    sandbox: Any = None,
    uploads: Iterable[Path | str] = (),
    writes: Iterable[str] = (),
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
        tainted: whether outside content (a web page, a fetch) has entered the chat.
        untrusted: whether an MCP tool, by its agent-facing name, returns outside content.
        on_taint: called when a tool brings outside content in (`TaintTracker`).
        uploads: the files the user attached to this chat: changing or deleting one asks.
        writes: skills whose writing tools the turn starts with (`skill_tools.for_message`).
        request: the user's message, for the done check (what it asked to be made).
    """
    tool_manager = ToolManager(settings)
    memory_manager = MemoryManager(settings)
    workspace_dir = paths.chat_dir(settings, chat_id)
    skill_manager = SkillManager(settings)

    if session_manager is None:
        session_manager = SessionManager(settings, chat_id).manager()

    model = build_model(settings, thinking=thinking, retry=retry, observer=observer)

    # settings.system_prompt is an *extension*: `instructions=` appends to the
    # harness prompt, so the harness guidance is always retained.
    builtin = tool_manager.builtin_tools()
    skills = skill_manager.enabled()
    enabled = set(tool_manager.atlas_tools())
    scope = _scope(settings, workspace_dir, uploads)
    # The tools place a path exactly as the policy checks it: one rule (Scope.place).
    resolve = scope.place
    shown = shown_in(workspace_dir)
    store = store_for(paths.data_dir(settings))
    # Stop reaches a tool that loops (read_file's fields, run_skill) through the agent's cancel signal.
    built: dict[str, Any] = {}

    def cancelled() -> bool:
        return "agent" in built and built["agent"].cancel_signal.is_set()

    # The reads that loop (read_file's fields) ask the model through ModelCall: the run's limits, Stop
    # and trace hold.
    limits = RunLimits(settings.limits, notify=observer)
    ask = ModelCall(settings, observer=observer, limits=limits, cancelled=cancelled)
    # Files the writing tools made this turn: the turn may make them again (documents/tool._free).
    drafts = Drafts()

    def said() -> str:
        """The user's own words in this chat, and their saved details: all replace_in_doc may write.
        Without the notes Atlas adds to a message: the attachment note's "convert it" read as the
        user asking to convert, and a retyped PDF was let through (2026-11-17)."""
        texts = [request]
        for m in (built["agent"].messages if "agent" in built else []):
            if m.get("role") == "user":
                texts += [_ATLAS_NOTES.split(str(b["text"]))[0] for b in m.get("content") or []
                          if isinstance(b, dict) and "text" in b and not str(b["text"]).startswith("[Atlas]")]
        return own_words("\n".join(texts)) + "\n" + read_profile(settings)

    writers = document_tools(workspace_dir, shown, resolve, store, chat_id, drafts, place_new=scope.place_new, said=said)
    atlas_tools = [t for t in (*finding_tools(scope, resolve, shown, store),
                               read_file_tool(store, chat_id, resolve, shown, workspace_dir,
                                              bool(effective_caps(settings)["vision"]), ask, on_taint,
                                              place_new=scope.place_new, drafts=drafts),
                               writers["create_file"], edit_text,
                               *file_tools(resolve, shown, scope.place_target),
                               # Not offered without a key: a tool that only fails wastes a turn.
                               *(web_tools(paths.data_dir(settings)) if read_key(paths.data_dir(settings)) else []),
                               *maths_tools(),
                               *skill_run_tools(paths.skills_dir(settings), lambda: {s["name"] for s in skills},
                                                # A bare name is the workspace's: placed like a read, the
                                                # output name met an old download of that name and was
                                                # merged in as an input (2026-11-21).
                                                workspace_dir, scope.place_new, cancelled))
                   if t.tool_name in enabled]
    # The tools that change an existing document come with its type (runtime/skill_tools.py).
    skill_tools = SkillTools(preload=set(writes), tools={name: t for name, t in writers.items()
                                                         if name in enabled and name != "create_file"})
    instructions = _compose_instructions(settings, chat_id, _tool_sources(
        [*builtin, *(t.tool_name for t in atlas_tools)], [s["name"] for s in skills], list(tools or [])))

    agent = create_harness(
        model=model,
        # The stock environment shells out to `sh`, which does not exist on
        # Windows. `sandbox=` is the documented seam; the shell tool picks it
        # up from `agent.sandbox` with no other change.
        sandbox=sandbox if sandbox is not None else default_environment(
            cwd=paths.chat_dir(settings, chat_id), skills=paths.skills_dir(settings),
            folders=scope.folders),
        instructions=instructions or None,
        session=session_manager,
        skills=[s["path"] for s in skills] or False,
        interventions=tool_manager.interventions(),
        tools=[*tool_manager.extra_tools(), *atlas_tools, *(tools or [])],
        builtin_tools={"*": False, **{name: True for name in builtin}},
        # The four off-switches, together. Any one of them alone is not enough.
        **memory_manager.harness_args(),
        conversation_manager=build_conversation_manager(settings),
        caching=False,
        # Strands' default handler prints every streamed token to stdout. Under
        # `atlas start` that console is cp1252, so an emoji or an arrow in an
        # answer raised UnicodeEncodeError and failed the whole run. Atlas
        # reads the stream itself and never wants the printout.
        callback_handler=None,
        # Recovery is hooks, not prompt text: see agent/recovery/.
        retry_strategy=LocalModelRetry(settings.resilience, notify=observer),
        # Before a tool runs: the run's limits, then one ordered policy
        # (policy.py), so a refused repeat never shows a card. After: recovery.
        # The input fence first: after-tool callbacks run in reverse, so it wraps results last.
        hooks=[InputFence(on_taint, observer), limits,
               # Everything that leaves the machine, before the policy could show a card for it.
               EgressGuard(store=store, chat=chat_id, request=request, tainted=tainted or (lambda: False),
                           untrusted=untrusted, observer=observer),
               ToolPolicy(scope, approver=approver, observer=observer,
                          ask_outside=settings.access.ask_outside, sensitive=sensitive, tainted=tainted,
                          mode=settings.access.mode, chat_grants=chat_grants),
               ToolFailureRecovery(settings.resilience, notify=observer,
                                   where=lambda args: where_are(scope, shown, args)),
               # End-of-turn callbacks run in reverse: the provenance rail after the done check,
               # so a turn the done check sent back is not sent back twice.
               Provenance(notify=observer, documents=lambda: [t for _n, t in store.texts(chat_id)], request=request),
               DoneCheck(workspace_dir, request, notify=observer, place=scope.place_new),
               skill_tools,
               *([TaintTracker(untrusted or (lambda _name: False), on_taint)] if on_taint else [])],
    )

    built["agent"] = agent
    if isinstance(agent.sandbox, WindowsLocalEnvironment):
        agent.sandbox.cancel_signal = agent.cancel_signal  # Stop ends a running command too
    if restore_snapshot_id:
        _restore(agent, session_manager, restore_snapshot_id, instructions)
    skill_tools.sync(agent)  # the skills earlier turns loaded bring their tools again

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
        readable=[paths.skills_dir(settings), Path(sys.executable).resolve().parents[1]],
        protected=Protected(root=paths.ROOT, data=paths.data_dir(settings),
                            mcp_config=paths.mcp_config(settings), venv=Path(sys.prefix),
                            skills=paths.skills_dir(settings), workspace=workspace),
        uploads=frozenset(upload_key(u) for u in uploads),
    )


__all__ = ["build_agent", "build_conversation_manager"]
