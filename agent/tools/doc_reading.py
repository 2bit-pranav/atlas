"""The PDF, Word and Excel readers behind `read_file`: fetch from the ingest store, never parse.

The file was parsed at upload (agent/ingest/). These tools find its entry,
wait briefly for pages still in progress, and print blocks: capped by the read budget (reading.budget()), at least 1,500
tokens, with a header saying what is shown of how much and a footer giving the
exact next call. `search` finds blocks by their words (FTS5), not the phrase.
A file not ingested yet (found in an allowed folder, saved by a script) is
submitted and waited for; the tool policy has checked access before this runs.

The baseline (decisions.md, 2026-11-03) is why each piece is here: the
model answered "not in the document" after reading pages 1-2 of 40, searched
with a whole phrase, and invented a path when the reader was a shell command.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from strands import tool

from agent.ingest.store import PENDING, Store, kind_of
from agent.tools.documents.references import TABLE_HINT
from agent.tools.reading import budget, copy_hint

#: A document this short is shown whole when no pages/section is asked for.
SHORT_PAGES = 5
#: How long a read waits: for the text pass, and for pages being OCR'd.
WAIT_TEXT = 30.0
WAIT_PAGES = 15.0
#: A search covers every page, so it waits longer for OCR to finish. Returning at
#: once, the model searched a 12-page scan 3 s after upload, found nothing, and gave up.
WAIT_SEARCH = 30.0
#: Rows shown when a sheet is read without a range.
SHEET_ROWS = 30
#: Only reads: DuckDB would run DDL and writes, and a read tool must never write.
FORBIDDEN = re.compile(r"\b(insert|update|delete|drop|create|alter|attach|detach|copy|install|load|"
                       r"export|import|call|pragma|set|reset|merge|truncate|checkpoint|vacuum)\b", re.I)


def _failed(message: str) -> dict[str, Any]:
    return {"status": "error", "content": [{"text": f"Error: {message}"}]}


def parse_pages(spec: str, total: int) -> list[int]:
    """`1-3,7` -> [1, 2, 3, 7], within the document; `all` is every page."""
    if spec.strip().lower() in ("all", "*"):
        return list(range(1, total + 1))
    out: set[int] = set()
    for part in spec.replace(" ", "").split(","):
        a, _, b = part.partition("-")
        try:
            lo, hi = int(a), int(b or a)
        except ValueError:
            continue
        out.update(range(max(1, lo), min(hi, total) + 1))
    return sorted(out)


def _span(pages: list[int]) -> str:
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


def _fit(parts: list[str]) -> tuple[list[str], bool]:
    """As many parts as fit in the budget; a first part longer than it is cut."""
    out, size = [], 0
    for part in parts:
        if out and size + len(part) > budget():
            return out, True
        if not out and len(part) > budget():
            return [part[:budget()] + " [... cut]"], True
        out.append(part)
        size += len(part) + 2
    return out, False


def doc_read_tools(store: Store, chat: str, resolve: Callable[[str], Path], workspace: Path,
                   on_taint: Callable[[], None] | None = None) -> list[Any]:
    """The three tools, for one chat."""

    def _open(path: str, kind: str) -> tuple[Path, dict[str, Any]] | dict[str, Any]:
        """The file's ready entry, or an error result."""
        if not path.strip():
            # The model searched without naming the file; with one such file there is no doubt.
            only = [p for p in workspace.glob("*") if p.is_file() and kind_of(p) == kind]
            if len(only) != 1:
                return _failed(f"say which file: path is empty and the workspace has {len(only)} .{kind} files.")
            path = only[0].name
        if kind == "pdf" and path.lower().startswith(("http://", "https://")):
            from skills._shared import LinkError, save_link

            try:
                target, _ = save_link(path, ".pdf", b"%PDF", "PDF", workspace)
            except LinkError as exc:
                return _failed(str(exc))
            if on_taint is not None:
                on_taint()  # a web document can carry instructions, like a web page
        elif "://" in path:
            # file:// would bypass the access check, which reads paths, not links.
            return _failed("give the file's path, not a link (only http(s) links are downloaded)")
        else:
            target = resolve(path)
        actual = kind_of(target)
        if actual != kind:
            return _failed(f"{target.name} is not a .{kind} file.")
        if not target.is_file():
            names = sorted(p.name for p in workspace.glob("*") if p.is_file() and not p.name.startswith("."))
            return _failed(f"no file {target.name}. Files in your workspace: {', '.join(names) or 'none'}.")
        sha = store.submit(target, chat)
        e = store.wait(sha, lambda e: e["status"] != "queued", WAIT_TEXT) if sha else None
        if e is None:
            return _failed(f"{target.name} is still being read; try again in a moment.")
        if e["status"] == "failed":
            return _failed(f"{target.name} could not be read: {e['error']}")
        return target, e

    @tool(name="read_pdf")
    def read_pdf(path: str = "", pages: str = "", search: str = "") -> Any:
        """Read a PDF (scanned pages included): by pages, or find something with search.

        A long PDF read without pages shows its outline and first page. To find something,
        search with a few words, e.g. search="invoice number", then read the pages it names.

        Args:
            path: The PDF's file name in your workspace, its full path, or an https link.
            pages: Pages to read, e.g. "3" or "3-5".
            search: Words to find; returns the passages holding them, with their pages.
        """
        got = _open(path, "pdf")
        if isinstance(got, dict):
            return got
        target, e = got
        name, total = target.name, e["pages"]
        sha = e["sha"]
        if search.strip():
            if any(s in PENDING for s in e["page_status"]):
                e = store.wait(sha, lambda e: not any(s in PENDING for s in e["page_status"]), WAIT_SEARCH) or e
            hits = store.search(sha, search)
            pending = [i + 1 for i, s in enumerate(e["page_status"]) if s in PENDING]
            note = (f"\nPages {_span(pending)} are still being read (OCR); search again shortly to include them."
                    if pending else "")
            if not hits:
                return f"No passage in {name} ({total} pages) holds any of: {search}.{note}"
            parts, cut = _fit([f"--- page {b['page']} ---\n{b['text']}" for b in hits])
            found = sorted({b["page"] for b in hits})
            return (f"{name}: {len(hits)} passages match \"{search}\", on pages {_span(found)}; best first"
                    + (f", showing {len(parts)}" if cut else "") + f". Read a whole page with "
                    f"read_file(path=\"{name}\", at=\"N\").{note}\n\n" + "\n\n".join(parts))

        if pages.strip():
            wanted = parse_pages(pages, total)
            if not wanted:
                return _failed(f"no pages in {pages!r}; {name} has {total} pages.")
        else:
            wanted = list(range(1, total + 1)) if total <= SHORT_PAGES else [1]
        store.want(sha, wanted)
        e = store.wait(sha, lambda e: all(e["page_status"][p - 1] not in PENDING for p in wanted),
                       WAIT_PAGES) or e
        status = e["page_status"]
        by_page: dict[int, list[str]] = {}
        for b in store.blocks(sha, wanted):
            by_page.setdefault(b["page"], []).append(b["text"])
        parts = []
        for p in wanted:
            s = status[p - 1]
            title = f"--- page {p} of {total}" + (" (scanned, read by OCR)" if s == "ocr" else "") + " ---"
            body = ("[still being read by OCR; read this page again shortly]" if s in PENDING
                    else "\n\n".join(by_page.get(p, [])) or "[no text on this page]")
            parts.append(f"{title}\n{body}")
        shown, cut = _fit(parts)
        last = wanted[len(shown) - 1]
        head = f"{name}: page{'s' * (len(shown) > 1)} {_span(wanted[:len(shown)])} of {total}"
        if last < total or cut:
            # Search first: offered pages first, the model walked 18 pages of 40 and gave up.
            head += (f". The other {total - len(shown)} pages are NOT shown; do not conclude something is absent. "
                     f"To find something, search: read_file(path=\"{name}\", search=\"a few words\"). "
                     f"To read on: read_file(path=\"{name}\", at=\"{last + 1}-{min(total, last + 2)}\")")
        ocr = any(status[p - 1] == "ocr" for p in wanted)
        return (head + ("\nOCR text can have recognition errors; quote numbers and names as printed." if ocr else "")
                + "\n\n" + "\n\n".join(shown))

    @tool(name="read_docx")
    def read_docx(path: str = "", section: str = "", search: str = "") -> Any:
        """Read a Word document (.docx): by section number from its outline, or find something with search.

        Each paragraph shows its id ([b12]); a table shows its id (t1) and the form of a cell's (t1.r2.c3).
        A long document read without section shows its outline and first section.

        Args:
            path: The document's file name in your workspace, or its full path.
            section: A section number from the outline, e.g. "3" or "3.2".
            search: Words to find; returns the paragraphs and tables holding them.
        """
        got = _open(path, "docx")
        if isinstance(got, dict):
            return got
        target, e = got
        name, sha = target.name, e["sha"]
        blocks = store.blocks(sha)
        outline = e["outline"] or []
        if search.strip():
            hits = store.search(sha, search)
            if not hits:
                return f"No paragraph or table in {name} holds any of: {search}."
            parts, cut = _fit([_docx_block(b, name) for b in hits])
            return (f"{name}: {len(hits)} blocks match \"{search}\", best first"
                    + (f", showing {len(parts)}" if cut else "") + ".\n\n" + "\n\n".join(parts))
        if section.strip():
            s = section.strip().rstrip(".")
            chosen = [b for b in blocks if (b["section"] or "") == s or (b["section"] or "").startswith(s + ".")]
            if not chosen:
                known = ", ".join(o["section"] for o in outline) or "none (no headings)"
                return _failed(f"no section {s!r} in {name}. Sections: {known}.")
            head = f"{name}: section {s}"
        else:
            chosen, head = blocks, f"{name}"
        parts, cut = _fit([_docx_block(b, name) for b in chosen])
        if cut and not section.strip() and outline:
            first = outline[0]["section"].split(".")[0]
            body = [b for b in blocks if (b["section"] or "") in ("", first) or (b["section"] or "").startswith(first + ".")]
            parts, _ = _fit([_docx_block(b, name) for b in body])
            later = [o["section"] for o in outline if "." not in o["section"] and o["section"] != first]
            return (f"{name}: section {first} of {len(later) + 1}; the others are NOT shown"
                    + (f" (sections {', '.join(later[:12])})" if later else "") + ". Read one with "
                    f"read_file(path=\"{name}\", at=\"2\"), or find something with "
                    f"read_file(path=\"{name}\", search=\"words\").\n\n" + "\n\n".join(parts))
        if cut:
            head += (f": the first {len(parts)} of {len(chosen)} blocks; the rest are NOT shown. Find something "
                     f"with read_file(path=\"{name}\", search=\"words\")")
        return head + "\n\n" + "\n\n".join(parts)

    @tool(name="read_xlsx")
    def read_xlsx(path: str = "", sheet: str = "", range: str = "", sql: str = "",  # noqa: A002
                  search: str = "") -> Any:
        """Read an Excel workbook (.xlsx): its sheets, a sheet's rows, a range, or a SQL query.

        No arguments lists the sheets and shows the first rows. For totals and counts use sql, with
        the sheet as the table and its first row as column names, e.g.
        sql='SELECT SUM("revenue") FROM "Mar"'. Text values go in single quotes: WHERE "region" = 'North'.

        Args:
            path: The workbook's file name in your workspace, or its full path.
            sheet: A sheet's name.
            range: Cells to show, e.g. "A1:D20" or "Mar!A1:D20".
            sql: One SELECT query over the sheets.
            search: Words to find; returns the rows holding them.
        """
        got = _open(path, "xlsx")
        if isinstance(got, dict):
            return got
        target, e = got
        name = target.name
        sheets = (e["info"] or {}).get("sheets") or []
        names = [s["name"] for s in sheets]
        listing = "Sheets: " + "; ".join(f"{s['name']} ({s['rows']} rows x {s['cols']} cols)" for s in sheets)
        if sql.strip():
            return _query(target, sql, names, sheet)
        if search.strip():
            hits = store.search(e["sha"], search)
            if not hits:
                return f"No row in {name} holds any of: {search}."
            parts, cut = _fit([f"--- {b['id']} ---\n{b['text']}" for b in hits])
            return (f"{name}: {len(hits)} blocks of rows match \"{search}\", best first"
                    + (f", showing {len(parts)}" if cut else "") + ". For totals use sql.\n\n" + "\n\n".join(parts))
        if "!" in range:
            sheet, range = range.split("!", 1)
            sheet = sheet.strip("'\"")
        target_sheet = sheet or (names[0] if names else "")
        if target_sheet not in names:
            # The exact retry: after a bare "no sheet" the model dropped the path too (2026-11-05).
            return _failed(f"no sheet {sheet!r} in {name}. {listing}. Next: read_file(path=\"{path or name}\", "
                           f"at=\"{names[0] if names else ''}\")")
        return (f"{name}: " + _grid(target, target_sheet, range) + "\n\n"
                + copy_hint(name, f'SELECT <column>, SUM(<number column>) FROM "{target_sheet}" GROUP BY <column>'))

    return [read_pdf, read_docx, read_xlsx]


def _docx_block(b: dict[str, Any], name: str = "the document.docx") -> str:
    if b["kind"] == "heading":
        # The section number goes in the mark, not before the title: copied into a new document,
        # "# 3 Expenses" kept its old number after the sections were reordered (2026-11-14).
        number = f", section {b['section']}" if b["section"] else ""
        return f"{'#' * min(6, b.get('level') or 1)} {b['text']} [{b['id']}{number}]"
    if b["kind"] == "table":
        # Rows numbered, so a cell's id is read off, not worked out (ids kept for later use,
        # decisions.md 2026-12-19). Shown as a pipe row, the model passed the whole row on (2026-11-03).
        lines = [ln for i, ln in enumerate(b["text"].splitlines()) if i != 1]   # drop |---|
        rows = "\n".join(f"r{n}: {ln.strip().strip('|').strip()}" for n, ln in enumerate(lines, 1))
        # To keep the table in a new document, the reference copies it exactly: retyped from these
        # lines it lost rows, or came out as one line of text (2026-11-14).
        return (f"[{b['id']}: table, {b.get('rows')} rows x {b.get('cols')} cols. A cell is "
                f"{b['id']}.rROW.cCOL, columns counted from the left: c1, c2, ...]\n{rows}\n"
                f"{TABLE_HINT}, put {{{{{name}#{b['id']}}}}} on its own line in "
                "create_file; never retype it.]")
    if b["kind"] == "image":
        return b["text"]
    return f"[{b['id']}] {b['text']}"


def _cells(spec: str) -> tuple[int, int, int, int] | None:
    """"B2:D20" -> (min_col, min_row, max_col, max_row)."""
    m = re.fullmatch(r"([A-Za-z]{1,3})(\d+)(?::([A-Za-z]{1,3})(\d+))?", spec.strip())
    if not m:
        return None

    def col(letters: str) -> int:
        n = 0
        for ch in letters.upper():
            n = n * 26 + ord(ch) - 64
        return n

    c1, r1 = col(m[1]), int(m[2])
    c2, r2 = (col(m[3]), int(m[4])) if m[3] else (c1, r1)
    return min(c1, c2), min(r1, r2), max(c1, c2), max(r1, r2)


def _grid(path: Path, sheet: str, spec: str) -> str:
    """A sheet's cells with their row numbers and column letters, capped."""
    import openpyxl

    from agent.ingest.parse import cell_text, column

    bounds = _cells(spec) if spec.strip() else None
    if spec.strip() and bounds is None:
        return f"Error: {spec!r} is not a range like A1:D20."
    book = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    try:
        ws = book[sheet]
        c1, r1, c2, r2 = bounds or (1, 1, ws.max_column or 1, min(ws.max_row or 1, SHEET_ROWS + 1))
        rows = list(ws.iter_rows(min_row=r1, max_row=r2, min_col=c1, max_col=c2, values_only=True))
        total_rows = ws.max_row or 0
    finally:
        book.close()
    lines = ["row | " + " | ".join(column(c) for c in range(c1, c2 + 1))]
    lines += [f"{r1 + i} | " + " | ".join(cell_text(v) for v in row) for i, row in enumerate(rows)]
    shown, cut = _fit(lines)
    last = r1 + len(shown) - 2
    out = f"Sheet {sheet}, rows {r1}-{last} of {total_rows}:\n" + "\n".join(shown)
    if last < (r2 if bounds else total_rows):
        out += (f"\n[rows after {last} are NOT shown. Next: at=\"{sheet}!{column(c1)}{last + 1}:"
                f"{column(c2)}{last + SHEET_ROWS}\", or use sql for totals]")
    return out


class QueryError(ValueError):
    """A query that cannot run; the message is for the model."""


def xlsx_rows(path: Path, sql: str, sheet: str = "", limit: int = 200) -> tuple[list[str], list[tuple], int]:
    """(header, rows, coerced): one SELECT over the workbook's sheets, each loaded as a
    table (first row = column names). `coerced` counts text cells in number columns.

    A bare expression with a sheet (`SUM("revenue")`, sheet Mar) is completed to
    `SELECT ... FROM "Mar"`: the model wrote the expression and stopped there.
    """
    import duckdb
    import openpyxl

    if sheet and not re.match(r"\s*(select|with)\b", sql, re.I):
        sql = f'SELECT {sql} FROM "' + sheet.replace('"', '""') + '"'

    if FORBIDDEN.search(sql) or ";" in sql.strip().rstrip(";"):
        raise QueryError("only one SELECT query is allowed.")
    con = duckdb.connect(":memory:")
    coerced = 0
    columns: dict[str, list[str]] = {}
    book = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    try:
        for ws in book.worksheets:
            rows = [r for r in ws.iter_rows(values_only=True) if any(v is not None for v in r)]
            if not rows:
                continue
            seen: dict[str, int] = {}
            cols = []
            for i, c in enumerate(rows[0]):
                c = str(c).strip() if c is not None else f"column_{i + 1}"
                seen[c] = seen.get(c, -1) + 1
                cols.append(f"{c}_{seen[c]}" if seen[c] else c)
            columns[ws.title] = cols
            body = [tuple(r) + (None,) * (len(cols) - len(r)) for r in rows[1:]]
            numeric = [_numeric([r[i] for r in body]) for i in range(len(cols))]
            coerced += sum(1 for r in body for i, n in enumerate(numeric)
                           if n and r[i] is not None and not isinstance(r[i], int | float))
            q = '"' + ws.title.replace('"', '""') + '"'
            con.execute(f"CREATE TABLE {q} (" + ", ".join(
                '"' + c.replace('"', '""') + '" ' + ("DOUBLE" if n else "VARCHAR") for c, n in zip(cols, numeric, strict=True)) + ")")
            data = [tuple(_value(r[i], numeric[i]) for i in range(len(cols))) for r in body]
            if data:
                con.executemany(f"INSERT INTO {q} VALUES ({', '.join('?' * len(cols))})", data)
        _seal(con)
        try:
            cur = con.execute(sql)
        except duckdb.BinderException:
            lettered = by_letter(sql, columns)
            if lettered == sql:
                raise
            cur = con.execute(lettered)   # columns named by letter, as read_xlsx's grid shows them
        header = [d[0] for d in cur.description or []]
        result = cur.fetchmany(limit)
        if any(isinstance(v, dict) for r in result for v in r):
            # `SELECT "Jan" AS month ... GROUP BY "Jan"`: a sheet's name in double quotes is its whole
            # row, so every row became its own group and its own "total" (2026-11-14).
            raise QueryError('a sheet\'s name in double quotes is its whole row, not a value. To label rows '
                             "with it, write it in single quotes: SELECT 'Jan' AS month, \"region\", "
                             'SUM("revenue") FROM "Jan" GROUP BY "region".')
    except duckdb.Error as exc:
        msg = str(exc).split("\n")[0]
        hint = (" Text values go in single quotes ('North'); double quotes name a column or sheet."
                if "column" in msg.lower() and '"' in sql else "")
        tables = "; ".join(f'"{t}" columns: ' + ", ".join(f'"{c}"' for c in cs) for t, cs in columns.items())
        raise QueryError(f"the query failed: {msg}.{hint} Tables (sheets) and their columns: {tables}. "
                         'Columns are named by the header row, not by letter.') from None
    finally:
        book.close()
        con.close()
    return header, result, coerced


_QUOTED_SQL = re.compile(r"""('(?:[^']|'')*'|"(?:[^"]|"")*")""")
_FROM = re.compile(r"""\bFROM\s+(?:"((?:[^"]|"")+)"|(\w+))""", re.I)


def by_letter(sql: str, columns: dict[str, list[str]]) -> str:
    """`SELECT A, SUM(C) FROM "Jan" GROUP BY A` with the letters as the sheet's column names.

    read_xlsx shows a sheet as a grid with letters, and the model then wrote its SQL
    with them, twice, gave up and typed the totals instead (2026-11-14). Only bare
    capital letters outside quotes, only for columns the sheet in FROM has."""
    m = _FROM.search(sql)
    name = (m.group(1) or m.group(2)).replace('""', '"') if m else next(iter(columns), "")
    cols = columns.get(name) or next((c for t, c in columns.items() if t.lower() == name.lower()), [])
    letters = {chr(65 + i): c for i, c in enumerate(cols[:26])}
    parts = _QUOTED_SQL.split(sql)
    for i in range(0, len(parts), 2):   # even parts are outside quotes
        parts[i] = re.sub(r"\b([A-Z])\b", lambda x: '"' + letters[x[1]].replace('"', '""') + '"'
                          if x[1] in letters else x[1], parts[i])
    return "".join(parts)


def _query(path: Path, sql: str, names: list[str], sheet: str = "") -> Any:
    try:
        header, result, coerced = xlsx_rows(path, sql, sheet)
    except QueryError as exc:
        return _failed(str(exc))
    # A total that silently skipped "n/a" cells is a confidently wrong number: say so.
    note = (f"\nNote: {coerced} cell{'s' * (coerced != 1)} in number columns held text (like \"n/a\") "
            "and counted as empty." if coerced else "")
    return _rows_text(header, result) + note


def _rows_text(header: list[str], result: list[tuple]) -> str:
    lines = [" | ".join(header)] + [" | ".join(cell_str(v) for v in r) for r in result]
    shown, cut = _fit(lines)
    return (f"{len(result)} row{'s' * (len(result) != 1)}" + (f", showing {len(shown) - 1}" if cut else "")
            + ":\n" + "\n".join(shown))


def _seal(con: Any) -> None:
    """No more files once the tables are loaded: a SELECT can call DuckDB's own
    readers (`read_text('C:/...')`, `read_csv`, `glob`) and read any file on the
    disk, past every path check; it did (2026-11-12). Locked, so no query undoes it."""
    con.execute("SET enable_external_access = false")
    con.execute("SET lock_configuration = true")


def csv_rows(path: Path, sql: str, limit: int = 200) -> tuple[list[str], list[tuple]]:
    """(header, rows): one SELECT over a CSV file, as a table named after the file
    (`orders` for orders.csv; also `data`)."""
    import duckdb

    if FORBIDDEN.search(sql) or ";" in sql.strip().rstrip(";"):
        raise QueryError("only one SELECT query is allowed.")
    name = re.sub(r"\W+", "_", path.stem).strip("_") or "data"
    # `FROM orders.csv`: the file's name for its table, written twice by the model (2026-11-14).
    sql = re.sub(rf"""(["']?){re.escape(path.name)}\1""", name, sql, flags=re.I)
    con = duckdb.connect(":memory:")
    columns: list[str] = []
    try:
        con.execute("CREATE TABLE data AS SELECT * FROM read_csv_auto(?, header = true)", [str(path)])
        if name != "data":
            con.execute(f'CREATE VIEW "{name}" AS SELECT * FROM data')
        columns = [r[0] for r in con.execute("DESCRIBE data").fetchall()]
        _seal(con)
        cur = con.execute(sql)
        return [d[0] for d in cur.description or []], cur.fetchmany(limit)
    except duckdb.Error as exc:
        msg = str(exc).split("\n")[0]
        raise QueryError(f'the query failed: {msg}. The table is "{name}" (or data), columns: '
                         + ", ".join(f'"{c}"' for c in columns) + ". Text values go in single quotes.") from None
    finally:
        con.close()


def query_csv(path: Path, sql: str) -> Any:
    """A CSV queried for the model. It pasted rows into `python -c` instead, and the
    quoting broke (2026-11-12)."""
    try:
        return _rows_text(*csv_rows(path, sql))
    except QueryError as exc:
        return _failed(str(exc))


def _numeric(values: list[Any]) -> bool:
    """A number column: at least 90% of its filled cells are numbers (real files carry "n/a")."""
    filled = [v for v in values if v is not None]
    return bool(filled) and sum(isinstance(v, int | float) for v in filled) >= 0.9 * len(filled)


def _value(v: Any, numeric: bool) -> Any:
    if numeric:
        return v if isinstance(v, int | float) else None   # "n/a" in a number column is NULL
    return None if v is None else str(v)


def cell_str(v: Any) -> str:
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    if isinstance(v, float):
        # A sum of cents in binary floats: 19158.239999999998 is 19158.24 (12 significant digits).
        return f"{v:.12g}"
    return "" if v is None else str(v)


__all__ = ["doc_read_tools", "parse_pages"]
