"""Old tool results shortened to a one-line stub when a chat nears the window.

Most of a long chat's context is tool results from earlier turns: a 16-page
PDF read, a workbook, a search. The answers built from them stay; the raw
results are rarely needed again, and the model can call the tool again if it
needs one. So when the history passes `prune_trigger_ratio` of the window, the
oldest earlier turns' results are replaced by a stub, oldest first, until it is
under `prune_target_ratio`. If that is not enough, the long text a finished
call was given goes the same way (a whole document's Markdown passed to
`create_file`: the file is on disk, the call's result says so), earlier
turns first, then this turn's. If one long turn is still over, this turn's own
results are cut to their opening `HEAD` characters, oldest first, its newest
kept whole: the model keeps the gist of what it found instead of fetching it
again. No message is dropped, nothing is summarised by the model.
A stub keeps what the model needs to get the result back: a read's map of the file
(read_file.py) and the exact call that made it.

It is checked before every model call, not only when a turn ends. Strands asks
its conversation manager once, after the run: a turn that re-made six documents
grew from 65k to 108k characters, the whole window, with nothing trimmed, six
copies of document text among it (2026-11-15).

It changes the history only when the trigger is crossed, so llama.cpp's cached
prompt prefix survives every ordinary turn. The trimmed history is what the
next snapshot saves: the chat goes on from it. A context overflow (the estimate
was low) trims the same way; if nothing is left to trim the error stands.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from strands.agent.conversation_manager import ConversationManager
from strands.hooks import BeforeModelCallEvent, HookRegistry

from agent.tools.reading.read_file import MAP_MARK

logger = logging.getLogger(__name__)

#: Characters per token, rounded down for safety: Qwen3.5 gives 3.2 on a history of tool calls and results.
CHARS_PER_TOKEN = 3.0
#: What is kept of a result from the current turn when it must be shortened.
HEAD = 600
#: A result this short is left as it is: the stub would save nothing.
MIN_RESULT = 400
#: An argument shorter than this is left: a path, a query, a cell's value.
MIN_ARGUMENT = 1500
_RESULT_STUB, _ARGUMENT_STUB = "[Earlier result", "[Earlier text"


def _size(messages: list[dict[str, Any]]) -> int:
    return len(json.dumps(messages, default=str, ensure_ascii=False))


def _current_start(messages: list[dict[str, Any]]) -> int:
    """Where the current turn begins: the last message the user wrote. Not a tool result, and not
    Atlas sending the turn back ("[Atlas] Not done yet ..."): taken for the user, that made
    everything the turn had read so far an "earlier turn"."""
    for i in range(len(messages) - 1, -1, -1):
        m = messages[i]
        if m.get("role") == "user" and any("text" in b and not str(b["text"]).startswith("[Atlas]")
                                           for b in m.get("content") or []):
            return i
    return len(messages)


def _call(use: dict[str, Any]) -> str:
    """The call as the model wrote it, its short arguments only: `read_file(path="a.pdf", at="3")`."""
    given = use.get("input")
    args: dict[str, Any] = given if isinstance(given, dict) else {}
    shown = ", ".join(f"{k}={json.dumps(v, ensure_ascii=False)}" for k, v in args.items()
                      if isinstance(v, str | int | float | list) and len(json.dumps(v, ensure_ascii=False)) <= 200 and v)
    return f"{use.get('name', 'a tool')}({shown})"


def _stub(result: dict[str, Any], use: dict[str, Any], head: int = 0) -> dict[str, Any]:
    texts = [str(b.get("text", "")) for b in result.get("content") or [] if isinstance(b, dict)]
    size = sum(map(len, texts))
    if head:
        return {**result, "content": [{"text": "\n".join(texts)[:head].rstrip() + f"\n{_RESULT_STUB} of {_call(use)} "
                                               f"cut to its first {head} of {size:,} characters to save space. Use "
                                               "what is above; make the call again only if you need the rest.]"}]}
    # A read's map stays: what the file holds, so the model knows what to read again.
    kept = texts[0].split("\n\n", 1)[0] + "\n" if texts and texts[0].startswith(MAP_MARK) else ""
    return {**result, "content": [{"text": f"{kept}{_RESULT_STUB} of {_call(use)}, {size:,} characters, removed "
                                           "to save space. Make the same call again if you need it.]"}]}


def _stub_results(messages: list[dict[str, Any]], end: int, limit_chars: int, head: int = 0) -> int:
    uses: dict[str, dict[str, Any]] = {}
    done = 0
    for i in range(end):
        if _size(messages) <= limit_chars:
            break
        content = messages[i].get("content") or []
        for k, block in enumerate(content):
            if "toolUse" in block:
                uses[block["toolUse"].get("toolUseId", "")] = block["toolUse"]
            result = block.get("toolResult")
            if not result or any(_RESULT_STUB in str(b.get("text", "")) for b in result.get("content") or []
                                 if isinstance(b, dict)):
                continue
            if sum(len(str(b.get("text", ""))) for b in result.get("content") or [] if isinstance(b, dict)) < max(MIN_RESULT, head * 2):
                continue
            content[k] = {**block, "toolResult": _stub(result, uses.get(result.get("toolUseId", ""), {}),
                                                       head if i >= _current_start(messages) else 0)}
            done += 1
    return done


def _stub_arguments(messages: list[dict[str, Any]], limit_chars: int) -> int:
    """The long text finished calls were given, oldest first. A call still waiting for its result is left."""
    finished = {b["toolResult"].get("toolUseId") for m in messages for b in m.get("content") or [] if "toolResult" in b}
    done = 0
    for m in messages:
        if _size(messages) <= limit_chars:
            break
        content = m.get("content") or []
        for k, block in enumerate(content):
            use = block.get("toolUse")
            if not use or use.get("toolUseId") not in finished or not isinstance(use.get("input"), dict):
                continue
            given = {key: (f"{_ARGUMENT_STUB} given to {use.get('name', 'a tool')}, {len(v):,} characters, removed "
                           "to save space. The call ran: its result is below.]"
                           if isinstance(v, str) and len(v) >= MIN_ARGUMENT and not v.startswith(_ARGUMENT_STUB) else v)
                     for key, v in use["input"].items()}
            if given != use["input"]:
                content[k] = {**block, "toolUse": {**use, "input": given}}
                done += 1
    return done


def _newest_result(messages: list[dict[str, Any]]) -> int:
    return max((i for i, m in enumerate(messages) if any("toolResult" in b for b in m.get("content") or [])), default=0)


def trim(messages: list[dict[str, Any]], limit_chars: int) -> int:
    """Stub earlier turns' tool results, then finished calls' long arguments, then cut this turn's
    results to their opening (its newest kept whole), oldest first, until the history is under
    `limit_chars`. Changes `messages` in place; returns how many were stubbed."""
    done = _stub_results(messages, _current_start(messages), limit_chars)
    if _size(messages) > limit_chars:
        done += _stub_arguments(messages, limit_chars)
    if _size(messages) > limit_chars:
        done += _stub_results(messages, _newest_result(messages), limit_chars, head=HEAD)
    return done


class ContextTrimmer(ConversationManager):
    def __init__(self, window_tokens: int, trigger: float, target: float) -> None:
        super().__init__()
        self.trigger_chars = int(window_tokens * trigger * CHARS_PER_TOKEN)
        self.target_chars = int(window_tokens * target * CHARS_PER_TOKEN)

    def register_hooks(self, registry: HookRegistry, **kwargs: Any) -> None:
        super().register_hooks(registry, **kwargs)
        registry.add_callback(BeforeModelCallEvent, lambda event: self.apply_management(event.agent))

    def apply_management(self, agent: Any, **kwargs: Any) -> None:
        if _size(agent.messages) > self.trigger_chars:
            n = trim(agent.messages, self.target_chars)
            logger.info("context near the window: %d earlier tool results and arguments shortened", n)

    def reduce_context(self, agent: Any, e: Exception | None = None, **kwargs: Any) -> None:
        done = trim(agent.messages, self.target_chars)
        if e is not None and not done:
            raise e


__all__ = ["ContextTrimmer", "trim"]

