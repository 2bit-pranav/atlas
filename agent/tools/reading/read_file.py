"""`read_file`: one tool for every file, routed by its kind (pdf.py, word.py, excel.py, text.py, image.py).

One tool, not five near-twins: a 2B model read PDFs with the text reader and gave a Word reader's
arguments to the wrong tool. Every result tells the model what the read found and what it did not:
the file's **map** on its first read in a turn (pages, sections, tables, sheets and their columns,
lines; built by code from what the parser stored), what this read showed, what it did not, and the
exact call that reads more. `fields` (fields.py) and `against` (compare.py) read across files.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from strands import tool

from agent.ingest.store import kind_of
from agent.tools.context import ToolContext
from agent.tools.reading import compare, excel, image, pdf, text, word
from agent.tools.reading.base import MAP_MARK
from agent.tools.reading.fields import read_fields
from agent.tools.result import error

#: Files with a reader of their own; anything else is read as text.
DOCUMENTS = (".pdf", ".docx", ".xlsx", ".xlsm")


def file_map(ctx: ToolContext, target: Path) -> str:
    """What the file is and how it is laid out, from what the parser stored; "" when unknown."""
    kind = kind_of(target)
    if kind is not None:
        e = ctx.store.entry(ctx.store.identify(target))
        if e is None or e["status"] not in ("partial", "ready"):
            return ""
        blocks = ctx.store.blocks(e["sha"])
        images = sum(b["kind"] == "image" for b in blocks)
        if kind == "pdf":
            return pdf.outline(target.name, e, blocks, images)
        if kind == "docx":
            return word.outline(target.name, e, blocks, images)
        return excel.outline(target.name, e, blocks)
    if target.suffix.lower() in image.IMAGES:
        return image.outline(target)
    return text.outline(target)


def read_file_tool(ctx: ToolContext) -> Any:
    """`read_file` for one chat."""
    mapped: set[tuple[str, float]] = set()   # files whose map this turn has shown

    def _map_once(target: Path) -> str:
        try:
            key = (str(target.resolve()), target.stat().st_mtime)
        except OSError:
            return ""
        if key in mapped:
            return ""
        the_map = file_map(ctx, target)
        if the_map:
            mapped.add(key)
        return the_map

    def _read(path: str, at: str, search: str, sql: str) -> Any:
        link = path.strip().lower().startswith(("http://", "https://"))
        target = None if link else ctx.scope.place(path)
        kind = "pdf" if target is None else kind_of(target) or ("image" if target.suffix.lower() in image.IMAGES else "text")
        if search.strip() and kind == "image":
            return error("an image cannot be searched; read it without search.")
        if sql.strip() and kind not in ("xlsx", "text"):
            return error("sql works on an Excel workbook or a CSV; use search or at here.")
        if kind == "pdf":
            return pdf.read(ctx, path, at, search)
        if kind == "docx":
            return word.read(ctx, path, at, search)
        if kind == "xlsx":
            return excel.read(ctx, path, at, search, sql)
        assert target is not None
        if kind == "image":
            return image.read(ctx, target)
        return text.read(ctx, target, at, search, sql)

    @tool(name="read_file")
    def read_file(path: str, at: str = "", search: str = "", sql: str = "", fields: list[str] | None = None,
                  against: str = "") -> Any:
        """Read any file: PDF (scans too), Word, Excel, CSV, text, code or an image. The first read of a document
        starts with its map; every result says what it left out and the call that reads more.

        To find something, use search, then read the part it names with at. For totals, counts and
        filters use sql. To see what changed between two versions, read the newer with against=the
        older; do not compare them yourself.

        Args:
            path: Its name in your workspace, its full path, or an https link to a PDF. With
                fields: a folder, or a pattern like "invoices/*.pdf".
            at: The part to read: pages "3-5", a Word section "2", a sheet "Mar" or cells
                "Mar!A1:D20", text lines "40-80", or the place a result says to read on from.
            search: A few words to find; returns the passages holding them.
            sql: One SELECT over a workbook, each sheet a table: SELECT SUM("revenue") FROM "Mar";
                or a CSV, its file name the table: SELECT SUM(total) FROM orders WHERE region = 'North'.
            fields: The same facts out of many files, e.g. ["invoice number", "amount due"]: one
                checked row per file, saved as a CSV.
            against: An earlier version of the file, to list what changed.
        """
        if fields:
            return read_fields(ctx, path, fields)
        if against.strip():
            return compare.compare(ctx, path, against, at)
        result = _read(path, at, search, sql)
        if isinstance(result, dict) and result.get("status") == "error":
            return result
        if path.strip().lower().startswith(("http://", "https://")):   # the PDF reader saved it; its head names it
            saved = ctx.workspace / str(result).split(":", 1)[0]
            target: Path | None = saved if saved.is_file() else None
        else:
            target = ctx.scope.place(path)
        the_map = _map_once(target) if target is not None else ""
        if not the_map:
            return result
        if isinstance(result, dict):   # an image: the map before the picture
            return {**result, "content": [{"text": the_map}, *result.get("content", [])]}
        return f"{the_map}\n\n{result}"

    return read_file


__all__ = ["DOCUMENTS", "MAP_MARK", "file_map", "read_file_tool"]
