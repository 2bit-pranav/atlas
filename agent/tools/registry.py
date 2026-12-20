"""Which of Atlas's tools are on (`tools.atlas`). Harness built-in tools are all off:
Atlas's own replace them (decisions.md)."""

from __future__ import annotations

from agent.config.settings import Settings

#: Atlas's tools in a stable order: the tool list is part of the prompt prefix, so
#: reordering it between turns would cost a full re-read.
ATLAS_TOOLS: tuple[str, ...] = ("find_files", "list_folder", "read_file", "create_file", "copy_file",
                                "move_file", "delete_file", "web_search", "read_url", "run_skill", "calculate", "dates",
                                "remember")


def enabled_tools(settings: Settings) -> list[str]:
    switches = settings.tools.atlas.model_dump()
    return [name for name in ATLAS_TOOLS if switches.get(name)]


__all__ = ["ATLAS_TOOLS", "enabled_tools"]
