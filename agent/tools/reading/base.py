"""What every reader shares: opening a parsed document, and the helpers the maps use."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agent.ingest.store import kind_of
from agent.tools.context import ToolContext
from agent.tools.result import error
from agent.tools.web import carried

#: Every map starts with this; the trimmer keeps a map when it stubs the result around it.
MAP_MARK = "Map of "
#: About 300 tokens: a contract with 200 headings must not fill the window on every read.
MAP_CHARS = 1200
#: How long a read waits for the text pass of a document.
WAIT_TEXT = 30.0


def open_document(ctx: ToolContext, path: str, kind: str) -> tuple[Path, dict[str, Any]] | dict[str, Any]:
    """The document's parsed entry, waited for, or an error result. The file was parsed at upload
    (agent/ingest/); one not ingested yet (an allowed folder, a script's output) is submitted now."""
    if not path.strip():
        # The model searched without naming the file; with one such file there is no doubt.
        only = [p for p in ctx.workspace.glob("*") if p.is_file() and kind_of(p) == kind]
        if len(only) != 1:
            return error(f"say which file: path is empty and the workspace has {len(only)} .{kind} files.")
        path = only[0].name
    if kind == "pdf" and path.lower().startswith(("http://", "https://")):
        from skills._shared import LinkError, save_link

        if why := carried(path):
            return error(why)
        try:
            target, _ = save_link(path, ".pdf", b"%PDF", "PDF", ctx.workspace)
        except LinkError as exc:
            return error(str(exc))
        if ctx.taint is not None:
            ctx.taint()  # a web document can carry instructions, like a web page
    elif "://" in path:
        # file:// would bypass the access check, which reads paths, not links.
        return error("give the file's path, not a link (only http(s) links are downloaded)")
    else:
        target = ctx.scope.place(path)
    if kind_of(target) != kind:
        return error(f"{target.name} is not a .{kind} file.")
    if not target.is_file():
        names = sorted(p.name for p in ctx.workspace.glob("*") if p.is_file() and not p.name.startswith("."))
        return error(f"no file {target.name}. Files in your workspace: {', '.join(names) or 'none'}.")
    sha = ctx.store.submit(target, ctx.chat)
    e = ctx.store.wait(sha, lambda e: e["status"] != "queued", WAIT_TEXT) if sha else None
    if e is None:
        return error(f"{target.name} is still being read; try again in a moment.")
    if e["status"] == "failed":
        return error(f"{target.name} could not be read: {e['error']}")
    return target, e


def decode(data: bytes) -> str | None:
    """Text, or None for a binary file."""
    if b"\x00" in data[:8192]:
        return None
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def copy_hint(name: str, example: str) -> str:
    """Said with every table the readers show. Asked to put rows or a total in a document, the
    model retyped them: an order left out, totals made up (decisions.md, 2026-11-14)."""
    table = Path(name).stem
    return (f"To put these rows or a total in a document, put a reference on its own line in create_file, "
            f"and code copies the rows in exactly: "
            f"{{{{{name} sql: {example.format(table=table)}}}}}. A total the same way, on its own line: "
            f"{{{{{name} sql: SELECT ROUND(SUM(<number column>), 2) AS total FROM {table if name.endswith('.csv') else '<sheet>'} ...}}}}.")


def span(pages: list[int]) -> str:
    """[1, 2, 3, 7] -> "1-3, 7"."""
    out: list[str] = []
    for p in pages:
        if out and "-" not in out[-1].split(", ")[-1] and int(out[-1]) == p - 1:
            out[-1] = f"{out[-1]}-{p}"
        elif out and "-" in out[-1] and int(out[-1].split("-")[1]) == p - 1:
            out[-1] = f"{out[-1].split('-')[0]}-{p}"
        else:
            out.append(str(p))
    return ", ".join(out)


def unread(name: str, what: str, at: str) -> str:
    """What a read left out and the calls that get it. Without it, a model that saw the first part of
    a log answered that the log has no errors."""
    return (f"Still unread: {what}; what you look for may be there. Find it: read_file(path=\"{name}\", "
            f"search=\"a few words\"). Read on: read_file(path=\"{name}\", at=\"{at}\").")


def size_text(n: int) -> str:
    return f"{n:,} bytes" if n < 1024 else f"{n / 1024:,.0f} KB" if n < 1024 * 1024 else f"{n / 1024 / 1024:,.1f} MB"


def listing(items: list[str], budget: int, sep: str = " · ") -> str:
    """As many items as fit in `budget` characters, then how many are left out."""
    out, used = [], 0
    for i, item in enumerate(items):
        if out and used + len(item) + len(sep) > budget:
            return sep.join(out) + f"{sep}... and {len(items) - i} more"
        out.append(item)
        used += len(item) + len(sep)
    return sep.join(out)


def contents(items: list[tuple[int, str]], budget: int = MAP_CHARS, sep: str = " · ") -> str:
    """(level, line) pairs as a table of contents of the whole file. Too long, the deepest levels go
    while five lines are left, then lines evenly from first to last: cut at the budget, the map of
    a 300-page PDF ended at page 28."""
    lines = [line for _, line in items]
    for level in sorted({lv for lv, _ in items}, reverse=True):
        upper = [line for lv, line in items if lv <= level]
        if len(upper) < 5:
            break
        lines = upper
        if len(sep.join(lines)) <= budget:
            break
    keep, shown = min(len(lines), budget // len(sep)), lines
    while keep > 1 and len(sep.join(shown)) > budget:
        shown = [lines[i * (len(lines) - 1) // (keep - 1)] for i in range(keep)]
        keep -= 1
    left_out = f" ({len(shown)} of {len(items)} shown, from the whole file)" if len(shown) < len(items) else ""
    return sep.join(shown) + left_out


def rows_only(b: dict[str, Any]) -> str:
    """A table block that goes on from the one before, without the header it repeats."""
    return b["text"].split("\n", 2)[-1] if b.get("more") else b["text"]


def found(hits: list[dict[str, Any]], where: str, what: str, search: str) -> str:
    """How a search's passages were found: one that only means something close may not be the answer."""
    near = sum(bool(b.get("near")) for b in hits)
    if near == len(hits):
        return f"{where}: without the words \"{search}\"; these {near} {what} are the closest in meaning, so check that they answer the question"
    return f"{where}: {len(hits)} {what} match \"{search}\"" + (f" ({near} by meaning, without the words)" if near else "")


def first_line(text: str, width: int = 60) -> str:
    line = next((ln.strip() for ln in str(text).splitlines() if ln.strip()), "")
    return line if len(line) <= width else line[:width - 3].rstrip() + "..."


__all__ = ["MAP_CHARS", "MAP_MARK", "contents", "copy_hint", "decode", "first_line", "found", "listing", "open_document", "rows_only", "size_text", "span", "unread"]
