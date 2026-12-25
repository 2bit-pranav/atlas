"""Word documents: sections, search, and the map. Read from the ingest store, never parsed here."""

from __future__ import annotations

import re
from typing import Any

from agent.tools.context import ToolContext
from agent.tools.reading.base import MAP_MARK, contents, first_line, listing, open_document
from agent.tools.result import error
from agent.tools.writing.references import TABLE_HINT

#: A place in the document as this reader prints it: "b157", "t1", "t1.r298". The ids count the file's
#: own paragraphs, tables and rows (agent/ingest/parse.py), so a tool that writes can take the same ones.
PLACE = re.compile(r"\[?([bt])(\d+)(?:\.r(\d+))?", re.I)


def _rows(b: dict[str, Any]) -> list[str]:
    """A table's rows, header first: row n is `_rows(b)[n - 1]`."""
    lines = [ln for i, ln in enumerate(b["text"].split("\n")) if i != 1]   # drop |---|
    return [f"r{n}: {ln.strip().strip('|').strip()}" for n, ln in enumerate(lines, 1)]


def block_text(b: dict[str, Any], name: str = "the document.docx", only: list[int] | None = None) -> str:
    """A block as the model sees it; of a table, `only` these rows, under its header."""
    if b["kind"] == "heading":
        # The number goes in the mark, not before the title: copied into a new document,
        # "# 3 Expenses" kept its old number after the sections were reordered.
        number = f", section {b['section']}" if b["section"] else ""
        return f"{'#' * min(6, b.get('level') or 1)} {b['text']} [{b['id']}{number}]"
    if b["kind"] == "table":
        # Rows numbered, so a cell's id is read off, not worked out.
        rows, part = _rows(b), ""
        if only is not None:
            part = f"; {len(only)} of its rows shown here, the rest are NOT"
            rows = [rows[n - 1] for n in sorted({1, *only})]
        # Retyped from these lines a table lost rows; the reference copies it exactly.
        return (f"[{b['id']}: table, {b.get('rows')} rows x {b.get('cols')} cols{part}. A cell is "
                f"{b['id']}.rROW.cCOL, columns counted from the left: c1, c2, ...]\n" + "\n".join(rows)
                + f"\n{TABLE_HINT}, put {{{{{name}#{b['id']}}}}} on its own line in "
                "create_file; never retype it.]")
    if b["kind"] == "image":
        return b["text"]
    return f"[{b['id']}] {b['text']}"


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
            text = text[:room] + f" [... cut: {len(text) - room:,} more characters of {b['id']} are NOT shown]"
            if len(rows) > 1:
                return [text], f"{b['id']}.r{row + 1}"
        out.append(text)
        room -= len(text) + 2
        row = 1
    return out, ""


def _fit_hits(ctx: ToolContext, hits: list[dict[str, Any]], name: str, search: str) -> list[str]:
    """The search's blocks that fit; of a table that does not, the rows holding most of the words."""
    words = set(re.findall(r"\w+", search.lower()))
    out: list[str] = []
    room = ctx.budget
    for b in hits:
        text = block_text(b, name)
        if len(text) > room and b["kind"] == "table":
            held = {n: len(words & set(re.findall(r"\w+", ln.split(": ", 1)[1].lower())))
                    for n, ln in enumerate(_rows(b), 1) if n > 1}
            fits = _some_rows(b, name, sorted((n for n in held if held[n]), key=lambda n: -held[n]), room)
            text = block_text(b, name, fits) if fits else text
        if len(text) > room:
            if out:
                break
            text = text[:room] + " [... cut]"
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
        return (f"{name}: {len(hits)} blocks match \"{search}\", best first"
                + (f", showing {len(parts)}" if len(parts) < len(hits) else "") + ".\n\n" + "\n\n".join(parts))
    find = f"find something with read_file(path=\"{name}\", search=\"words\")"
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
            return error(f"no {at.strip()} in {name}; {find}.")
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
            head = (f"{name}: {'the start of ' * bool(onward)}section {first} of {len(later) + 1}; the others are NOT "
                    f"shown (sections {', '.join(later[:12])}; open one with at=\"{later[0]}\")")
            return (f"{head}. Read on with read_file(path=\"{name}\", at=\"{onward or later[0]}\"), or {find}.\n\n"
                    + "\n\n".join(parts))
    if onward:
        head += (f"; it goes on, and the rest is NOT shown. Read on with read_file(path=\"{name}\", at=\"{onward}\"), "
                 f"or {find}")
    return head + "\n\n" + "\n\n".join(parts)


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
