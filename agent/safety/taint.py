"""Whether outside content is in a chat. Once set it stays for the chat: the content is in its history."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from strands.hooks import HookProvider, HookRegistry
from strands.hooks.events import AfterToolCallEvent
from strands.tools.mcp.mcp_agent_tool import MCPAgentTool

from agent.tools.web import TOOLS as WEB_TOOLS


class Taint(HookProvider):
    """Set by a result from the web tools or an untrusted MCP server (this hook), a PDF read from a
    link, instructions found in a result (fence.py) and page content (server/state.py). Once set,
    the grid asks before changes, deletes and creates outside the workspace, and egress has a budget.
    """

    def __init__(self, tainted: bool = False, on_set: Callable[[], None] | None = None,
                 untrusted: Callable[[str], bool] | None = None) -> None:
        self._set = tainted
        self._on_set = on_set
        #: Whether an MCP tool, by its agent-facing name, returns outside content.
        self.untrusted = untrusted or (lambda _name: False)

    def __bool__(self) -> bool:
        return self._set

    def set(self) -> None:
        if self._set:
            return
        self._set = True
        if self._on_set is not None:
            self._on_set()

    def register_hooks(self, registry: HookRegistry, **kwargs: Any) -> None:
        registry.add_callback(AfterToolCallEvent, self._after_tool)

    def _after_tool(self, event: AfterToolCallEvent) -> None:
        name = str(event.tool_use.get("name", ""))
        if name in WEB_TOOLS or (isinstance(event.selected_tool, MCPAgentTool) and self.untrusted(name)):
            self.set()


__all__ = ["Taint"]
