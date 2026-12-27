"""`read_file(path, fields=[...])`: the same facts out of many files, one checked question per file.

Asked for a table from many files, the agent retyped values (84-112 s, often wrong). Here code does the
loop: each value must be found in its file's text or it is left out and named, never kept. The table
is saved as a CSV that `create_file` references, so no value is retyped. Every question goes through
`ModelCall` (Stop, the run's limits, the trace).
"""

from __future__ import annotations

import csv
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from agent.ingest.store import PENDING, IngestStore, kind_of
from agent.model.call import ModelCall, ModelCallError
from agent.tools.context import ToolContext
from agent.tools.reading.base import copy_hint, decode
from agent.tools.result import error
from agent.tools.writing.base import _atomic
from agent.tools.writing.create_file import _free

#: Inputs `fields` takes from a folder: documents and plain text.
TEXT_SUFFIXES = {".txt", ".md"}
MAX_FILES = 60
MAX_COLUMNS = 12
#: Per file, what one question shows the model (Gemma's prompt is read at ~2,300 tok/s).
MAX_TEXT = 8000
MAX_CHANGES = 40
WAIT = 60.0

_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
#: A column whose values look like money (a point, a comma, a currency) is added up and saved as numbers.
_MONEY = re.compile(r"^\s*(?:[$€£₹¥]|[A-Z]{3}\s)?\s*-?\d[\d,]*(?:\.\d+)?\s*(?:[A-Z]{3}|%)?\s*$")


class PipelineError(Exception):
    """Why the files could not be worked on; the message is for the model."""


def norm(text: str) -> str:
    """Text compared loosely: letters, digits and points only ("9,123.45" in "Amount due: 9 123.45")."""
    return re.sub(r"[^0-9a-z.]", "", text.lower().replace(",", ""))


def grounded(value: str, text: str) -> bool:
    return bool(norm(value)) and norm(value) in norm(text)


def numbers_grounded(sentence: str, text: str) -> list[str]:
    """The numbers in `sentence` that `text` does not have."""
    have = norm(text)
    return [n for n in _NUMBER.findall(sentence) if norm(n).rstrip(".") not in have]


# ----------------------------------------------------------------- reading --


def read_blocks(store: IngestStore, chat: str, target: Path) -> list[dict[str, Any]]:
    """The file's blocks in order, every page read (OCR included), or PipelineError.
    A text file is one block per line."""
    if not target.is_file():
        raise PipelineError(f"no file {target.name}")
    if kind_of(target) is None:
        text = decode(target.read_bytes())
        if text is None:
            raise PipelineError(f"{target.name} is not a document or a text file")
        return [{"kind": "para", "text": ln, "line": n} for n, ln in enumerate(text.splitlines(), 1) if ln.strip()]
    sha = store.submit(target, chat)
    e = store.wait(sha, lambda e: e["status"] != "queued", WAIT) if sha else None
    if sha is None or e is None:
        raise PipelineError(f"{target.name} is still being read; try again in a moment")
    if e["status"] == "failed":
        raise PipelineError(f"{target.name} could not be read: {e['error']}")
    if e.get("pages"):
        store.want(sha, list(range(1, e["pages"] + 1)))
        e = store.wait(sha, lambda e: not any(s in PENDING for s in e["page_status"]), WAIT) or e
        if any(s in PENDING for s in e["page_status"]):
            raise PipelineError(f"{target.name} is still being read (OCR); try again in a moment")
    return store.blocks(sha)


def _whole(blocks: list[dict[str, Any]]) -> str:
    return "\n\n".join(b["text"] for b in blocks if b.get("text"))


# ------------------------------------------------------------------ fields --


ROW_SYSTEM = ("You copy fields out of one document. For each field give the value exactly as it is written in "
              'the document. If the document does not say, give "". Never invent or compute a value.')


def amount(value: str) -> Decimal | None:
    core = re.sub(r"[^\d.\-]", "", value.replace(",", ""))
    try:
        return Decimal(core) if core else None
    except InvalidOperation:
        return None


def _cell(value: str) -> str:
    return " ".join(value.replace("|", "/").split())


def extract(ask: ModelCall, files: list[tuple[str, list[dict[str, Any]]]], columns: list[str]) -> dict[str, Any]:
    """`{"rows": [[file, values...]], "flagged": [...]}`."""
    schema = {"type": "object", "additionalProperties": False, "required": columns,
              "properties": {c: {"type": "string", "maxLength": 200} for c in columns}}
    rows, flagged = [], []
    for name, blocks in files:
        text = _whole(blocks)
        if len(text) > MAX_TEXT:
            flagged.append(f"{name}: only its first {MAX_TEXT:,} characters were read")
        text = text[:MAX_TEXT]
        answer = ask.ask(f"Document {name}:\n{text}\n\nFields: {', '.join(columns)}", schema,
                         system=ROW_SYSTEM, name="row", max_tokens=400, temperature=0.1)
        values = []
        for c in columns:
            v = _cell(str((answer or {}).get(c) or "")) if isinstance(answer, dict) else ""
            if v and not grounded(v, text):
                flagged.append(f"{name}: {c} \"{v}\" is not in the file, left empty")
                v = ""
            elif not v:
                flagged.append(f"{name}: no {c} found")
            values.append(v)
        rows.append([name, *values])
    return {"rows": rows, "flagged": flagged}


def read_fields(ctx: ToolContext, raw: str, fields: list[str]) -> Any:
    """The same facts out of each file, one checked question per file, saved as a CSV."""
    columns = [" ".join(str(c).split()) for c in fields if str(c).strip()][:MAX_COLUMNS]
    if not columns:
        return error('give the facts to copy, e.g. fields=["vendor", "amount due"]. To combine workbooks '
                       'instead: run_skill(skill="xlsx", script="combine_xlsx.py", args=["combined.xlsx", ...]).')
    if ctx.ask is None:
        return error("fields cannot be read here.")
    p = Path(raw.replace("\\", "/"))
    if any(ch in p.name for ch in "*?"):
        if any(ch in str(p.parent) for ch in "*?"):
            return error("a pattern goes in the file name only, e.g. invoices/*.pdf.")
        found = sorted(f for f in ctx.scope.place(str(p.parent)).glob(p.name) if f.is_file())
    elif (folder := ctx.scope.place(raw)).is_dir():
        found = sorted(folder.iterdir())
    else:
        found = [ctx.scope.place(raw)]
    if len(found) > 1:
        found = [f for f in found if f.is_file() and not f.name.startswith(".")
                 and (kind_of(f) in ("pdf", "docx") or f.suffix.lower() in TEXT_SUFFIXES)]
    if not found:
        return error(f"no PDF, Word or text files in {raw}.")
    if len(found) > MAX_FILES:
        return error(f"{len(found)} files; at most {MAX_FILES} at once.")
    try:
        made = extract(ctx.ask, [(f.name, read_blocks(ctx.store, ctx.chat, f)) for f in found], columns)
    except (PipelineError, ModelCallError) as exc:
        return error(str(exc))
    rows = made["rows"]
    money = [_money([row[i + 1] for row in rows]) for i in range(len(columns))]
    totals = {c: sum((amount(row[i + 1]) or Decimal(0) for row in rows if row[i + 1]), Decimal(0))
              for i, c in enumerate(columns) if money[i]}

    def build(tmp: Path) -> dict[str, Any]:
        with tmp.open("w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(["file", *columns])
            # Money as numbers, so a reference's SUM() adds them; the rest as written.
            w.writerows([row[0], *(str(amount(v)) if money[i] and v else v for i, v in enumerate(row[1:]))] for row in rows)
        return {}

    target = _free((ctx.scope.place_new or ctx.scope.place)(fields_output(raw)), ctx.drafts)
    try:
        _atomic(target, build, lambda p: None)
    except OSError as exc:
        return error(f"could not save the table: {exc}")
    if ctx.drafts is not None:
        ctx.drafts.add(target)
    table, cut = ctx.fit(["file | " + " | ".join(columns)] + [" | ".join(row) for row in rows])
    lines = [f"Read {len(rows)} file{'s' * (len(rows) != 1)} for {', '.join(columns)}; every value was checked "
             f"against its file. Saved as {ctx.shown(target)}"
             + (f"; showing {len(table) - 1} of {len(rows)} rows (the rest are in the file)" if cut else "") + ".",
             "", *table]
    if totals:
        lines += ["", "Totals added by code: " + "; ".join(f"{c} {v:,.2f}" for c, v in totals.items())
                  + ". Give the user exactly these figures."]
    if made["flagged"]:
        lines += ["", "Left empty, because the file has no such value (tell the user):", *(f"- {f}" for f in made["flagged"][:30])]
    stem = Path(target.name).stem
    lines += ["", copy_hint(target.name, f"SELECT * FROM {stem}")]
    return "\n".join(lines)


def fields_output(raw: str) -> str:
    """The CSV `fields` saves, named after what it read: invoices/ -> invoices_fields.csv."""
    p = Path(raw.replace("\\", "/").rstrip("/"))
    if any(ch in p.name for ch in "*?"):
        p = p.parent
    stem = re.sub(r"[^\w-]+", "_", p.stem).strip("_") or "fields"
    return f"{stem}_fields.csv"


def _money(values: list[str]) -> bool:
    filled = [v for v in values if v]
    return bool(filled) and all(_MONEY.match(v) for v in filled) and any(re.search(r"[.,$€£₹¥]|[A-Z]{3}", v) for v in filled)


__all__ = ["MAX_COLUMNS", "MAX_FILES", "TEXT_SUFFIXES", "PipelineError", "amount", "extract", "fields_output",
           "grounded", "numbers_grounded", "read_blocks", "read_fields"]
