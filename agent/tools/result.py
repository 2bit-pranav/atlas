"""The one shape of a tool failure."""

from __future__ import annotations

from typing import Any


def error(message: str) -> dict[str, Any]:
    """An error result, so Strands and agent/recovery/ count the failure as one."""
    return {"status": "error", "content": [{"text": f"Error: {message}"}]}
