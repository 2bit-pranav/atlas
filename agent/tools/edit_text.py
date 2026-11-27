"""`edit_text`: the harness's exact-string `edit`, under a name that says what it is for.

Named `edit`, it sat beside `edit_docx` and `edit_xlsx` as one of three near-twins
for a 2B model to choose between, and was called on Word files with edit_docx's
arguments (policy._documents still refuses that and names the right tool). The
function is the harness's own, so it reads and writes through `agent.sandbox`
exactly as before; only the name and the description change.
"""

from __future__ import annotations

from strands import tool
from strands_harness.tools import file_tools as _harness


async def _edit_text(path: str, old_str: str, new_str: str, tool_context) -> str:  # noqa: ANN001
    """Change text in a plain-text or code file (.txt, .md, .csv, .json, .html, code): replace one exact
    string. `old_str` must appear exactly once; copy it from read_file. Not for .docx, .xlsx or .pdf.

    Args:
        path: The file's full path, as read_file shows it.
        old_str: The exact text to find. It must be unique in the file.
        new_str: The text to put in its place.
        tool_context: Injected by the framework. Not user-facing.
    """
    return await _harness.edit._tool_func(path, old_str, new_str, tool_context)


edit_text = tool(name="edit_text", context="tool_context")(_edit_text)

__all__ = ["edit_text"]
