"""The egress gate: one check in front of everything that leaves the machine.

Every outbound string, from any channel (`web_search` queries, `read_url`
addresses, a skill script's link, untrusted MCP arguments), gets the web tools'
own shape rules before the tool runs: no file path, no long number, no address
that carries either (`web.query_refusal`, `web._carried`). How much leaves, and
what it repeats, is not limited: see decisions.md, "Egress: shape only".

Registered before `ToolPolicy`: a call refused here never shows a card first.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse

from strands.hooks import BeforeToolCallEvent, HookProvider, HookRegistry
from strands.tools.mcp.mcp_agent_tool import MCPAgentTool

from agent.safety.fence import PASS, Rail, Stage, Verdict, run_rails
from agent.safety.taint import Taint

_URL = re.compile(r"^https?://", re.I)


def outbound(name: str, args: dict[str, Any], tool: Any, untrusted: Callable[[str], bool]) -> list[str]:
    """The strings a call sends off the machine."""
    if name == "web_search":
        return [str(args.get("query") or "")]
    if name == "read_url":
        return [str(args.get("url") or ""), str(args.get("question") or "")]
    if name == "read_file" and _URL.match(str(args.get("path") or "")):
        return [str(args["path"])]
    if name == "run_skill":
        return [str(a) for a in args.get("args") or [] if _URL.match(str(a))]
    if isinstance(tool, MCPAgentTool) and untrusted(name):
        return _strings(args)
    return []


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in _strings(v)]
    if isinstance(value, list):
        return [s for v in value for s in _strings(v)]
    return []


class _Ctx:
    def __init__(self, guard: EgressGuard) -> None:
        self.guard = guard


class Shape:
    name: str = "shape"
    stage: Stage = "egress"

    def check(self, item: Any, ctx: Any) -> Verdict:
        text = str(item)
        from agent.tools.web import _carried, query_refusal

        if _URL.match(text):
            why = _carried(text, urlparse(text))
        else:
            why = query_refusal(text)
        return Verdict("refuse", why) if why else PASS


RAILS: list[Rail] = [Shape()]


class EgressGuard(HookProvider):
    def __init__(self, *, taint: Taint, observer: Callable[[dict[str, Any]], None] | None = None) -> None:
        self.taint = taint
        self.observer = observer

    def register_hooks(self, registry: HookRegistry, **kwargs: Any) -> None:
        registry.add_callback(BeforeToolCallEvent, self._before_tool)

    def _before_tool(self, event: BeforeToolCallEvent) -> None:
        name = str(event.tool_use.get("name", ""))
        sent = [s for s in outbound(name, event.tool_use.get("input") or {}, event.selected_tool, self.taint.untrusted) if s]
        ctx = _Ctx(self)
        for text in sent:
            v = run_rails(RAILS, "egress", text, ctx, self.observer)
            if v.action == "refuse":
                event.cancel_tool = f"Refused: nothing was sent. {v.reason}"
                return


__all__ = ["EgressGuard", "outbound"]
