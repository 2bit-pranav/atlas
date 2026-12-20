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
        """Read any file: PDF (scans included), Word, Excel, CSV, text, code or an image. A document's
        first read starts with its map (pages, sections, tables, sheets and their columns), and every
        result says what it did not show and the exact call that reads more.

        What changed between two versions of a file: read the newer one with against="<the older
        one>". Do not read both and compare them yourself: code finds every change.
        To find something, search with a few words, e.g. search="invoice number", then read the
        part it names with at. For totals, counts and filters use sql: an Excel sheet is a table
        named after the sheet, sql='SELECT SUM("revenue") FROM "Mar"'; a CSV is a table named after
        the file, sql='SELECT region, SUM(total) FROM orders GROUP BY region'.

        Args:
            path: The file's name in your workspace, its full path, or an https link to a PDF. With
                fields: a folder, or a pattern like "invoices/*.pdf".
            at: The part to read: pages "3-5" (PDF), a section "2" (Word), a sheet "Mar" or cells
                "Mar!A1:D20" (Excel), lines "40-80" (text).
            search: Words to find; returns the passages holding them, with where they are.
            sql: One SELECT query over an Excel workbook or a CSV.
            fields: The same facts copied out of many files, e.g. ["invoice number", "date", "amount
                due"]: one row per file, each value checked against it, saved as a CSV.
            against: An earlier version of the file: lists what changed, in the content and in
                its properties.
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
