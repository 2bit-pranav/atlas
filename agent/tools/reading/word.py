"""Word documents: sections, search, and the map. Read from the ingest store, never parsed here."""

from __future__ import annotations

import re
from typing import Any

from agent.tools.context import ToolContext
from agent.tools.reading.base import (
    MAP_MARK,
    contents,
    first_line,
    found,
    listing,
    open_document,
    span,
    unread,
)
from agent.tools.result import error

#: A place in the document as this reader prints it: "b157", "t1", "t1.r298". The ids count the file's
#: own paragraphs, tables and rows (agent/ingest/parse.py), so a tool that writes can take the same ones.
PLACE = re.compile(r"\[?([bt])(\d+)(?:\.r(\d+))?", re.I)


def _rows(b: dict[str, Any]) -> list[str]:
    """A table's rows as Markdown, the header with its `|---|` line first: row n is `_rows(b)[n - 1]`."""
    head, rule, *rest = b.get("md", b["text"]).split("\n")
    return [f"{head}\n{rule}", *(f"{ln} [r{n}]" for n, ln in enumerate(rest, 2))]


def block_text(b: dict[str, Any], name: str = "the document.docx", only: list[int] | None = None) -> str:
    """A block as the model sees it; of a table, `only` these rows, under its header.

    It is Markdown the model can copy as it is into a new document. Addresses stand at the end of a line,
    where a list, a heading and a table row stay what they are with one or without."""
    text = b.get("md", b["text"])
    if b["kind"] == "heading":
        number = f", section {b['section']}" if b["section"] else ""
        return f"{'#' * min(6, b.get('level') or 1)} {text} [{b['id']}{number}]"
    if b["kind"] == "table":
        rows, left = _rows(b), ""
        if only is not None:
            chosen = sorted({1, *only})
            if rest := [n for n in range(1, len(rows) + 1) if n not in chosen]:
                left = (f" Here: rows {span(chosen)}. Still unread: rows {span(rest)}; "
                        f"open one with read_file(path=\"{name}\", at=\"{b['id']}.r{rest[-1]}\").")
            rows = [rows[n - 1] for n in chosen]
        return (f"[{b['id']}: table, {b.get('rows')} rows x {b.get('cols')} cols.{left} {{{{{name}#{b['id']}}}}} on a line of its own "
                "in create_file copies all of it.]\n" + "\n".join(rows))
    return text if b["kind"] == "image" else f"{text} [{b['id']}]"


#: Items of one list are one block of lines: a blank line between them only costs room.
_LIST_GAP = re.compile(r"(?m)^(\s*(?:-|\d+\.) .*)\n\n(?=\s*(?:-|\d+\.) )")


def _joined(parts: list[str]) -> str:
    return _LIST_GAP.sub(r"\1\n", "\n\n".join(parts))


def _some_rows(b: dict[str, Any], name: str, order: list[int], room: int) -> list[int]:
    """The rows of a table that fit in `room`, taken in this order."""
    rows, out = _rows(b), []
    room -= len(block_text(b, name, []))
    for n in order:
        room -= len(rows[n - 1]) + 1
        if room < 0:
            break
        out.append(n)
    return out


def _fit(ctx: ToolContext, blocks: list[dict[str, Any]], name: str, row: int = 1) -> tuple[list[str], str]:
    """The blocks that fit in one read, the first (a table) from `row` on, and the place where the
    rest starts ("" when nothing is left). A table that does not fit is shown by rows: whole or not
    at all, a table of 400 rows was never shown."""
    out: list[str] = []
    room = ctx.budget
    for b in blocks:
        rows = list(range(row, b["rows"] + 1)) if b["kind"] == "table" else []
        text = block_text(b, name, rows if row > 1 else None)
        if len(text) > room:
            fits = _some_rows(b, name, rows, room) if rows else []
            if fits:
                return [*out, block_text(b, name, fits)], f"{b['id']}.r{fits[-1] + 1}"
            if out:
                return out, b["id"]
            # shortcut: one paragraph or row longer than a whole read is cut, and its end has no
            # place of its own; give paragraphs parts when a real file needs it.
            text = block_text(b, name, rows[:1]) if rows else text
            text = text[:room] + f" [... {len(text) - room:,} more characters of {b['id']} left out]"
            if len(rows) > 1:
                return [text], f"{b['id']}.r{row + 1}"
        out.append(text)
        room -= len(text) + 2
        row = 1
    return out, ""


def _fit_hits(ctx: ToolContext, hits: list[dict[str, Any]], name: str, search: str) -> list[str]:
    """The search's blocks that fit; of a table that does not, the rows holding the most of the words:
    a row with fewer (every row says "MR-") only hides them."""
    words = set(re.findall(r"\w+", search.lower()))
    out: list[str] = []
    room = ctx.budget
    for b in hits:
        text = block_text(b, name)
        if len(text) > room and b["kind"] == "table":
            held = {n: len(words & set(re.findall(r"\w+", ln.lower())))
                    for n, ln in enumerate(_rows(b), 1) if n > 1}
            most = max(held.values(), default=0)
            fits = _some_rows(b, name, [n for n in held if most and held[n] == most], room)
            text = block_text(b, name, fits) if fits else text
        if len(text) > room:
            if out:
                break
            text = text[:room] + f" [... {len(text) - room:,} more characters left out]"
        out.append(text)
        room -= len(text) + 2
    return out


def read(ctx: ToolContext, path: str, at: str = "", search: str = "") -> Any:
    """`at` is a section number from the outline, e.g. "3" or "3.2", or a place, e.g. "b157" or
    "t1.r298", to read on from. A long document read without one shows its first section."""
    got = open_document(ctx, path, "docx")
    if isinstance(got, dict):
        return got
    target, e = got
    name, sha = target.name, e["sha"]
    blocks = ctx.store.blocks(sha)
    marks = e["outline"] or []
    if search.strip():
        hits = ctx.store.search(sha, search)
        if not hits:
            return f"No paragraph or table in {name} holds any of: {search}."
        parts = _fit_hits(ctx, hits, name, search)
        return (found(hits, name, "blocks", search) + ", best first"
                + (f", showing {len(parts)}" if len(parts) < len(hits) else "") + ".\n\n" + _joined(parts))
    chosen, head, row = blocks, name, 1
    if place := PLACE.match(at.strip()):
        kind, number, row = place[1].lower(), int(place[2]), int(place[3] or 1)
        # Empty paragraphs count but have no block: b150 is the first one from there on.
        exact = at.strip().strip("[]")   # a picture's id, "b12.img1", is not its paragraph's
        start = next((i for i, b in enumerate(blocks) if b["id"] == exact), None)
        if start is None:
            start = next((i for i, b in enumerate(blocks) if b["id"][0] == kind
                          and int(b["id"][1:].split(".")[0]) >= number), None)
        if start is None or (kind == "t" and (blocks[start]["id"] != f"t{number}" or not 1 <= row <= blocks[start]["rows"])):
            return error(f"no {at.strip()} in {name}. Find a place in it with read_file(path=\"{name}\", search=\"words\").")
        chosen, head, row = blocks[start:], f"{name}: from {at.strip()}", row if kind == "t" else 1
    elif at.strip():
        s = at.strip().rstrip(".")
        chosen = [b for b in blocks if (b["section"] or "") == s or (b["section"] or "").startswith(s + ".")]
        if not chosen:
            known = ", ".join(o["section"] for o in marks) or "none (no headings)"
            return error(f"no section {s!r} in {name}. Sections: {known}.")
        head = f"{name}: section {s}"
    parts, onward = _fit(ctx, chosen, name, row)
    if onward and not at.strip() and marks:
        first = marks[0]["section"].split(".")[0]
        later = [o["section"] for o in marks if "." not in o["section"] and o["section"] != first]
        body = [b for b in blocks if (b["section"] or "") in ("", first) or (b["section"] or "").startswith(first + ".")]
        if later:
            parts, onward = _fit(ctx, body, name)
            rest = ("the rest of it and " if onward else "") + f"sections {', '.join(later[:12])}"
            head = f"{name}: section {first} of {len(later) + 1}. {unread(name, rest, onward or later[0])}"
            return f"{head}\n\n{_joined(parts)}"
    if onward:
        head += f". {unread(name, 'what follows', onward)}"
    elif not at.strip():
        head += ": the whole document."
    return f"{head}\n\n{_joined(parts)}"


def outline(name: str, e: dict[str, Any], blocks: list[dict[str, Any]], images: int) -> str:
    """The document's map: paragraphs, sections, tables and images."""
    paras = sum(b["kind"] == "para" for b in blocks)
    tables = [b for b in blocks if b["kind"] == "table"]
    marks = e.get("outline") or []
    top = [o for o in marks if "." not in o["section"]]
    head = (f"{MAP_MARK}{name}: Word document, {paras} paragraph{'s' * (paras != 1)}"
            + (f" in {len(top)} sections" if top else "")
            + (f", {len(tables)} table{'s' * (len(tables) != 1)} ("
               + listing([f"{t['id']} {t.get('rows')}x{t.get('cols')}" for t in tables], 200, ", ") + ")" if tables else "")
            + (f", {images} image{'s' * (images != 1)}" if images else "") + ".")
    if not marks:
        return head
    return head + "\nSections: " + contents([(o["section"].count(".") + 1, f"{o['section']} {first_line(o['title'], 50)}")
                                              for o in marks])


__all__ = ["block_text", "outline", "read"]
