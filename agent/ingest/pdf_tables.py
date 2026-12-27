"""A PDF page's text with its ruled tables rebuilt from the lines drawn on the page.

A PDF holds no tables, only text at positions and lines. Read as text alone, a row with an empty
cell loses its column: "Copper pipe 7.25" does not say whether 7.25 is Q1 or Q2. Here the lines
that touch each other make a grid, a missing inner line merges two cells, and each character goes
to the cell its centre is in. Charts and forms are drawn with lines too, so a grid is a table only
if no line runs through its words and its rows use its columns; otherwise its text stays text.

Needs lines between the columns. A table ruled only across (common in papers) stays text. Rows
need none: lines of text side by side in two cells are rows of their own.
"""

from __future__ import annotations

import ctypes
import re
from bisect import bisect_right
from dataclasses import dataclass
from typing import Any

#: Points: lines closer than this are one line, and lines this near each other touch.
SNAP = 3.0
#: A shorter line is a tick or a dash, not a cell's side.
MIN_LINE = 6.0
#: A page drawn with more than this is a chart or a map: not worth the seconds.
MAX_SEGMENTS = 20_000
MAX_CROSSINGS = 400_000
MAX_CELLS = 5_000
#: A longer cell is a page laid out in boxes, which reads better as text.
MAX_CELL_CHARS = 600
#: A merged cell's text is repeated in every column and row it covers, as for Word; a longer one is given once.
REPEAT_CHARS = 60

#: PDFium's mark for the hyphen of a word broken over two lines.
BROKEN_WORD = re.compile(r"(?<=[a-z])\ufffe\s*(?=[a-z])")

Line = tuple[float, float, float]   # its position across, then where it starts and ends


@dataclass
class _Text:
    """One line of text in a cell: its baseline, its width and its first word's."""

    y: float
    text: str
    width: float
    first: float


def _clean(text: str) -> str:
    return BROKEN_WORD.sub("", text).replace("\ufffe", "-")


def _turn(page: Any) -> Any:
    """Page coordinates as the page is shown: a table on a page turned by 90 degrees has its rows across."""
    return {90: lambda x, y: (y, -x), 180: lambda x, y: (-x, -y),
            270: lambda x, y: (-y, x)}.get(page.get_rotation(), lambda x, y: (x, y))


def _drawn(page: Any) -> tuple[list[Line], list[Line]]:
    """The (horizontal, vertical) straight lines on the page: strokes, thin bars and the sides of shaded boxes."""
    import pypdfium2.raw as raw

    turn = _turn(page)
    across: list[Line] = []
    down: list[Line] = []

    def add(a: tuple[float, float], b: tuple[float, float]) -> None:
        (x0, y0), (x1, y1) = a, b
        if abs(y0 - y1) <= 1 and abs(x0 - x1) > 1:
            across.append(((y0 + y1) / 2, min(x0, x1), max(x0, x1)))
        elif abs(x0 - x1) <= 1 and abs(y0 - y1) > 1:
            down.append(((x0 + x1) / 2, min(y0, y1), max(y0, y1)))

    total = 0
    for obj in page.get_objects(filter=(raw.FPDF_PAGEOBJ_PATH,)):
        fill, stroke = ctypes.c_int(), ctypes.c_int()
        if not raw.FPDFPath_GetDrawMode(obj, fill, stroke) or not (fill.value or stroke.value):
            continue
        count = raw.FPDFPath_CountSegments(obj)
        total += max(0, count)
        if total > MAX_SEGMENTS:
            return [], []
        if not stroke.value and _white(obj, raw):
            continue
        matrix, form = obj.get_matrix(), obj.container
        while form is not None:   # inside a form: its place on the page too
            matrix, form = matrix.multiply(form.get_matrix()), form.container
        shapes: list[list[tuple[tuple[float, float], bool]]] = []   # points, and whether a straight line leads there
        x, y = ctypes.c_float(), ctypes.c_float()
        for i in range(count):
            seg = raw.FPDFPath_GetPathSegment(obj, i)
            raw.FPDFPathSegment_GetPoint(seg, x, y)
            point, kind = turn(*matrix.on_point(x.value, y.value)), raw.FPDFPathSegment_GetType(seg)
            if kind == raw.FPDF_SEGMENT_MOVETO or not shapes:
                shapes.append([(point, False)])
            else:
                shapes[-1].append((point, kind == raw.FPDF_SEGMENT_LINETO))
            if raw.FPDFPathSegment_GetClose(seg):
                shapes[-1].append((shapes[-1][0][0], True))
        for shape in shapes:
            xs, ys = [p[0] for p, _ in shape], [p[1] for p, _ in shape]
            left, right, low, high = min(xs), max(xs), min(ys), max(ys)
            if not stroke.value and min(right - left, high - low) <= SNAP:   # a line drawn as a thin box
                if right - left > high - low:
                    add((left, (low + high) / 2), (right, (low + high) / 2))
                else:
                    add(((left + right) / 2, low), ((left + right) / 2, high))
                continue
            for (a, _), (b, straight) in zip(shape, shape[1:], strict=False):
                if straight:
                    add(a, b)
    return _joined(across), _joined(down)


def _white(obj: Any, raw: Any) -> bool:
    """A white box is a background, not a cell."""
    rgba = [ctypes.c_uint() for _ in range(4)]
    return bool(raw.FPDFPageObj_GetFillColor(obj, *rgba)) and min(c.value for c in rgba[:3]) >= 250


def _groups(values: list[float]) -> list[float]:
    """The distinct positions among values, those within SNAP of the one before taken as one."""
    out: list[list[float]] = []
    for v in sorted(values):
        if out and v - out[-1][-1] <= SNAP:
            out[-1].append(v)
        else:
            out.append([v])
    return [sum(g) / len(g) for g in out]


def _joined(lines: list[Line]) -> list[Line]:
    """Pieces on one line joined where they meet: a row's rule is often drawn cell by cell, or dashed."""
    at = _groups([p for p, _, _ in lines])
    rows: dict[int, list[tuple[float, float]]] = {}
    for p, a, b in lines:
        i = min(range(max(0, bisect_right(at, p) - 1), min(len(at), bisect_right(at, p) + 1)), key=lambda i: abs(at[i] - p))
        rows.setdefault(i, []).append((a, b))
    out: list[Line] = []
    for i, pieces in rows.items():
        pieces.sort()
        start, end = pieces[0]
        for a, b in pieces[1:]:
            if a > end + SNAP:
                out.append((at[i], start, end))
                start, end = a, b
            end = max(end, b)
        out.append((at[i], start, end))
    return [ln for ln in out if ln[2] - ln[1] >= MIN_LINE]


def _root(parent: list[int], i: int) -> int:
    while parent[i] != i:
        parent[i] = parent[parent[i]]
        i = parent[i]
    return i


class _Grid:
    """One table's columns and rows, and which cells are one because no line parts them."""

    def __init__(self, across: list[Line], down: list[Line]) -> None:
        # The ends of the lines are sides too: many tables have no line at the left and right.
        self.xs = _groups([x for x, _, _ in down] + [min(a for _, a, _ in across), max(b for _, _, b in across)])
        self.ys = _groups([y for y, _, _ in across] + [min(a for _, a, _ in down), max(b for _, _, b in down)])
        self.cols, self.rows = len(self.xs) - 1, len(self.ys) - 1
        self.cell = list(range(max(0, self.cols * self.rows)))
        if not 4 <= len(self.cell) <= MAX_CELLS:
            return
        for r in range(self.rows):
            for c in range(self.cols):
                here = r * self.cols + c
                if c + 1 < self.cols and not _between(down, self.xs[c + 1], (self.ys[r] + self.ys[r + 1]) / 2):
                    self.cell[_root(self.cell, here + 1)] = _root(self.cell, here)
                if r + 1 < self.rows and not _between(across, self.ys[r + 1], (self.xs[c] + self.xs[c + 1]) / 2):
                    self.cell[_root(self.cell, here + self.cols)] = _root(self.cell, here)
        self.cell = [_root(self.cell, i) for i in self.cell]

    @property
    def area(self) -> float:
        return (self.xs[-1] - self.xs[0]) * (self.ys[-1] - self.ys[0])

    def find(self, x: float, y: float) -> int | None:
        c, r = bisect_right(self.xs, x) - 1, bisect_right(self.ys, y) - 1
        return self.cell[r * self.cols + c] if 0 <= c < self.cols and 0 <= r < self.rows else None

    def _wide(self, cell: int) -> float:
        cols = [i % self.cols for i, k in enumerate(self.cell) if k == cell]
        return self.xs[max(cols) + 1] - self.xs[min(cols)]

    def _stacked(self, cell: int, lines: list[_Text]) -> bool:
        """Lines that are a list, not one text wrapped: numbers, or the next word had room on the line before."""
        if len(lines) > 1 and _numbers(lines):
            return True
        room = self._wide(cell) - 2 * SNAP
        early = sum(a.width + SNAP + b.first <= room for a, b in zip(lines, lines[1:], strict=False))
        return early * 2 > len(lines) - 1

    def _split_row(self, cells: list[int], held: dict[int, list[_Text]], once: set[int]) -> list[dict[int, str]] | None:
        """A ruled row as the rows of text in it: many tables have lines between their columns only.
        None when a column of numbers would be run together: as text, each row still reads across."""
        whole = {k: _clean(" ".join(t.text for t in held.get(k, []))) for k in cells}
        stacks = [held[k] for k in dict.fromkeys(cells) if k in once and self._stacked(k, held.get(k, []))]
        levels = [y for y in _groups([t.y for lines in stacks for t in lines])
                  if sum(any(abs(t.y - y) <= SNAP for t in held.get(k, [])) for k in once) >= 2]
        starts = sorted(_groups([t.y for lines in stacks for t in lines]), reverse=True)
        if len(levels) < 2 or len(levels) * 2 < len(starts):   # lines not side by side: each cell its own list
            return None if any(_column(held.get(k, [])) for k in cells) else [whole]
        if any(_column(held.get(k, [])) for k in cells if k not in once):
            return None
        out: list[dict[int, str]] = [{k: whole[k] for k in cells if k not in once} for _ in starts]
        for k in dict.fromkeys(k for k in cells if k in once):
            for t in held.get(k, []):
                i = max(0, sum(y >= t.y - SNAP for y in starts) - 1)
                out[i][k] = _clean(f"{out[i].get(k, '')} {t.text}".strip())
        return out

    def table(self, held: dict[int, list[_Text]]) -> list[list[str]] | None:
        """The rows, top first, without the empty ones; None when this is not a table of text."""
        text = {k: " ".join(t.text for t in lines) for k, lines in held.items()}
        ids = [self.cell[r * self.cols:(r + 1) * self.cols] for r in reversed(range(self.rows))]
        columns = _needed([list(c) for c in zip(*_needed(ids, text), strict=True)], text)
        if len(columns) < 2 or len(columns[0]) < 2:
            return None
        ids = [list(row) for row in zip(*columns, strict=True)]
        filled = {k for row in ids for k in row if text.get(k)}
        # A chart's grid holds next to no text, and a form's boxes each have a width of their own.
        if len(filled) < 3 or 5 * len(filled) < len({k for row in ids for k in row}) or (
                2 * sum(len(set(row)) for row in ids) < len(ids) * len(columns)):
            return None
        rows_of = {k: sum(k in row for row in ids) for k in filled}
        given: set[int] = set()
        out = []
        for row in ids:
            parts = self._split_row(row, held, {k for k in row if rows_of.get(k) == 1})
            if parts is None:
                return None
            for part in parts:
                cells = []
                for k in row:
                    t = part.get(k, "")
                    cells.append("" if (k in given and rows_of.get(k, 0) > 1 or k in row[:len(cells)])
                                 and len(t) > REPEAT_CHARS else t)
                given.update(row)
                if any(cells):
                    out.append(cells)
        return None if any(len(c) > MAX_CELL_CHARS for row in out for c in row) else out


def _numbers(lines: list[_Text]) -> bool:
    """Most of the lines are mostly digits."""
    return sum(sum(c.isdigit() for c in t.text) * 2 >= len(t.text.replace(" ", "")) for t in lines) * 2 > len(lines)


def _column(lines: list[_Text]) -> bool:
    return len(lines) >= 3 and _numbers(lines)


def _needed(lines: list[list[int]], text: dict[int, str]) -> list[list[int]]:
    """Rows (or columns) of cells without those that add nothing: each cell empty, or its neighbour's too."""
    out: list[list[int]] = []
    for line in lines:
        if not any(text.get(k) for k in line) or (out and all(not text.get(k) or k == n for k, n in zip(line, out[-1], strict=True))):
            continue
        if out and all(not text.get(n) or k == n for k, n in zip(line, out[-1], strict=True)):
            out.pop()
        out.append(line)
    return out


def _between(lines: list[Line], at: float, through: float) -> bool:
    return any(abs(p - at) <= SNAP and a <= through <= b for p, a, b in lines)


def _grids(page: Any) -> list[_Grid]:
    """Each set of lines that touch, as a grid of at least two rows and columns; the smallest first."""
    across, down = _drawn(page)
    if not across or not down or len(across) * len(down) > MAX_CROSSINGS:
        return []
    group = list(range(len(across) + len(down)))
    for i, (y, x0, x1) in enumerate(across):
        for j, (x, y0, y1) in enumerate(down, len(across)):
            if x0 - SNAP <= x <= x1 + SNAP and y0 - SNAP <= y <= y1 + SNAP:
                group[_root(group, i)] = _root(group, j)
    sets: dict[int, tuple[list[Line], list[Line]]] = {}
    for i, line in enumerate(across + down):
        sets.setdefault(_root(group, i), ([], []))[i >= len(across)].append(line)
    grids = [_Grid(a, d) for a, d in sets.values() if a and d]
    return sorted((g for g in grids if g.cols >= 2 and g.rows >= 2 and len(g.cell) <= MAX_CELLS), key=lambda g: g.area)


def page_parts(page: Any) -> list[str | list[list[str]]]:
    """The page in reading order: text as it is, and each ruled table as its rows."""
    import pypdfium2.raw as raw

    words = page.get_textpage()
    whole = words.get_text_range()
    grids = _grids(page) if whole.strip() else []
    if not grids:
        return [_clean(whole)]
    turn = _turn(page)
    count = words.count_chars()
    owner: list[tuple[int, int] | None] = []
    # Of each character: left, right and baseline as the page is shown, None for a space.
    place: list[tuple[float, float, float] | None] = []
    cut, held_words = [0] * len(grids), [0] * len(grids)
    left, right, low, high, ox, oy = (ctypes.c_double() for _ in range(6))
    for i in range(count):
        # A space or a line end PDFium put in has no place of its own: it belongs to what it follows.
        if chr(raw.FPDFText_GetUnicode(words, i)).isspace() or raw.FPDFText_IsGenerated(words, i) == 1:
            owner.append(owner[-1] if owner else None)
            place.append(None)
            continue
        raw.FPDFText_GetCharBox(words, i, left, right, low, high)
        raw.FPDFText_GetCharOrigin(words, i, ox, oy)
        (x0, y0), (x1, y1) = turn(left.value, low.value), turn(right.value, high.value)
        x, y = (x0 + x1) / 2, (y0 + y1) / 2
        here = next(((g, cell) for g, grid in enumerate(grids) if (cell := grid.find(x, y)) is not None), None)
        now = (min(x0, x1), max(x0, x1), turn(ox.value, oy.value)[1])
        before = place[-1] if place else None
        if here is not None and before is None:
            held_words[here[0]] += 1
        if before is not None and here != owner[-1] and abs(now[2] - before[2]) <= 1 and now[0] - before[1] <= 1:
            for at in {o[0] for o in (here, owner[-1]) if o is not None}:   # a line runs through this word
                cut[at] += 1
        owner.append(here)
        place.append(now)

    runs: list[tuple[tuple[int, int] | None, int, int]] = []
    start = 0
    for i in range(1, count + 1):
        if i == count or owner[i] != owner[start]:
            runs.append((owner[start], start, i))
            start = i
    held: list[dict[int, list[_Text]]] = [{} for _ in grids]
    for own, a, b in runs:
        if own is not None:
            lines = held[own[0]].setdefault(own[1], [])
            for t in _lines(words, place, a, b):
                if lines and abs(lines[-1].y - t.y) <= SNAP:
                    lines[-1].text += " " + t.text
                    lines[-1].width += SNAP + t.width
                else:
                    lines.append(t)
    tables = [None if 25 * cut[g] > held_words[g] else grid.table(held[g]) for g, grid in enumerate(grids)]

    out: list[str | list[list[str]]] = []
    given: set[int] = set()
    for own, a, b in runs:
        table = tables[own[0]] if own is not None else None
        if own is None or table is None:   # not a table after all: its text stays where it was
            text = words.get_text_range(a, b - a)
            if out and isinstance(out[-1], str):
                out[-1] += text
            else:
                out.append(text)
        elif own[0] not in given:
            given.add(own[0])
            out.append(table)
    if all(isinstance(part, str) for part in out):
        return [_clean(whole)]
    return [_clean(part) if isinstance(part, str) else part for part in out]


def _lines(words: Any, place: list[tuple[float, float, float] | None], a: int, b: int) -> list[_Text]:
    """Characters a to b, all in one cell, as its lines of text."""
    out: list[_Text] = []
    start = a
    for i in range(a, b + 1):
        now, first = place[i] if i < b else None, next((p for p in place[start:i] if p), None)
        if i < b and (now is None or first is None or abs(now[2] - first[2]) <= SNAP + 1):
            continue
        text = " ".join(words.get_text_range(start, i - start).split())
        inked = [p for p in place[start:i] if p]
        if text and inked:
            gap = next((k for k, p in enumerate(place[start:i]) if p is None and k), i - start)
            word = [p for p in place[start:start + gap] if p] or inked[:1]
            out.append(_Text(inked[0][2], text, max(p[1] for p in inked) - min(p[0] for p in inked),
                             max(p[1] for p in word) - min(p[0] for p in word)))
        start = i
    return out


__all__ = ["page_parts"]
