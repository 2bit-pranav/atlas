"""Excel workbooks and CSV queries: sheets, cells, search, sealed DuckDB SQL, and the map."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from agent.tools.context import ToolContext
from agent.tools.reading.base import (
    MAP_CHARS,
    MAP_MARK,
    copy_hint,
    first_line,
    found,
    listing,
    open_document,
    unread,
)
from agent.tools.result import error

#: Rows shown when a sheet is read without a range.
SHEET_ROWS = 30
#: Only reads: DuckDB would run DDL and writes, and a read tool must never write.
FORBIDDEN = re.compile(r"\b(insert|update|delete|drop|create|alter|attach|detach|copy|install|load|"
                       r"export|import|call|pragma|set|reset|merge|truncate|checkpoint|vacuum)\b", re.I)


def read(ctx: ToolContext, path: str, at: str = "", search: str = "", sql: str = "") -> Any:
    """`at` is a sheet ("Mar") or cells ("A1:D20", "Mar!A1:D20"). For totals and counts, sql with the
    sheet as the table and its first row as column names: sql='SELECT SUM("revenue") FROM "Mar"'."""
    got = open_document(ctx, path, "xlsx")
    if isinstance(got, dict):
        return got
    target, e = got
    name = target.name
    sheet, cells = ("", at.strip()) if "!" in at or _cells(at) else (at.strip(), "")
    sheets = (e["info"] or {}).get("sheets") or []
    names = [s["name"] for s in sheets]
    if sql.strip():
        return _query(ctx, target, sql, sheet)
    if search.strip():
        hits = ctx.store.search(e["sha"], search)
        if not hits:
            return f"No row in {name} holds any of: {search}."
        parts, cut = ctx.fit([f"--- {b['id']} ---\n{b['text']}" for b in hits])
        return (found(hits, name, "blocks of rows", search) + ", best first"
                + (f", showing {len(parts)}" if cut else "") + ". For totals use sql.\n\n" + "\n\n".join(parts))
    if "!" in cells:
        sheet, cells = cells.split("!", 1)
        sheet = sheet.strip("'\"")
    target_sheet = sheet or (names[0] if names else "")
    if target_sheet not in names:
        listed = "Sheets: " + "; ".join(f"{s['name']} ({s['rows']} rows x {s['cols']} cols)" for s in sheets)
        # The exact retry: after a bare "no sheet" the model dropped the path too.
        return error(f"no sheet {sheet!r} in {name}. {listed}. Next: read_file(path=\"{path or name}\", "
                     f"at=\"{names[0] if names else ''}\")")
    if cells.strip() and _cells(cells) is None:
        return error(f"{cells!r} is not a range like A1:D20.")
    # No sheet was named: the model added up the first one and called it March.
    others = [] if sheet else [n for n in names if n != target_sheet]
    left = (f"the first of {len(names)} sheets. "
            + unread(name, f"sheet{'s' * (len(others) != 1)} {listing(others, 300, ', ')}", others[0]) + "\n") if others else ""
    return (f"{name}: " + left + _grid(ctx, target, target_sheet, cells) + "\n\n"
            + copy_hint(name, f'SELECT <column>, SUM(<number column>) FROM "{target_sheet}" GROUP BY <column>'))


def outline(name: str, e: dict[str, Any], blocks: list[dict[str, Any]]) -> str:
    """The workbook's map: each sheet's size and header row."""
    sheets = (e.get("info") or {}).get("sheets") or []
    header: dict[str, str] = {}
    for b in blocks:
        if b["kind"] == "rows" and b.get("section") not in header:
            header[b["section"]] = first_line(b["text"], 160)
    items = [f"{s['name']} ({s['rows']} rows x {s['cols']} cols" + (f": {header[s['name']]}" if header.get(s["name"]) else "")
             + ")" for s in sheets]
    return f"{MAP_MARK}{name}: workbook, {len(sheets)} sheet{'s' * (len(sheets) != 1)}: " + listing(items, MAP_CHARS, "; ")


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


def _grid(ctx: ToolContext, path: Path, sheet: str, spec: str) -> str:
    """A sheet's cells with their row numbers and column letters, capped."""
    import openpyxl

    from agent.ingest.parse import cell_text, column

    bounds = _cells(spec) if spec.strip() else None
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
    shown, cut = ctx.fit(lines)
    last = r1 + len(shown) - 2
    out = f"Sheet {sheet}, rows {r1}-{last} of {total_rows}:\n" + "\n".join(shown)
    if last < (r2 if bounds else total_rows):
        out += (f"\n[Still unread: the rows after {last}. Read on with at=\"{sheet}!{column(c1)}{last + 1}:"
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
            cur = con.execute(lettered)   # columns named by letter, as the grid shows them
        header = [d[0] for d in cur.description or []]
        result = cur.fetchmany(limit)
        if any(isinstance(v, dict) for r in result for v in r):
            # `SELECT "Jan" AS month ... GROUP BY "Jan"`: a sheet's name in double quotes is its whole
            # row, so every row became its own group and its own "total" (2026-11-14).
            raise QueryError('a sheet\'s name in double quotes means its whole row. To label rows '
                             "with it, write it in single quotes: SELECT 'Jan' AS month, \"region\", "
                             'SUM("revenue") FROM "Jan" GROUP BY "region".')
    except duckdb.Error as exc:
        msg = str(exc).split("\n")[0]
        hint = (" Text values go in single quotes ('North'); double quotes name a column or sheet."
                if "column" in msg.lower() and '"' in sql else "")
        tables = "; ".join(f'"{t}" columns: ' + ", ".join(f'"{c}"' for c in cs) for t, cs in columns.items())
        raise QueryError(f"the query failed: {msg}.{hint} Tables (sheets) and their columns: {tables}. "
                         'Name each column by its header.') from None
    finally:
        book.close()
        con.close()
    return header, result, coerced


_QUOTED_SQL = re.compile(r"""('(?:[^']|'')*'|"(?:[^"]|"")*")""")
_FROM = re.compile(r"""\bFROM\s+(?:"((?:[^"]|"")+)"|(\w+))""", re.I)


def by_letter(sql: str, columns: dict[str, list[str]]) -> str:
    """`SELECT A, SUM(C) FROM "Jan" GROUP BY A` with the letters as the sheet's column names.

    A sheet is shown as a grid with letters, and the model then wrote its SQL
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


def _query(ctx: ToolContext, path: Path, sql: str, sheet: str = "") -> Any:
    try:
        header, result, coerced = xlsx_rows(path, sql, sheet)
    except QueryError as exc:
        return error(str(exc))
    # A total that silently skipped "n/a" cells is a confidently wrong number: say so.
    note = (f"\nNote: {coerced} cell{'s' * (coerced != 1)} in number columns held text (like \"n/a\") "
            "and counted as empty." if coerced else "")
    return _rows_text(ctx, header, result) + note


def _rows_text(ctx: ToolContext, header: list[str], result: list[tuple]) -> str:
    lines = [" | ".join(header)] + [" | ".join(cell_str(v) for v in r) for r in result]
    shown, cut = ctx.fit(lines)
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


def query_csv(ctx: ToolContext, path: Path, sql: str) -> Any:
    """A CSV queried for the model. It pasted rows into `python -c` instead, and the
    quoting broke (2026-11-12)."""
    try:
        return _rows_text(ctx, *csv_rows(path, sql))
    except QueryError as exc:
        return error(str(exc))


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


__all__ = ["FORBIDDEN", "QueryError", "by_letter", "cell_str", "csv_rows", "outline", "query_csv", "read", "xlsx_rows"]
