"""Long-term memory is off, as a decision (docs/decisions.md): `MEMORY_OFF` holds
every `create_harness` switch needed to keep memory, and the tools that come
with it, out of the request.

**Why it is off (measured):**

- With a `Model` instance, the harness reuses that same model to distil facts,
  a model call every fifth turn (`IntervalTrigger(turns=5)`).
- Extraction runs in a background task whose failure is swallowed, so a broken
  extractor leaves an empty store that looks exactly like an isolated one. Two
  test runs concluded "no leak" for that reason alone.
- The store is a flat directory of `<slug>.md` files keyed by a slugified first
  line, with no session, chat or branch id, and `add()` appends to an existing
  slug.
- Injection is `trigger="everyTurn"`: entries go into the prompt every turn.

So a fact written in branch A stays on disk, `restore_snapshot` cannot remove
it, and branch B is handed it anyway. Turning memory on needs a design (scope
the store per chat, or filter by branch), not a flag.
"""

from __future__ import annotations

from typing import Any

#: All four are required; `memory=False` alone is not enough.
MEMORY_OFF: dict[str, Any] = {
    # Harness long-term memory: writes .agent/memory/*.md and retrieves into
    # every turn.
    "memory": False,
    # The harness context manager's "agentic" mode adds a `retrieve_context`
    # tool and offloads bulky tool results to an external stash. The same family
    # of leak as memory: the stash is not part of any snapshot, so restore
    # cannot rewind it.
    "context_manager": False,
    # Vends `strands_manage_background_task`. It survives turning off memory,
    # the context manager, built-in tools and plugins; only this removes it.
    "background_tasks": False,
    # The `todos` plugin vends `todo_write`; `environment` vends its own tools.
    # Neither is persistent, but every tool schema costs prompt tokens.
    "builtin_plugins": [],
}


__all__ = ["MEMORY_OFF"]
