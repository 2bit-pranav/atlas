"""Recovery after a tool runs: re-run a crash, count a non-zero exit as a
failure, tell the model what to do next, resume once after giving up."""

from __future__ import annotations

import json
import logging
from collections import Counter
from collections.abc import Callable
from typing import Any

from strands.hooks import HookProvider, HookRegistry
from strands.hooks.events import (
    AfterInvocationEvent,
    AfterToolCallEvent,
    BeforeInvocationEvent,
)

from agent.config.settings import ResilienceSettings
from agent.recovery.model_retry import Notify

logger = logging.getLogger(__name__)


NUDGE = (
    "Your last tool call failed and you stopped. Read the error above, then "
    "fix the command or arguments, or try a different way, and continue. If it "
    "really cannot be done, tell the user exactly what failed and why."
)


class ToolFailureRecovery(HookProvider):
    """Keeps a run going after a tool fails, within a fixed budget per turn."""

    def __init__(self, settings: ResilienceSettings, notify: Notify | None = None,
                 where: Callable[[dict[str, Any]], str] | None = None) -> None:
        self.settings = settings
        self._notify = notify
        #: A failed call's arguments -> where the files it named really are (finding.where_are).
        self._where = where
        self._crashes: Counter[str] = Counter()
        self._failures = 0
        #: Errors already counted this turn: six edits sent at once with one mistake used up a budget of 3
        #: on the same error, and the model was told to stop (2026-12-17).
        self._errors: set[str] = set()
        self._last_failed = False
        self._nudged = False
        self._resuming = False

    def register_hooks(self, registry: HookRegistry, **kwargs: Any) -> None:
        registry.add_callback(BeforeInvocationEvent, self._before_invocation)
        registry.add_callback(AfterToolCallEvent, self._after_tool)
        registry.add_callback(AfterInvocationEvent, self._after_invocation)

    def _before_invocation(self, event: BeforeInvocationEvent) -> None:
        # A resume is a new invocation of the same turn: keep the budget.
        if self._resuming:
            self._resuming = False
            return
        self._crashes.clear()
        self._failures = 0
        self._errors.clear()
        self._last_failed = False
        self._nudged = False

    def _after_tool(self, event: AfterToolCallEvent) -> None:
        use_id = str(event.tool_use.get("toolUseId", ""))
        if event.exception is not None and event.cancel_message is None:
            if self._crashes[use_id] < self.settings.tool_crash_retries:
                self._crashes[use_id] += 1
                # With the traceback: the bare type ("raised ValueError") could not be traced (2026-11-07).
                logger.warning("tool %s raised %s; re-running", event.tool_use.get("name"),
                               type(event.exception).__name__, exc_info=event.exception)
                event.retry = True
                return

        if _nonzero_exit(event.result):
            # The harness's `shell` reports a command that exited non-zero as
            # a *successful* tool call. The model then reads "success" and
            # tells the user it worked; mark it as the failure it is.
            event.result = {**event.result, "status": "error"}

        if event.result.get("status") != "error" or event.cancel_message is not None:
            self._last_failed = False
            return

        error = next((str(b.get("text", "")).strip()[:300] for b in event.result.get("content") or []
                      if isinstance(b, dict) and str(b.get("text", "")).strip()), "")
        self._failures += error not in self._errors or not error
        self._errors.add(error)
        self._last_failed = True
        limit = self.settings.tool_failure_limit
        if self._failures < limit:
            note = (f"[Atlas] This call failed ({self._failures} of {limit} allowed failures "
                    "this turn). Read the error above, fix the arguments or try a "
                    "different command, and call a tool again. Do not guess why it failed.")
        else:
            note = (f"[Atlas] {limit} tool calls have failed this turn. Stop calling tools. "
                    "Tell the user what you tried, the exact error, and what they could do.")
        content = list(event.result.get("content") or [])
        if not any(isinstance(b, dict) and str(b.get("text", "")).strip() for b in content):
            # A blank error is the worst case for a small model: say so plainly.
            content.append({"text": "The tool failed without an error message."})
        tool_input = event.tool_use.get("input")
        hint = self._where(tool_input) if self._where and isinstance(tool_input, dict) else ""
        if hint and self._failures < limit:
            content.append({"text": hint})
        content.append({"text": note})
        event.result = {**event.result, "content": content}

    def _after_invocation(self, event: AfterInvocationEvent) -> None:
        if not (self.settings.nudge_after_failure and self._last_failed and not self._nudged):
            return
        if self._failures >= self.settings.tool_failure_limit:
            return
        result = event.result
        if result is None or getattr(result, "stop_reason", None) != "end_turn":
            return
        self._nudged = True
        self._resuming = True
        logger.info("model stopped after a failed tool call; resuming once")
        if self._notify is not None:
            # The answer it gave up with is now out of date; the UI folds it away.
            self._notify({"type": "resumed", "reason": "tool failure"})
        event.resume = NUDGE


def _nonzero_exit(result: dict[str, Any]) -> bool:
    """True for a shell result whose JSON body carries a non-zero `exit_code`."""
    for block in result.get("content") or []:
        text = block.get("text") if isinstance(block, dict) else None
        if not isinstance(text, str) or '"exit_code"' not in text:
            continue
        try:
            code = json.loads(text).get("exit_code")
        except (ValueError, AttributeError):
            continue
        if isinstance(code, int) and code != 0:
            return True
    return False


__all__ = ["NUDGE", "ToolFailureRecovery"]
