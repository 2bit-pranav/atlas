"""The tools that change an existing document arrive with its type.

Reading and creating are always offered (`read_file`, `create_file`); `edit_docx`,
`edit_xlsx` and `replace_in_doc` (`SKILL_TOOLS`) are registered only once a document
of their type is in play, so a chat that only reads never carries their schemas.
Strands takes the tool list from the registry before every model call, so a tool
registered after a call is offered on the very next one. A type is unlocked, with no
`skills` call, when:

- the message or its attachments name it (`for_message`, passed in as `preload`);
- `read_file` opens a document of that type;
- `edit_text` is refused on one, or a locked tool is called (policy._documents says
  "call it again": it is there by then). The model tried a text write on a binary
  document before the document tool in 8 of 19 writing runs (2026-11-12);
- the `skills` tool loads the skill.

Unlocked types are kept in the agent's state, which the session snapshot saves, so
the next turn starts with them. They are always registered in `SKILL_TOOLS` order:
the list is part of llama.cpp's cached prompt prefix, and the same types must give
the same list, whether unlocked now or restored.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from strands.hooks import HookProvider, HookRegistry
from strands.hooks.events import AfterToolCallEvent

from agent.tools.documents.tool import SKILL_TOOLS, skill_of

#: Where the skills plugin keeps its state (strands.vended_plugins.skills).
_STATE_KEY = "agent_skills"
#: Where the types unlocked without the plugin are kept, so the next turn has them too.
_UNLOCKED_KEY = "atlas_unlocked"

#: The skill whose tools write each kind of file.
_BY_SUFFIX = {".docx": "docx", ".doc": "docx", ".xlsx": "xlsx", ".xlsm": "xlsx", ".xls": "xlsx", ".csv": "xlsx",
              ".pdf": "pdf"}
_NAMED = [(re.compile(r"\b(?:word document|\.?docx?)\b", re.I), "docx"),
          (re.compile(r"\b(?:excel|spreadsheet|workbook|\.?xlsx?)\b", re.I), "xlsx"),
          (re.compile(r"\b\.?pdf\b", re.I), "pdf")]


def for_message(text: str, files: list[str]) -> set[str]:
    """The skills whose tools a message is likely to need: the document types it or its attachments name."""
    found = {_BY_SUFFIX[s] for f in files if (s := Path(f).suffix.lower()) in _BY_SUFFIX}
    return found | {skill for pattern, skill in _NAMED if pattern.search(text or "")}


def activated(agent: Any) -> list[str]:
    data = agent.state.get(_STATE_KEY)
    return list(data.get("activated_skills", [])) if isinstance(data, dict) else []


def unlocked(agent: Any) -> list[str]:
    data = agent.state.get(_UNLOCKED_KEY)
    return list(data) if isinstance(data, list) else []


class SkillTools(HookProvider):
    """Registers the writing tools of every loaded skill, in a fixed order."""

    def __init__(self, tools: dict[str, Any], preload: set[str] | None = None) -> None:
        #: The writing tools that are switched on, by name.
        self.tools = tools
        #: Skills whose tools this turn has without loading them (`for_message`).
        self.preload = set(preload or ())

    def register_hooks(self, registry: HookRegistry, **kwargs: Any) -> None:
        registry.add_callback(AfterToolCallEvent, self._after_tool)

    def _after_tool(self, event: AfterToolCallEvent) -> None:
        name = str(event.tool_use.get("name"))
        args = event.tool_use.get("input") or {}
        suffix = Path(str(args.get("path", ""))).suffix.lower() if isinstance(args, dict) else ""
        if name == "skills" and (event.result or {}).get("status") != "error":
            self.sync(event.agent)
        elif name == "read_file" and (event.result or {}).get("status") != "error" and suffix != ".csv":
            self._unlock(event.agent, _BY_SUFFIX.get(suffix))
        elif name == "edit_text":
            # Refused on a binary document (policy._documents): the tool it was told to use is now there.
            self._unlock(event.agent, _BY_SUFFIX.get(suffix))
        elif name in self.tools and name not in event.agent.tool_registry.registry:
            # Called before its type was in play; refused with "call it again" (policy._documents).
            self._unlock(event.agent, skill_of(name))

    def _unlock(self, agent: Any, skill: str | None) -> None:
        if skill is None or skill in unlocked(agent):
            return
        self.preload.add(skill)
        agent.state.set(_UNLOCKED_KEY, sorted({*unlocked(agent), skill}))
        self.sync(agent)

    def sync(self, agent: Any) -> None:
        """The registry holds exactly the loaded skills' tools, in `SKILL_TOOLS` order."""
        wanted: list[str] = []
        loaded = set(activated(agent)) | set(unlocked(agent)) | self.preload
        for skill, names in SKILL_TOOLS.items():
            if skill in loaded:
                wanted += [n for n in names if n in self.tools and n not in wanted]
        registry = agent.tool_registry.registry
        current = [n for n in registry if n in self.tools]
        if current == wanted:
            return
        for name in current:
            registry.pop(name, None)
        for name in wanted:
            agent.tool_registry.register_tool(self.tools[name])


__all__ = ["SkillTools", "activated", "for_message", "unlocked"]
