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
again. Still over, those openings go too. No message is dropped, nothing is summarised by the model.
A stub keeps what the model needs to get the result back: a read's map of the file
(read_file.py), the exact call that made it, and the numbers and addresses of the web
sources it held, which the model still cites.

It is checked before every model call, not only when a turn ends. Strands asks
its conversation manager once, after the run: a turn that re-made six documents
grew from 65k to 108k characters, the whole window, with nothing trimmed, six
copies of document text among it (2026-11-15).

The system prompt and the tool list fill the same window, so they are counted: left out, a
16k window overflowed with the history "under" its limit (2026-12-22).

It changes the history only when the trigger is crossed, so llama.cpp's cached
prompt prefix survives every ordinary turn. The trimmed history is what the
next snapshot saves: the chat goes on from it. A context overflow (the estimate
was low) trims the same way; if nothing is left to trim the error stands.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from strands.agent.conversation_manager import ConversationManager
from strands.hooks import BeforeModelCallEvent, HookRegistry

from agent.tools.reading.read_file import MAP_MARK

logger = logging.getLogger(__name__)

#: Characters per token, for a turn's first call: Qwen3.5 gives 4.6 to 5.2 on whole requests (2026-12-22).
#: After it, the size llama-server reported is used.
CHARS_PER_TOKEN = 4.0
#: The same for what was added since that report: dense figures give fewer characters per token.
ADDED_CHARS_PER_TOKEN = 3.0
#: What a picture counts as, not its bytes: about a thousand tokens.
IMAGE_CHARS = 4000
#: What is kept of a result from the current turn when it must be shortened.
HEAD = 600
#: A result this short is left as it is: the stub would save nothing.
MIN_RESULT = 400
#: An argument shorter than this is left: a path, a query, a cell's value.
MIN_ARGUMENT = 1500
_RESULT_STUB, _ARGUMENT_STUB = "[Earlier result", "[Earlier text"
#: `[3] Title - site (...)` with its address on the next line (tools/web.py), or a stub's own `[3] https://...`.
_SOURCE = re.compile(r"^\[(\d+)\] (?:[^\n]*\n\s+)?(https?://\S+)", re.M)
#: Only a whole stub says this; a result cut to its opening can still be removed.
_GONE = "removed"


def _size(messages: list[dict[str, Any]]) -> int:
    return len(json.dumps(messages, default=lambda o: "x" * IMAGE_CHARS if isinstance(o, bytes) else str(o),
                          ensure_ascii=False))


def _fixed(agent: Any) -> int:
    """What every request carries before the history: the system prompt and the tool list."""
    return len(str(agent.system_prompt or "")) + len(json.dumps(agent.tool_registry.get_all_tool_specs(), default=str))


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


def _sources(name: str, text: str) -> str:
    """The web sources a result holds, number and address only: a title is the page's own words."""
    if name not in ("web_search", "read_url"):
        return ""     # a document's own reference list is numbered too
    found = dict(_SOURCE.findall(text)[:1 if name == "read_url" else None])
    return " Its sources:" + "".join(f"\n[{n}] {url}" for n, url in found.items()) + "\n" if found else ""


def _stub(result: dict[str, Any], use: dict[str, Any], head: int = 0) -> dict[str, Any]:
    texts = [str(b.get("text", "")) for b in result.get("content") or [] if isinstance(b, dict)]
    size = sum(map(len, texts))
    sources = _sources(use.get("name", ""), "\n".join(texts))
    if head:
        return {**result, "content": [{"text": "\n".join(texts)[:head].rstrip() + f"\n{_RESULT_STUB} of {_call(use)} "
                                               f"cut to its first {head} of {size:,} characters to save space. Use "
                                               f"what is above; make the call again only if you need the rest.{sources}]"}]}
    # A read's map stays: what the file holds, so the model knows what to read again.
    kept = texts[0].split("\n\n", 1)[0] + "\n" if texts and texts[0].startswith(MAP_MARK) else ""
    return {**result, "content": [{"text": f"{kept}{_RESULT_STUB} of {_call(use)}, {size:,} characters, {_GONE} "
                                           f"to save space. Make the same call again if you need it.{sources}]"}]}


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
            if not result:
                continue
            text = "\n".join(str(b.get("text", "")) for b in result.get("content") or [] if isinstance(b, dict))
            stub = text[text.rfind(_RESULT_STUB):] if _RESULT_STUB in text else ""
            if len(text) < max(MIN_RESULT, head * 2) or (stub and (head or f"characters, {_GONE}" in stub)):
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
    results to their opening, then to a stub (its newest kept whole), oldest first, until the history is under
    `limit_chars`. Changes `messages` in place; returns how many were stubbed."""
    done = _stub_results(messages, _current_start(messages), limit_chars)
    if _size(messages) > limit_chars:
        done += _stub_arguments(messages, limit_chars)
    if _size(messages) > limit_chars:
        done += _stub_results(messages, _newest_result(messages), limit_chars, head=HEAD)
    if _size(messages) > limit_chars:
        done += _stub_results(messages, _newest_result(messages), limit_chars)
    return done


class ContextTrimmer(ConversationManager):
    def __init__(self, window_tokens: int, trigger: float, target: float) -> None:
        super().__init__()
        self.trigger, self.target = int(window_tokens * trigger), int(window_tokens * target)
        self.target_ratio = target
        self._sent = 0   # characters in the last request

    def register_hooks(self, registry: HookRegistry, **kwargs: Any) -> None:
        super().register_hooks(registry, **kwargs)
        registry.add_callback(BeforeModelCallEvent, lambda event: self.apply_management(event.agent))

    def _tokens(self, agent: Any, size: int) -> int:
        """The next request in tokens: the last one as llama-server counted it, plus an estimate of what is new."""
        counted = getattr(agent.model, "prompt_tokens", 0) if self._sent else 0
        if not counted:
            return int(size / CHARS_PER_TOKEN)
        if size <= self._sent:
            return int(counted * size / self._sent)
        return int(counted + (size - self._sent) / ADDED_CHARS_PER_TOKEN)

    def apply_management(self, agent: Any, **kwargs: Any) -> None:
        fixed = _fixed(agent)
        size = fixed + _size(agent.messages)
        tokens = self._tokens(agent, size)
        if tokens > self.trigger:
            n = trim(agent.messages, int(self.target * size / tokens) - fixed)
            logger.info("context near the window: %d earlier tool results and arguments shortened", n)
            size = fixed + _size(agent.messages)
        self._sent = size

    def reduce_context(self, agent: Any, e: Exception | None = None, **kwargs: Any) -> None:
        # The window is full, whatever the estimate said: cut to a share of what is there.
        fixed = _fixed(agent)
        done = trim(agent.messages, int((fixed + _size(agent.messages)) * self.target_ratio) - fixed)
        if e is not None and not done:
            raise e


__all__ = ["ContextTrimmer", "trim"]

