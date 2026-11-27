"""`read_file`: one reader for every file, routed by its type, with the file's map.

Five readers (read_text, read_image, read_pdf, read_docx, read_xlsx) were near-twins a
2B model had to choose between; it read PDFs with the text reader and gave a Word
reader's arguments to the wrong tool. One tool now routes by extension to them (they
stay, unregistered: reading.py, doc_reading.py) and translates `at` into each one's way
of naming a part.

Every result tells the model what the read found and what it did not:

1. **the map**: what the file is and how it is laid out (pages, sections, tables,
   sheets with their columns, lines), built by code from what the parser stored, with
   no model call. Shown on a file's first read in a turn; kept when an old result is
   trimmed (runtime/context.py). "Summarised page 1 of 16" (2026-11-12) came from not
   knowing there were 16;
2. what this read showed, 3. what it did not, 4. the exact call that reads more (the
   readers' own head and foot lines).

`fields` and `against` read across files: the same facts out of many files, saved as a
CSV that `create_file` references so no value is ever retyped, and what changed between
two versions, content and properties. Both are code; only `fields` asks the model, one
checked question per file (pipelines.py).
"""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from strands import tool

from agent.ingest.store import PENDING, Store, kind_of
from agent.runtime.model_call import ModelCall, ModelCallError
from agent.tools.doc_reading import _cells, _fit, _span, doc_read_tools
from agent.tools.documents.base import _atomic
from agent.tools.documents.tool import _free
from agent.tools.pipelines import (
    MAX_CHANGES,
    MAX_COLUMNS,
    MAX_FILES,
    TEXT_SUFFIXES,
    PipelineError,
    amount,
    change_text,
    changes,
    extract,
    read_blocks,
)
from agent.tools.reading import IMAGES, _decode, copy_hint, read_tools

#: Which reader takes which file; anything else is read as text.
ROUTE = {".pdf": "read_pdf", ".docx": "read_docx", ".xlsx": "read_xlsx", ".xlsm": "read_xlsx",
         **{suffix: "read_image" for suffix in IMAGES}}
#: Every map starts with this; the trimmer keeps a map when it stubs the result around it.
MAP_MARK = "Map of "
#: About 300 tokens: a contract with 200 headings must not fill the window on every read.
MAP_CHARS = 1200
#: A column whose values look like money (a point, a comma, a currency) is added up and saved as numbers.
_MONEY = re.compile(r"^\s*(?:[$€£₹¥]|[A-Z]{3}\s)?\s*-?\d[\d,]*(?:\.\d+)?\s*(?:[A-Z]{3}|%)?\s*$")
_LINES = re.compile(r"^\s*(\d+)\s*(?:-\s*(\d*)\s*)?$")


def _failed(message: str) -> dict[str, Any]:
    return {"status": "error", "content": [{"text": f"Error: {message}"}]}


def _size(n: int) -> str:
    return f"{n:,} bytes" if n < 1024 else f"{n / 1024:,.0f} KB" if n < 1024 * 1024 else f"{n / 1024 / 1024:,.1f} MB"


def _listing(items: list[str], budget: int, sep: str = " · ") -> str:
    """As many items as fit in `budget` characters, then how many are left out."""
    out, used = [], 0
    for i, item in enumerate(items):
        if out and used + len(item) + len(sep) > budget:
            return sep.join(out) + f"{sep}... and {len(items) - i} more"
        out.append(item)
        used += len(item) + len(sep)
    return sep.join(out)


def _first_line(text: str, width: int = 60) -> str:
    line = next((ln.strip() for ln in str(text).splitlines() if ln.strip()), "")
    return line if len(line) <= width else line[:width - 3].rstrip() + "..."


# --------------------------------------------------------------------- map --


def file_map(target: Path, store: Store) -> str:
    """What the file is and how it is laid out, from what the parser stored; "" when unknown."""
    name, kind = target.name, kind_of(target)
    if kind is not None:
        e = store.entry(store.identify(target))
        if e is None or e["status"] not in ("partial", "ready"):
            return ""
        blocks = store.blocks(e["sha"])
        images = sum(b["kind"] == "image" for b in blocks)
        if kind == "pdf":
            return _pdf_map(name, e, blocks, images)
        if kind == "docx":
            return _docx_map(name, e, blocks, images)
        return _xlsx_map(name, e, blocks)
    if target.suffix.lower() in IMAGES:
        try:
            from PIL import Image

            with Image.open(target) as img:
                return f"{MAP_MARK}{name}: image, {img.width}x{img.height} {img.format}, {_size(target.stat().st_size)}."
        except Exception:  # noqa: BLE001 - the reader says what is wrong with it
            return ""
    text = _decode(target.read_bytes()) if target.is_file() else None
    if text is None:
        return ""
    lines = text.splitlines()
    if target.suffix.lower() == ".csv" and lines:
        header = next(csv.reader(io.StringIO(lines[0])), [])
        return (f"{MAP_MARK}{name}: CSV, {len(lines) - 1:,} rows, {len(header)} columns: "
                + _listing(header, MAP_CHARS, ", ") + ".")
    out = f"{MAP_MARK}{name}: text, {len(lines):,} lines, {_size(target.stat().st_size)}."
    headings = [f"{ln.strip()} (line {n})" for n, ln in enumerate(lines, 1) if re.match(r"#{1,3} \S", ln)]
    return out + ("\nHeadings: " + _listing(headings, MAP_CHARS) if target.suffix.lower() == ".md" and headings else "")


def _pdf_map(name: str, e: dict[str, Any], blocks: list[dict[str, Any]], images: int) -> str:
    status = e.get("page_status") or []
    ocr = sum(s == "ocr" for s in status)
    pending = [i + 1 for i, s in enumerate(status) if s in PENDING]
    head = (f"{MAP_MARK}{name}: PDF, {e['pages']} page{'s' * (e['pages'] != 1)}"
            + (f", {ocr} scanned (read by OCR)" if ocr else "")
            + (f", pages {_span(pending)} still being read" if pending else "")
            + (f", {images} image{'s' * (images != 1)}" if images else "") + ".")
    outline = [o for o in e.get("outline") or [] if o.get("level", 1) <= 2]
    if outline:
        return head + "\nOutline: " + _listing([f"{o['title']} (p{o['page']})" for o in outline], MAP_CHARS)
    first: dict[int, str] = {}
    for b in blocks:
        if b["kind"] == "para" and b.get("page") not in first and b.get("text"):
            first[b["page"]] = _first_line(b["text"])
    if e["pages"] <= 1:
        return head
    return head + "\nPages: " + _listing([f"p{p} {t}" for p, t in sorted(first.items())], MAP_CHARS)


def _docx_map(name: str, e: dict[str, Any], blocks: list[dict[str, Any]], images: int) -> str:
    paras = sum(b["kind"] == "para" for b in blocks)
    tables = [b for b in blocks if b["kind"] == "table"]
    outline = e.get("outline") or []
    top = [o for o in outline if "." not in o["section"]]
    head = (f"{MAP_MARK}{name}: Word document, {paras} paragraph{'s' * (paras != 1)}"
            + (f" in {len(top)} sections" if top else "")
            + (f", {len(tables)} table{'s' * (len(tables) != 1)} ("
               + _listing([f"{t['id']} {t.get('rows')}x{t.get('cols')}" for t in tables], 200, ", ") + ")" if tables else "")
            + (f", {images} image{'s' * (images != 1)}" if images else "") + ".")
    if not outline:
        return head
    return head + "\nSections: " + _listing([f"{o['section']} {_first_line(o['title'], 50)}" for o in outline], MAP_CHARS)


def _xlsx_map(name: str, e: dict[str, Any], blocks: list[dict[str, Any]]) -> str:
    sheets = (e.get("info") or {}).get("sheets") or []
    header: dict[str, str] = {}
    for b in blocks:
        if b["kind"] == "rows" and b.get("section") not in header:
            header[b["section"]] = _first_line(b["text"], 160)
    items = [f"{s['name']} ({s['rows']} rows x {s['cols']} cols" + (f": {header[s['name']]}" if header.get(s["name"]) else "")
             + ")" for s in sheets]
    return f"{MAP_MARK}{name}: workbook, {len(sheets)} sheet{'s' * (len(sheets) != 1)}: " + _listing(items, MAP_CHARS, "; ")


# -------------------------------------------------------------- properties --


def properties(target: Path) -> dict[str, str]:
    """A file's properties, for `against`: size, dates, and what its format records."""
    st = target.stat()
    out = {"size": _size(st.st_size), "modified on disk": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M")}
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
        elif (text := _decode(target.read_bytes())) is not None:
            out["lines"] = str(len(text.splitlines()))
    except Exception:  # noqa: BLE001 - a property that cannot be read is left out
        pass
    return out


# ------------------------------------------------------------------ fields --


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


# -------------------------------------------------------------------- tool --


def read_file_tool(store: Store, chat: str, resolve: Callable[[str], Path], shown: Callable[[Path], str],
                   workspace: Path, vision: bool, ask: ModelCall | None = None,
                   on_taint: Callable[[], None] | None = None, place_new: Callable[[str], Path] | None = None,
                   drafts: set[Path] | None = None) -> Any:
    """`read_file` for one chat. `resolve` places a path as every file tool does (`Scope.place`)."""
    readers = {t.tool_name: t for t in (*read_tools(resolve, shown, vision, workspace),
                                        *doc_read_tools(store, chat, resolve, workspace, on_taint))}
    mapped: set[tuple[str, float]] = set()   # files whose map this turn has shown

    def _map_once(target: Path) -> str:
        try:
            key = (str(target.resolve()), target.stat().st_mtime)
        except OSError:
            return ""
        if key in mapped:
            return ""
        text = file_map(target, store)
        if text:
            mapped.add(key)
        return text

    def _part(reader: str, at: str) -> dict[str, Any] | str:
        """`at` in the reader's own terms, or why it does not fit."""
        if reader == "read_pdf":
            return {"pages": at}
        if reader == "read_docx":
            return {"section": at}
        if reader == "read_xlsx":
            return {"range": at} if "!" in at or _cells(at) else {"sheet": at}
        if reader == "read_image":
            return {}
        m = _LINES.match(at)
        if not m:
            return f'at for a text file is a line or lines, e.g. at="40" or at="40-80", not {at!r}.'
        return {"start_line": int(m[1]), "end_line": int(m[2] or 0)}

    def _fields(raw: str, fields: list[str]) -> Any:
        columns = [" ".join(str(c).split()) for c in fields if str(c).strip()][:MAX_COLUMNS]
        if not columns:
            return _failed('give the facts to copy, e.g. fields=["vendor", "amount due"]. To combine workbooks '
                           'instead: run_skill(skill="xlsx", script="combine_xlsx.py", args=["combined.xlsx", ...]).')
        if ask is None:
            return _failed("fields cannot be read here.")
        p = Path(raw.replace("\\", "/"))
        if any(ch in p.name for ch in "*?"):
            if any(ch in str(p.parent) for ch in "*?"):
                return _failed("a pattern goes in the file name only, e.g. invoices/*.pdf.")
            found = sorted(f for f in resolve(str(p.parent)).glob(p.name) if f.is_file())
        elif (folder := resolve(raw)).is_dir():
            found = sorted(folder.iterdir())
        else:
            found = [resolve(raw)]
        if len(found) > 1:
            found = [f for f in found if f.is_file() and not f.name.startswith(".")
                     and (kind_of(f) in ("pdf", "docx") or f.suffix.lower() in TEXT_SUFFIXES)]
        if not found:
            return _failed(f"no PDF, Word or text files in {raw}.")
        if len(found) > MAX_FILES:
            return _failed(f"{len(found)} files; at most {MAX_FILES} at once.")
        try:
            made = extract(ask, [(f.name, read_blocks(store, chat, f)) for f in found], columns)
        except (PipelineError, ModelCallError) as exc:
            return _failed(str(exc))
        rows = made["rows"]
        money = [_money([r[i + 1] for r in rows]) for i in range(len(columns))]
        totals = {c: sum((amount(r[i + 1]) or Decimal(0) for r in rows if r[i + 1]), Decimal(0))
                  for i, c in enumerate(columns) if money[i]}

        def build(tmp: Path) -> dict[str, Any]:
            with tmp.open("w", encoding="utf-8", newline="") as f:
                w = csv.writer(f)
                w.writerow(["file", *columns])
                # Money as numbers, so a reference's SUM() adds them; the rest as written.
                w.writerows([r[0], *(str(amount(v)) if money[i] and v else v for i, v in enumerate(r[1:]))] for r in rows)
            return {}

        target = _free((place_new or resolve)(fields_output(raw)), drafts)
        try:
            _atomic(target, build, lambda p: None)
        except OSError as exc:
            return _failed(f"could not save the table: {exc}")
        if drafts is not None:
            drafts.add(target)
        table, cut = _fit(["file | " + " | ".join(columns)] + [" | ".join(r) for r in rows])
        lines = [f"Read {len(rows)} file{'s' * (len(rows) != 1)} for {', '.join(columns)}; every value was checked "
                 f"against its file. Saved as {shown(target)}"
                 + (f"; showing {len(table) - 1} of {len(rows)} rows (the rest are in the file)" if cut else "") + ".",
                 "", *table]
        if totals:
            lines += ["", "Totals added by code: " + "; ".join(f"{c} {v:,.2f}" for c, v in totals.items())
                      + ". Give the user exactly these figures."]
        if made["flagged"]:
            lines += ["", "Not found (tell the user):", *(f"- {f}" for f in made["flagged"][:30])]
        stem = Path(target.name).stem
        lines += ["", copy_hint(target.name, f"SELECT * FROM {stem}")]
        return "\n".join(lines)

    def _against(raw: str, earlier: str, at: str) -> Any:
        new, old = resolve(raw), resolve(earlier)
        for t in (new, old):
            if not t.is_file():
                return _failed(f"no file {t.name} at {shown(t)}.")
        a, b = properties(old), properties(new)
        props = [f"{k}: {a.get(k, '(none)')} -> {b.get(k, '(none)')}" for k in dict.fromkeys([*a, *b])
                 if a.get(k) != b.get(k)]
        if new.suffix.lower() in IMAGES or old.suffix.lower() in IMAGES:
            same = new.read_bytes() == old.read_bytes()
            return (f"{old.name} -> {new.name}: the images are {'identical' if same else 'different files'}.\n"
                    + ("Properties that differ:\n" + "\n".join(f"- {p}" for p in props) if props else "Same properties."))
        try:
            found = changes(read_blocks(store, chat, old), read_blocks(store, chat, new))
        except PipelineError as exc:
            return _failed(str(exc))
        if not found and not props:
            return f"{old.name} and {new.name} have the same content and properties."
        first, last = 1, len(found)
        if at.strip():
            m = _LINES.match(at)
            if not m:
                return _failed(f'with against, at picks changes by number, e.g. at="41-80", not {at!r}.')
            first, last = max(1, int(m[1])), min(len(found), int(m[2] or len(found)))
        listed = [f"{i}. {f'[{c['where']}] ' if c['where'] else ''}{change_text(c)}"
                  for i, c in enumerate(found[first - 1:last][:MAX_CHANGES], first)]
        shown_lines, _cut = _fit(listed)
        end = first + len(shown_lines) - 1
        head = f"Changes from {old.name} to {new.name}: {len(found)} in the content"
        if found and end < len(found):
            head += (f"; showing {first}-{end}, the others are NOT shown. Next: read_file(path=\"{raw}\", "
                     f"against=\"{earlier}\", at=\"{end + 1}-{end + MAX_CHANGES}\")")
        out = head + ".\n" + "\n".join(shown_lines)
        return out + ("\n\nProperties that differ:\n" + "\n".join(f"- {p}" for p in props) if props else "")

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
            return _fields(path, fields)
        if against.strip():
            return _against(path, against, at)
        link = path.strip().lower().startswith(("http://", "https://"))
        target: Path | None = None if link else resolve(path)
        reader = "read_pdf" if target is None else ROUTE.get(target.suffix.lower(), "read_text")
        kw: dict[str, Any] = {"path": path}
        if at.strip():
            part = _part(reader, at.strip())
            if isinstance(part, str):
                return _failed(part)
            kw.update(part)
        if search.strip():
            if reader == "read_image":
                return _failed("an image cannot be searched; read it without search.")
            kw["search"] = search
        if sql.strip():
            if reader not in ("read_xlsx", "read_text"):
                return _failed("sql works on an Excel workbook or a CSV; use search or at here.")
            kw["sql"] = sql
        result = readers[reader](**kw)
        if isinstance(result, dict) and result.get("status") == "error":
            return result
        if link:   # read_pdf saved the download; its head names it
            saved = workspace / str(result).split(":", 1)[0]
            target = saved if saved.is_file() else None
        the_map = _map_once(target) if target is not None else ""
        if not the_map:
            return result
        if isinstance(result, dict):   # an image: the map before the picture
            return {**result, "content": [{"text": the_map}, *result.get("content", [])]}
        return f"{the_map}\n\n{result}"

    return read_file


__all__ = ["MAP_MARK", "ROUTE", "fields_output", "file_map", "properties", "read_file_tool"]
