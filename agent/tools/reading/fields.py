"""Reading done by code across a whole file or many files: `read_file`'s `fields` and `against`.

The agent was slow and often wrong at two shapes of task (2026-11-12): a table from
many files (it retyped values, 84-112 s) and a comparison of two versions. Here code
does the loop and the model never retypes:

- `extract`: one question per file ("these fields, copied as written"), each value
  checked against that file's text. The prototype: 48/48 fields, 11 s.
- `changes`: code lines the versions up and finds what changed, quoting both sides.

A value that fails its check is left out and named, never kept. Every question goes
through `ModelCall` (Stop, the run's limits, the trace). Documents are read through the
ingest store, as the readers read them. A summary is no longer a pipeline of its own:
every read starts with the file's map (read_file.py), so the model sees every section
it has to cover.
"""

from __future__ import annotations

import difflib
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from agent.ingest.store import PENDING, IngestStore, kind_of
from agent.model.call import ModelCall

#: Inputs `fields` takes from a folder: documents and plain text.
TEXT_SUFFIXES = {".txt", ".md"}
MAX_FILES = 60
MAX_COLUMNS = 12
#: Per file, what one question shows the model (Gemma's prompt is read at ~2,300 tok/s).
MAX_TEXT = 8000
MAX_CHANGES = 40
WAIT = 60.0

_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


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
        from agent.tools.reading.text import _decode

        text = _decode(target.read_bytes())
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


# ----------------------------------------------------------------- changes --


def _units(blocks: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """`(where, text)`: each paragraph, and each table row on its own."""
    out, where = [], ""
    for b in blocks:
        if b.get("kind") == "heading":
            where = b["text"]
        label = where or (f"page {b['page']}" if b.get("page") else f"line {b['line']}" if b.get("line") else
                          str(b.get("section") or ""))
        lines = str(b.get("text") or "").splitlines() if b.get("kind") in ("table", "rows") else [str(b.get("text") or "")]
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


__all__ = ["MAX_CHANGES", "MAX_COLUMNS", "MAX_FILES", "TEXT_SUFFIXES", "PipelineError", "amount", "change_text",
           "changes", "extract", "grounded", "numbers_grounded", "read_blocks"]
