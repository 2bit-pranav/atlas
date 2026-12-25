"""Text files (.txt, .md, .csv, .log, .json, code): numbered lines, search, CSV queries, and the map.

Every result is capped, says what it left out, and gives the exact next call: the harness's own
`read` had no cap, and a 3,000-line log came back whole, 70k tokens against a 32k context.
"""

from __future__ import annotations

import csv
import io
import re
from pathlib import Path
from typing import Any

from agent.tools.context import ToolContext
from agent.tools.reading.base import (
    MAP_CHARS,
    MAP_MARK,
    contents,
    copy_hint,
    decode,
    listing,
    size_text,
)
from agent.tools.result import error

#: A longer line is cut, so one minified line cannot take the whole budget.
MAX_LINE = 400
#: `at` for a text file: a line or lines, "40" or "40-80".
LINES = re.compile(r"^\s*(\d+)\s*(?:-\s*(\d*)\s*)?$")


def _line(n: int, text: str) -> str:
    if len(text) > MAX_LINE:
        text = text[:MAX_LINE] + f" [... line cut, {len(text):,} chars]"
    return f"{n:>6}\t{text}"


def _window(ctx: ToolContext, name: str, lines: list[str], start: int, end: int | None) -> str:
    total = len(lines)
    if total == 0:
        return f"{name} is empty."
    start = max(1, start)
    if start > total:
        return f"{name} has {total} lines; line {start} is past the end."
    last = min(end or total, total)
    out, size = [], 0
    for n in range(start, last + 1):
        row = _line(n, lines[n - 1])
        if out and size + len(row) > ctx.budget:
            break
        out.append(row)
        size += len(row) + 1
    shown = start + len(out) - 1
    head = f"{name}: lines {start}-{shown} of {total}"
    if shown < total:
        # Without this the model read the first window and answered "the log has no errors".
        head += (f". {total - shown} more lines are NOT shown; do not conclude something is absent. "
                 f"Next: read_file(path=\"{name}\", at=\"{shown + 1}-{min(total, shown + 200)}\"), or find a "
                 f"line with read_file(path=\"{name}\", search=\"words\")")
    return head + "\n" + "\n".join(out)


def _search(ctx: ToolContext, name: str, lines: list[str], query: str) -> str:
    """Lines holding the most of the query's words (case ignored), in file order. Words, not the
    phrase: "sensor K7 calibration constant" must find "The calibration constant for sensor K7 is"."""
    words = [w for w in query.lower().split() if w]
    if not words:
        return _window(ctx, name, lines, 1, None)
    scored = [(sum(w in line.lower() for w in set(words)), n) for n, line in enumerate(lines, 1)]
    best = max((s for s, _ in scored), default=0)
    if best == 0:
        return f"No line in {name} contains any of: {', '.join(words)}. It has {len(lines)} lines."
    hits = [n for s, n in scored if s == best]
    out, size = [], 0
    for n in hits:
        row = _line(n, lines[n - 1])
        if out and size + len(row) > ctx.budget:
            break
        out.append(row)
        size += len(row) + 1
    match = "all of" if best == len(set(words)) else f"{best} of the {len(set(words))} words"
    head = f"{name}: {len(hits)} line{'s' * (len(hits) != 1)} with {match} \"{query}\""
    if len(out) < len(hits):
        head += f"; showing the first {len(out)}. Add a word to narrow it"
    return head + (f". Read around one with read_file(path=\"{name}\", at=\"N-M\")\n" + "\n".join(out))


def read(ctx: ToolContext, target: Path, at: str = "", search: str = "", sql: str = "") -> Any:
    """`at` is a line or lines; a .csv takes sql, as a table named after the file."""
    start, end = 1, 0
    if at.strip():
        m = LINES.match(at)
        if not m:
            return error(f'at for a text file is a line or lines, e.g. at="40" or at="40-80", not {at.strip()!r}.')
        start, end = int(m[1]), int(m[2] or 0)
    if not target.is_file():
        return ctx.missing(target)
    if sql.strip():
        if target.suffix.lower() != ".csv":
            return error(f"sql works on a .csv; {target.name} is not one. Use search or at.")
        from agent.tools.reading.excel import query_csv

        return query_csv(ctx, target, sql)
    text = decode(target.read_bytes())
    if text is None:
        return error(f"{target.name} is a binary file, not text, and not a type Atlas reads.")
    lines = text.splitlines()
    if search.strip():
        return _search(ctx, target.name, lines, search)
    out = _window(ctx, target.name, lines, start, end or None)
    if target.suffix.lower() == ".csv":
        out += "\n\n" + copy_hint(target.name, "SELECT * FROM {table} WHERE ...")
    return out


def outline(target: Path) -> str:
    """The file's map: lines and size; a CSV's columns; a Markdown file's headings."""
    text = decode(target.read_bytes()) if target.is_file() else None
    if text is None:
        return ""
    name, lines = target.name, text.splitlines()
    if target.suffix.lower() == ".csv" and lines:
        header = next(csv.reader(io.StringIO(lines[0])), [])
        return (f"{MAP_MARK}{name}: CSV, {len(lines) - 1:,} rows, {len(header)} columns: "
                + listing(header, MAP_CHARS, ", ") + ".")
    out = f"{MAP_MARK}{name}: text, {len(lines):,} lines, {size_text(target.stat().st_size)}."
    headings = [(len(ln) - len(ln.lstrip("#")), f"{ln.strip()} (line {n})") for n, ln in enumerate(lines, 1) if re.match(r"#{1,3} \S", ln)]
    return out + ("\nHeadings: " + contents(headings) if target.suffix.lower() == ".md" and headings else "")


__all__ = ["LINES", "outline", "read"]
