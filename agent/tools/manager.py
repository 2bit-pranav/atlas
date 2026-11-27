"""`ToolManager`: turns `tools.builtin` into the harness's `builtin_tools` list.

It resolves configuration and nothing else, so dropping `shell` is a settings
edit rather than a code change. Checks before a tool runs are `policy.py`'s.
"""

from __future__ import annotations

from typing import Any

from strands_harness import BUILTIN_TOOL_NAMES

from agent.config.settings import Settings

#: The built-in tools a user can switch on, in `tools.builtin`. Every name here
#: must exist in `BUILTIN_TOOL_NAMES`; a typo would otherwise be a tool that
#: silently never appears. Deliberately absent: `write` (`create_file` makes
#: every new file, and a second writer was a near-twin the model had to choose
#: between), `edit` (registered by Atlas as `edit_text`, so its name says it is
#: for text files: agent/tools/edit_text.py), `web_search` (needs a cloud
#: provider's search or Exa, a third party that would see every query),
#: `programmatic_tool_caller` (lets the model run tools without asking),
#: `read` (uncapped, and its name drew it onto PDFs: Atlas's `read_file`
#: replaces it), `subagent` (a 2B model cannot orchestrate workers: 41% complete
#: against 88% for one turn, decisions.md 2026-11-04) and `web_fetch` (it
#: fetched any address, Atlas's own API on 127.0.0.1 included; pages come
#: through MCP fetch servers instead).
SWITCHABLE: tuple[str, ...] = ("shell",)


#: Atlas's own tools, given to the agent directly (not a skill, not MCP).
#: The always-offered ones are `*_file` (any format); the `edit_<format>` and `*_in_doc` ones come
#: with their skill (`SKILL_TOOLS`).
ATLAS_TOOLS: tuple[str, ...] = ("find_files", "list_folder", "read_file", "create_file", "edit_text", "copy_file",
                                "move_file", "delete_file", "web_search", "read_url", "edit_docx", "edit_xlsx",
                                "replace_in_doc", "run_skill", "calculate", "dates")


class ToolManager:
    """Resolves `tools.builtin` into harness built-in tool names."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def builtin_tools(self) -> list[str]:
        """The built-in tools to request, in the harness's own order.

        Stable because the tool list is part of the prompt prefix: reordering it
        between turns would change the cached prefix and cost a full re-read.
        """
        switches = self.settings.tools.builtin.model_dump()
        selected = {name for name in SWITCHABLE if switches.get(name)}
        unknown = selected - set(BUILTIN_TOOL_NAMES)
        if unknown:
            raise ValueError(
                f"unknown built-in tool names {sorted(unknown)}. "
                f"The harness provides: {sorted(BUILTIN_TOOL_NAMES)}"
            )
        return [n for n in BUILTIN_TOOL_NAMES if n in selected]

    def atlas_tools(self) -> list[str]:
        """Atlas's own tools that are switched on (`tools.atlas`), in a stable order."""
        switches = self.settings.tools.atlas.model_dump()
        return [name for name in ATLAS_TOOLS if switches.get(name)]

    def interventions(self) -> Any:
        """The `interventions=` argument, or None when `tools.interventions` is off.

        Off by default: the UI does not render the harness's own intervention
        prompts (approvals go through `ToolPolicy`), so enabling it would hang a
        run with nothing to answer it.
        """
        return None if not self.settings.tools.interventions else []

    def extra_tools(self) -> list[Any]:
        """Extra tools from settings. None: skills are scripts run via `shell`."""
        return []

    def describe(self) -> dict[str, Any]:
        """For `GET /settings`: what the switches actually resolved to."""
        return {
            "available": list(SWITCHABLE),
            "builtin_tools": self.builtin_tools(),
            "atlas_tools": self.atlas_tools(),
            "interventions": self.settings.tools.interventions,
        }


__all__ = ["ATLAS_TOOLS", "SWITCHABLE", "ToolManager"]
