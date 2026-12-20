"""Word documents: sections, search, and the map. Read from the ingest store, never parsed here."""

from __future__ import annotations

from typing import Any

from agent.tools.context import ToolContext
from agent.tools.reading.base import MAP_CHARS, MAP_MARK, first_line, listing, open_document
from agent.tools.result import error
from agent.tools.writing.references import TABLE_HINT


def block_text(b: dict[str, Any], name: str = "the document.docx") -> str:
    if b["kind"] == "heading":
        # The number goes in the mark, not before the title: copied into a new document,
        # "# 3 Expenses" kept its old number after the sections were reordered.
        number = f", section {b['section']}" if b["section"] else ""
        return f"{'#' * min(6, b.get('level') or 1)} {b['text']} [{b['id']}{number}]"
    if b["kind"] == "table":
        # Rows numbered, so a cell's id is read off, not worked out.
        lines = [ln for i, ln in enumerate(b["text"].splitlines()) if i != 1]   # drop |---|
        rows = "\n".join(f"r{n}: {ln.strip().strip('|').strip()}" for n, ln in enumerate(lines, 1))
        # Retyped from these lines a table lost rows; the reference copies it exactly.
        return (f"[{b['id']}: table, {b.get('rows')} rows x {b.get('cols')} cols. A cell is "
                f"{b['id']}.rROW.cCOL, columns counted from the left: c1, c2, ...]\n{rows}\n"
                f"{TABLE_HINT}, put {{{{{name}#{b['id']}}}}} on its own line in "
                "create_file; never retype it.]")
    if b["kind"] == "image":
        return b["text"]
    return f"[{b['id']}] {b['text']}"


def read(ctx: ToolContext, path: str, at: str = "", search: str = "") -> Any:
    """`at` is a section number from the outline, e.g. "3" or "3.2". A long document read
    without one shows its first section."""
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
        parts, cut = ctx.fit([block_text(b, name) for b in hits])
        return (f"{name}: {len(hits)} blocks match \"{search}\", best first"
                + (f", showing {len(parts)}" if cut else "") + ".\n\n" + "\n\n".join(parts))
    if at.strip():
        s = at.strip().rstrip(".")
        chosen = [b for b in blocks if (b["section"] or "") == s or (b["section"] or "").startswith(s + ".")]
        if not chosen:
            known = ", ".join(o["section"] for o in marks) or "none (no headings)"
            return error(f"no section {s!r} in {name}. Sections: {known}.")
        head = f"{name}: section {s}"
    else:
        chosen, head = blocks, f"{name}"
    parts, cut = ctx.fit([block_text(b, name) for b in chosen])
    if cut and not at.strip() and marks:
        first = marks[0]["section"].split(".")[0]
        body = [b for b in blocks if (b["section"] or "") in ("", first) or (b["section"] or "").startswith(first + ".")]
        parts, _ = ctx.fit([block_text(b, name) for b in body])
        later = [o["section"] for o in marks if "." not in o["section"] and o["section"] != first]
        return (f"{name}: section {first} of {len(later) + 1}; the others are NOT shown"
                + (f" (sections {', '.join(later[:12])})" if later else "") + ". Read one with "
                f"read_file(path=\"{name}\", at=\"2\"), or find something with "
                f"read_file(path=\"{name}\", search=\"words\").\n\n" + "\n\n".join(parts))
    if cut:
        head += (f": the first {len(parts)} of {len(chosen)} blocks; the rest are NOT shown. Find something "
                 f"with read_file(path=\"{name}\", search=\"words\")")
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
    return head + "\nSections: " + listing([f"{o['section']} {first_line(o['title'], 50)}" for o in marks], MAP_CHARS)


__all__ = ["block_text", "outline", "read"]
