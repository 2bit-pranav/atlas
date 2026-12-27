"""Old tool results cut down to the lines that matter when a chat nears the window.

Most of a long chat's context is tool results: a PDF read, a workbook, a search. Past
`prune_trigger_ratio` of the window they are shortened, oldest first, until the history is
under `prune_target_ratio`:

1. earlier turns' results: the lines that matter for that turn's question stay (pick.py),
   word for word, with the exact call that brings the rest back;
2. the long text finished calls were given (a document's Markdown passed to `create_file`:
   the file is on disk);
3. this turn's results the same way as 1, its newest kept whole;
4. still over: the kept lines go too, oldest first.

No message is dropped, no answer is touched, and nothing is rewritten by the model. A stub
also keeps a read's map of the file (read_file.py) and the numbers and addresses of the web
sources it held, which the model still cites.

It is checked before every model call: Strands asks its conversation manager only once a run
has ended, too late for a turn that fills the window by itself. The system prompt and the tool
list fill the same window, so they are counted. The history changes only when the trigger is
crossed, so llama.cpp's cached prefix survives every ordinary turn, and the trimmed history is
what the next snapshot saves. A context overflow (the estimate was low) trims the same way; if
nothing is left to trim the error stands.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Callable
from typing import Any

from strands.agent.conversation_manager import ConversationManager
from strands.hooks import BeforeModelCallEvent, HookRegistry

from agent.harness.pick import Pick, by_words
from agent.safety.fence import unfenced, untrusted
from agent.tools.reading.read_file import MAP_MARK

logger = logging.getLogger(__name__)

#: Characters per token, for a turn's first call: Qwen3.5 gives 4.6 to 5.2 on whole requests (2026-12-22).
#: After it, the size llama-server reported is used.
CHARS_PER_TOKEN = 4.0
#: The same for what was added since that report: dense figures give fewer characters per token.
ADDED_CHARS_PER_TOKEN = 3.0
#: What a picture counts as, not its bytes: about a thousand tokens.
IMAGE_CHARS = 4000
#: A result this short is left as it is: the stub would save nothing.
MIN_RESULT = 400
#: Lines are picked from a longer result only: from a short one they would save little.
MIN_PICKED = 2000
#: How much of a question goes to the pick, and into the stub's label.
QUESTION_CHARS, LABEL_CHARS = 600, 120
#: An argument shorter than this is left: a path, a query, a cell's value.
MIN_ARGUMENT = 1500
_RESULT_STUB, _ARGUMENT_STUB = "[Earlier result", "[Earlier text"
#: `[3] Title - site (...)` with its address on the next line (tools/web.py), or a stub's own `[3] https://...`.
_SOURCE = re.compile(r"^\[(\d+)\] (?:[^\n]*\n\s+)?(https?://\S+)", re.M)
_FENCED = re.compile(r'<untrusted source="([^"\n]*)">')
#: Only a stub without lines says this; one that kept some can still lose them.
_GONE = "removed"


def _size(messages: list[dict[str, Any]]) -> int:
    return len(json.dumps(messages, default=lambda o: "x" * IMAGE_CHARS if isinstance(o, bytes) else str(o),
                          ensure_ascii=False))


def _fixed(agent: Any) -> int:
    """What every request carries before the history: the system prompt and the tool list."""
    return len(str(agent.system_prompt or "")) + len(json.dumps(agent.tool_registry.get_all_tool_specs(), default=str))


def _asked(message: dict[str, Any]) -> str:
    """What the user wrote in it, or "". A tool result is not theirs, nor is Atlas sending the turn
    back ("[Atlas] Not done yet ..."): taken for one, what the turn had read was an earlier turn's."""
    if message.get("role") != "user":
        return ""
    return next((str(b["text"]) for b in message.get("content") or []
                 if "text" in b and not str(b["text"]).startswith("[Atlas]")), "")


def _current_start(messages: list[dict[str, Any]]) -> int:
    """Where the current turn begins: the last message the user wrote."""
    return next((i for i in range(len(messages) - 1, -1, -1) if _asked(messages[i])), len(messages))


def _question(messages: list[dict[str, Any]], i: int) -> str:
    """What was asked when message `i` came. A short follow-up ("and page 12?") says little alone,
    so the question before it goes with it."""
    asked = [q for m in messages[:i] if (q := _asked(m))][-2:]
    if not asked:
        return ""
    own = asked[-1][:QUESTION_CHARS]
    if len(asked) == 2 and len(_label(own)) < 60:
        return f"{own}\n(Asked just before: {_label(asked[0])})"
    return own


def _label(question: str) -> str:
    first = question.strip().split("\n", 1)[0].replace('"', "'")
    return first if len(first) <= LABEL_CHARS else first[:LABEL_CHARS] + "…"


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


def _stub(result: dict[str, Any], use: dict[str, Any], question: str, pick: Pick | None) -> dict[str, Any]:
    """The result with only its picked lines, or without any when there is no `pick`."""
    fenced = "\n".join(str(b.get("text", "")) for b in result.get("content") or [] if isinstance(b, dict))
    text, sources, call = unfenced(fenced), _sources(use.get("name", ""), fenced), _call(use)
    # A read's map stays: what the file holds, so the model knows what to read again.
    the_map, _, rest = text.partition("\n\n") if text.startswith(MAP_MARK) else ("", "", text)
    kept = pick(question, call, rest) if pick else ""
    if kept:
        note = (f"{_RESULT_STUB} of {call}, shortened to save space: only the lines for \"{_label(question)}\" "
                f"were kept, word for word. For anything else make the same call again.{sources}]")
    else:
        # Which part it was: a call for pages 6-60 showed 6-10.
        what = re.split(r"[;\n]", rest, maxsplit=1)[0][:LABEL_CHARS] if pick else ""
        note = (f"{_RESULT_STUB} of {call}, {len(text):,} characters, {_GONE} to save space"
                + (f" ({what}): no line in it was picked for \"{_label(question)}\"" if what else "")
                + f". Make the same call again if you need it.{sources}]")
    body = "\n\n".join(p for p in (the_map, kept) if p)
    if body and (m := _FENCED.match(fenced)):
        body = untrusted(body, m[1])
    return {**result, "content": [{"text": f"{body}\n{note}" if body else note}]}


def _stub_results(messages: list[dict[str, Any]], end: int, limit_chars: int, pick: Pick | None = None) -> int:
    uses: dict[str, dict[str, Any]] = {}
    done = 0
    for i in range(end):
        content = messages[i].get("content") or []
        for k, block in enumerate(content):
            if "toolUse" in block:
                uses[block["toolUse"].get("toolUseId", "")] = block["toolUse"]
            result = block.get("toolResult")
            if not result or _size(messages) <= limit_chars:
                continue
            text = "\n".join(str(b.get("text", "")) for b in result.get("content") or [] if isinstance(b, dict))
            stub = text[text.rfind(_RESULT_STUB):] if _RESULT_STUB in text else ""
            if len(text) < (MIN_PICKED if pick else MIN_RESULT) or (stub and (pick or f"characters, {_GONE}" in stub)):
                continue
            content[k] = {**block, "toolResult": _stub(result, uses.get(result.get("toolUseId", ""), {}),
                                                       _question(messages, i), pick)}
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


def trim(messages: list[dict[str, Any]], limit_chars: int, pick: Pick = by_words) -> int:
    """Shorten the history, in the order this module's docstring gives, until it is under
    `limit_chars`. Changes `messages` in place; returns how many results and arguments it shortened."""
    done = _stub_results(messages, _current_start(messages), limit_chars, pick)
    if _size(messages) > limit_chars:
        done += _stub_arguments(messages, limit_chars)
    if _size(messages) > limit_chars:
        done += _stub_results(messages, _newest_result(messages), limit_chars, pick)
    if _size(messages) > limit_chars:
        done += _stub_results(messages, _newest_result(messages), limit_chars)
    return done


class ContextTrimmer(ConversationManager):
    def __init__(self, window_tokens: int, trigger: float, target: float, pick: Pick = by_words,
                 observer: Callable[[dict[str, Any]], None] | None = None) -> None:
        super().__init__()
        self.window, self.pick = window_tokens, pick
        self._observer = observer or (lambda _event: None)
        self.trigger, self.target = int(window_tokens * trigger), int(window_tokens * target)
        self.target_ratio = target
        self._sent = 0   # characters in the last request

    def register_hooks(self, registry: HookRegistry, **kwargs: Any) -> None:
        super().register_hooks(registry, **kwargs)
        registry.add_callback(BeforeModelCallEvent, self._before_model)

    async def _before_model(self, event: BeforeModelCallEvent) -> None:
        # On a thread: picking asks the model, and the run's stream and Stop must go on meanwhile.
        await asyncio.to_thread(self.make_room, event.agent)

    def _tokens(self, agent: Any, size: int) -> int:
        """The next request in tokens: the last one as llama-server counted it, plus an estimate of what is new."""
        counted = getattr(agent.model, "prompt_tokens", 0) if self._sent else 0
        if not counted:
            return int(size / CHARS_PER_TOKEN)
        if size <= self._sent:
            return int(counted * size / self._sent)
        return int(counted + (size - self._sent) / ADDED_CHARS_PER_TOKEN)

    def apply_management(self, agent: Any, **kwargs: Any) -> None:
        """Strands asks when a run has ended. Nothing to do: the next model call checks first."""

    def make_room(self, agent: Any) -> None:
        fixed = _fixed(agent)
        size = fixed + _size(agent.messages)
        tokens = self._tokens(agent, size)
        if tokens > self.trigger:
            self._observer({"type": "trim", "state": "start", "before": round(100 * tokens / self.window)})
            n = trim(agent.messages, int(self.target * size / tokens) - fixed, self.pick)
            logger.info("context near the window: %d earlier tool results and arguments shortened", n)
            before, size = size, fixed + _size(agent.messages)
            self._observer({"type": "trim", "state": "done", "shortened": n,
                            "before": round(100 * tokens / self.window),
                            "after": round(100 * tokens * size / before / self.window)})
        self._sent = size

    def reduce_context(self, agent: Any, e: Exception | None = None, **kwargs: Any) -> None:
        # The window is full, whatever the estimate said: cut to a share of what is there. By words:
        # Strands calls this on the server's own loop, where asking the model would stop the stream.
        fixed = _fixed(agent)
        done = trim(agent.messages, int((fixed + _size(agent.messages)) * self.target_ratio) - fixed)
        if e is not None and not done:
            raise e


__all__ = ["ContextTrimmer", "trim"]

