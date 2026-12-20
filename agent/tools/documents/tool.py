"""Writing files: `create_file` makes a new one. Atlas does not change files that exist
(decisions.md, 2026-12-19): its model reads, finds and writes text; editing is the user's.

The model writes **Markdown** for a new document, which a small model writes
reliably, and the converters turn it into docx, pdf or xlsx.

Guarantees:

1. **Never a corrupt file.** Each document is written to a temporary file,
   reopened with its own library to prove it parses, and only then moved into
   place. A failure leaves nothing behind.
2. **`create_file` never replaces a file**: a taken name gets a new one. After
   failed edits the model once regenerated a whole workbook over the original
   (decisions.md, 2026-11-03). Its own drafts of the turn it may make again.
3. **One precise error,** in words the model can act on, not a traceback.
4. **Binary files are only written through this tool.** The tool policy
   (`policy.py`) refuses shell text writes on .docx/.xlsx/.pdf/.pptx.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from strands import tool

from agent.ingest.store import Store
from agent.tools.documents.base import DocumentError
from agent.tools.documents.create import create
from agent.tools.documents.references import expand


def _failed(message: str) -> dict[str, Any]:
    """An error result, so the failure counts as one (agent/recovery/ nudges on it)."""
    return {"status": "error", "content": [{"text": f"Error: {message}"}]}


class Drafts(set[Path]):
    """The files the writing tools made this turn, and the name each was asked for."""

    def __init__(self) -> None:
        super().__init__()
        #: The name asked for -> the free name it was saved under.
        self.asked: dict[Path, Path] = {}


def _free(target: Path, drafts: set[Path] | None = None) -> Path:
    """`target`, or the first `name-2.ext`, `name-3.ext` ... that does not exist.

    A file this same turn created (`drafts`) is the turn's own draft and may be
    made again: sent back by the done check, the model wrote its full summary as
    `summary-2.docx` beside its one-bullet `summary.docx` (2026-11-14). So is the
    draft saved under another name because the name asked for was taken: told to
    make six documents again "under the same name", the model gave the names of
    the six originals and got six more files (2026-11-15)."""
    if drafts is not None and target in drafts:
        return target
    asked = drafts.asked if isinstance(drafts, Drafts) else {}
    if asked.get(target) in (drafts or ()):
        return asked[target]
    n, out = 2, target
    while out.exists():
        out, n = target.with_name(f"{target.stem}-{n}{target.suffix}"), n + 1
    if out != target:
        asked[target] = out
    return out


def document_tools(workspace: Path, shown: Callable[[Path], str], resolve: Callable[[str], Path],
                   store: Store, chat: str, drafts: set[Path] | None = None,
                   place_new: Callable[[str], Path] | None = None) -> dict[str, Any]:
    """The writing tools for one chat, by name. `resolve` places a path as every
    file tool does (`placement.locate`)."""

    @tool(name="create_file")
    def create_file(path: str, content: str, title: str = "") -> Any:
        """Create a new file: Word (.docx), PDF (.pdf) or Excel (.xlsx) from Markdown, or a text file
        (.md, .txt, .csv, .json, .html) saved exactly as written.

        Write the whole document as Markdown in `content`: # headings, paragraphs,
        **bold**, *italic*, - bullets, 1. numbered lists, tables
        (| Name | Total |, then |---|---|, then one row per line), and images
        as ![caption](path) on their own line -- to keep a source document's
        images, copy the ![...](asset:...) lines its reader printed, exactly. For .xlsx,
        every Markdown table becomes a sheet named after the heading above it.
        To copy a table or numbers from another file exactly, put a reference on its own
        line: {{report.docx#t1}} (a Word table), {{sales.xlsx!North!A1:C41}} (cells),
        {{sales.xlsx sql: SELECT ...}} or
        {{orders.csv sql: SELECT region, SUM(total) FROM orders GROUP BY region}}.
        An existing file is never replaced: the new one gets a new name.

        Args:
            path: File name (saved in your workspace) or a full path, ending in .docx, .pdf, .xlsx,
                .md, .txt, .csv, .json or .html.
            content: The document, as Markdown (a text file: its exact text).
            title: Optional document title.
        """
        asked = (place_new or resolve)(path)   # a new file: a bare name is the workspace's
        target = _free(asked, drafts)
        try:
            content = expand(content, resolve)
            info = create(target, content, title or None, base=workspace,
                          asset=lambda ref: store.asset(chat, ref))
        except DocumentError as exc:
            return _failed(str(exc))
        except Exception as exc:  # noqa: BLE001 - the model needs words, not a traceback
            return _failed(f"could not create {target.name}: {type(exc).__name__}: {exc}")
        if drafts is not None:
            drafts.add(target)
        missing = info.pop("missing_images", [])
        detail = ", ".join(f"{v} {k.replace('_', ' ')}" for k, v in info.items() if v)
        size = target.stat().st_size
        renamed = (f" {asked.name} already exists and was left unchanged, so this is saved as "
                   f"{target.name}." if target != asked else "")
        note = (f" These images were not found and were left out: {', '.join(missing)}. "
                "Use the exact image lines the reader printed." if missing else "")
        return (f"Created {shown(target)} ({size:,} bytes{'; ' + detail if detail else ''}).{renamed}{note} "
                "The user sees it as a download in the chat; tell them it is ready.")

    return {"create_file": create_file}


__all__ = ["Drafts", "document_tools"]
