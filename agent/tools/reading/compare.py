"""`read_file(path, against=earlier)`: what changed between two versions, content and properties.

Code lines the versions up and quotes both sides of each change; the model never compares them itself.
"""

from __future__ import annotations

import difflib
from datetime import datetime
from pathlib import Path
from typing import Any

from agent.ingest.store import kind_of
from agent.tools.context import ToolContext
from agent.tools.reading.base import decode, rows_only, size_text
from agent.tools.reading.fields import PipelineError, read_blocks
from agent.tools.reading.image import IMAGES
from agent.tools.reading.text import LINES
from agent.tools.result import error

MAX_CHANGES = 40


def compare(ctx: ToolContext, raw: str, earlier: str, at: str = "") -> Any:
    """What changed from `earlier` to `raw`: the content, by code, and the properties."""
    new, old = ctx.scope.place(raw), ctx.scope.place(earlier)
    for t in (new, old):
        if not t.is_file():
            return error(f"no file {t.name} at {ctx.shown(t)}.")
    a, b = properties(old), properties(new)
    props = [f"{k}: {a.get(k, '(none)')} -> {b.get(k, '(none)')}" for k in dict.fromkeys([*a, *b])
             if a.get(k) != b.get(k)]
    if new.suffix.lower() in IMAGES or old.suffix.lower() in IMAGES:
        same = new.read_bytes() == old.read_bytes()
        return (f"{old.name} -> {new.name}: the images are {'identical' if same else 'different files'}.\n"
                + ("Properties that differ:\n" + "\n".join(f"- {p}" for p in props) if props else "Same properties."))
    try:
        found = changes(read_blocks(ctx.store, ctx.chat, old), read_blocks(ctx.store, ctx.chat, new))
    except PipelineError as exc:
        return error(str(exc))
    if not found and not props:
        return f"{old.name} and {new.name} have the same content and properties."
    first, last = 1, len(found)
    if at.strip():
        m = LINES.match(at)
        if not m:
            return error(f'with against, at picks changes by number, e.g. at="41-80", not {at!r}.')
        first, last = max(1, int(m[1])), min(len(found), int(m[2] or len(found)))
    listed = [f"{i}. {f'[{c['where']}] ' if c['where'] else ''}{change_text(c)}"
              for i, c in enumerate(found[first - 1:last][:MAX_CHANGES], first)]
    shown_lines, _cut = ctx.fit(listed)
    end = first + len(shown_lines) - 1
    head = f"Changes from {old.name} to {new.name}: {len(found)} in the content"
    if found and end < len(found):
        head += (f"; showing {first}-{end}, the others are NOT shown. Next: read_file(path=\"{raw}\", "
                 f"against=\"{earlier}\", at=\"{end + 1}-{end + MAX_CHANGES}\")")
    out = head + ".\n" + "\n".join(shown_lines)
    return out + ("\n\nProperties that differ:\n" + "\n".join(f"- {p}" for p in props) if props else "")


def properties(target: Path) -> dict[str, str]:
    """A file's properties, for `against`: size, dates, and what its format records."""
    st = target.stat()
    out = {"size": size_text(st.st_size), "modified on disk": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M")}
    kind, suffix = kind_of(target), target.suffix.lower()
    try:
        if kind == "pdf":
            import pymupdf

            with pymupdf.open(str(target)) as doc:
                out["pages"] = str(doc.page_count)
                out.update({k: str(v) for k, v in (doc.metadata or {}).items()
                            if k in ("title", "author", "creator", "producer", "creationDate", "modDate") and v})
                if doc.is_encrypted:
                    out["encrypted"] = "yes"
        elif kind == "docx":
            from docx import Document

            doc = Document(str(target))
            props = doc.core_properties
            for key in ("title", "author", "last_modified_by", "revision", "created", "modified"):
                if value := getattr(props, key, None):
                    out[key.replace("_", " ")] = str(value)
            out["paragraphs"], out["tables"] = str(len(doc.paragraphs)), str(len(doc.tables))
        elif kind == "xlsx":
            import openpyxl

            book = openpyxl.load_workbook(str(target), read_only=True)
            try:
                p = book.properties
                out.update({k: str(v) for k, v in (("creator", p.creator), ("last modified by", p.lastModifiedBy),
                                                   ("modified", p.modified)) if v})
                out["sheets"] = ", ".join(f"{ws.title} ({ws.max_row} rows x {ws.max_column} cols)" for ws in book.worksheets)
            finally:
                book.close()
        elif suffix in IMAGES:
            from PIL import Image

            with Image.open(target) as img:
                out["dimensions"], out["format"] = f"{img.width}x{img.height}", str(img.format)
                exif = img.getexif()
                out.update({k: str(exif[t]) for k, t in (("taken", 306), ("camera", 272)) if exif.get(t)})
                if 34853 in exif:
                    out["location (GPS)"] = "recorded"
        elif (text := decode(target.read_bytes())) is not None:
            out["lines"] = str(len(text.splitlines()))
    except Exception:  # noqa: BLE001 - a property that cannot be read is left out
        pass
    return out


def _units(blocks: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """`(where, text)`: each paragraph, and each table row on its own."""
    out, where = [], ""
    for b in blocks:
        if b.get("kind") == "heading":
            where = b["text"]
        label = where or (f"page {b['page']}" if b.get("page") else f"line {b['line']}" if b.get("line") else
                          str(b.get("section") or ""))
        lines = rows_only({"text": "", **b}).splitlines() if b.get("kind") in ("table", "rows") else [str(b.get("text") or "")]
        out += [(label, " ".join(ln.split())) for ln in lines if ln.strip()]
    return out


def changes(old: list[dict[str, Any]], new: list[dict[str, Any]]) -> list[dict[str, str]]:
    """What changed, by code: `{"where", "before", "after"}` in document order."""
    a, b = _units(old), _units(new)
    matcher = difflib.SequenceMatcher(a=[t for _, t in a], b=[t for _, t in b], autojunk=False)
    out = []
    for op, i1, i2, j1, j2 in matcher.get_opcodes():
        if op == "equal":
            continue
        olds, news = list(range(i1, i2)), list(range(j1, j2))
        # A run of 3 paragraphs replaced by 1 is one changed paragraph and two removed, not one
        # change: a removed clause was folded into the warranty's edit (2026-11-15). Pair each new
        # paragraph with its most similar old one; what is left was added or removed.
        pairs: list[tuple[int | None, int | None]] = []
        for j in news:
            scored = [(difflib.SequenceMatcher(a=a[i][1], b=b[j][1]).ratio(), i) for i in olds]
            score, best = max(scored) if scored else (0.0, -1)
            if score >= 0.5:
                olds.remove(best)
                pairs.append((best, j))
            else:
                pairs.append((None, j))
        pairs += [(i, None) for i in olds]
        for i, j in sorted(pairs, key=lambda p: (p[0] if p[0] is not None else i1 + (p[1] or 0) - j1, p[1] or -1)):
            where = (b[j][0] if j is not None else a[i][0] if i is not None else "") or ""
            out.append({"where": where, "before": a[i][1] if i is not None else "",
                        "after": b[j][1] if j is not None else ""})
    return out


def change_text(c: dict[str, str]) -> str:
    """A change in code's own words, both versions quoted."""
    before, after = " ".join(c["before"].split())[:200], " ".join(c["after"].split())[:200]
    if not after:
        return f'Removed: "{before}"'
    if not before:
        return f'Added: "{after}"'
    return f'"{before}" became "{after}"'


__all__ = ["MAX_CHANGES", "change_text", "changes", "compare", "properties"]
