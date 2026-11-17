"""A PDF's words changed in place, with PyMuPDF.

A PDF is a drawing of each page, so nothing reflows. The old words are removed
from the page (really removed, not covered: pictures and lines are kept) and
the new ones drawn where they were, in the same font, size and colour. The
words after them on the same line move along, so a longer or shorter name does
not leave a gap or run into what follows. A phrase that wraps onto a second
line is put back over the same two lines.

The font. A PDF carries only the letters it used, so the new words are drawn
with the installed font of the same name (looked up in Windows' own font list,
never built from the name in the file), embedded as a subset. With no such
font a standard one is used and the result says so.

A phrase is looked for in the order a person reads the page (rows, left to
right), then in the order the page draws its text, which keeps a table cell's
lines together: a name wrapped onto a second line of its cell had another
cell's words between its halves in reading order, and was "not found"
(2026-11-16).

An addition ("Sign" -> "Sign\nSubmitted on 10 Nov") goes on a line of its own below
the old words when the space there is blank; one without a line break goes into
the empty table cell beside them (the cell's sides are the page's ruled lines),
else on the same line after them. Nothing is moved down to make room: a PDF has
no flow, so an addition with no blank space for it is said, not forced.

What it will not do, and says instead: text that would not fit where the old
text was, rotated text, a scanned page (its words are a picture), scripts that
need shaping, a password-protected file. Each is said for the pair it stops;
the other pairs are still made.

The new words are also put where the old ones were in the page's drawing
order (`pdf_stream.py`), because that is the order a reader gives text back in:
drawn last, a new name read at the foot of the page, away from its label.

Checked before the copy is kept: the same pages and pictures, the new words
visible and read back in drawing order, and every page drawn before and after
and compared outside the changed spots, so nothing else moved.
"""

from __future__ import annotations

import io
import logging
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agent.tools.documents.base import DocumentError
from agent.tools.documents.pdf_stream import IDENTITY, Matrix, TextObject, splice, text_objects
from agent.tools.documents.replace import Ambiguous, Finder, Outcome, Pair, key, problems, settle

#: The smallest a new text is set, as a share of the old size, to fit its space.
MIN_SCALE = 0.8
#: A page whose picture covers this much of it is a scan.
SCAN_AREA = 0.8
#: What removing text does to the pictures and lines under it: nothing (PyMuPDF's PDF_REDACT_IMAGE_NONE
#: and PDF_REDACT_LINE_ART_NONE).
KEEP = 0
#: The pages are compared at this resolution; a pixel differs past this much grey.
CHECK_DPI, CHECK_GREY = 60, 40

_STANDARD = {(False, False): ("helv", "hebo", "heit", "hebi"), (True, False): ("tiro", "tibo", "tiit", "tibi"),
             (False, True): ("cour", "cobo", "coit", "cobi"), (True, True): ("cour", "cobo", "coit", "cobi")}
_FONTS: dict[str, Path] | None = None


def _squash(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def system_fonts() -> dict[str, Path]:
    """Installed fonts by squashed name ("timesnewromanbold"), from the registry's list."""
    global _FONTS
    if _FONTS is not None:
        return _FONTS
    _FONTS = {}
    try:
        import os
        import winreg
    except ImportError:          # not Windows: the standard fonts are used
        return _FONTS
    folder = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(root, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts") as k:
                for i in range(winreg.QueryInfoKey(k)[1]):
                    name, file, _kind = winreg.EnumValue(k, i)
                    path = Path(str(file)) if Path(str(file)).is_absolute() else folder / str(file)
                    if path.suffix.lower() not in (".ttf", ".otf", ".ttc"):
                        continue
                    first = re.sub(r"\s*\((?:TrueType|OpenType)\)\s*$", "", name).split(" & ")[0]
                    _FONTS.setdefault(_squash(first), path)
        except OSError:
            continue
    return _FONTS


def font_key(name: str, bold: bool, italic: bool) -> str:
    """A PDF font name as the registry would spell it: "ABCDEF+TimesNewRomanPS-BoldMT" -> "timesnewromanbold"."""
    name = name.split("+")[-1]
    family, _, style = re.sub(r"(?:PS)?MT$", "", name).replace("PS-", "-").replace(",", "-").partition("-")
    style = _squash(style).replace("oblique", "italic").replace("regular", "").replace("roman", "")
    if not style:
        style = ("bold" if bold else "") + ("italic" if italic else "")
    return _squash(family) + style


@dataclass
class _Word:
    text: str
    rect: Any
    line: tuple[int, int]
    row: int = 0
    #: Its place in the order the page draws its text.
    drawn: int = 0


@dataclass
class _Edit:
    """One place on a page: what is removed, and what is drawn."""

    pair: Pair
    wipe: Any                                                        # the rectangle whose text goes (None: nothing)
    draw: list[tuple[float, str]] = field(default_factory=list)      # (x, word)
    baseline: float = 0.0
    size: float = 0.0
    color: tuple[float, ...] = (0, 0, 0)
    face: str = ""                                                   # a key into _Faces
    mask: Any = None                                                 # everything this edit may change
    ink: Any = None                                                  # where the new words themselves are
    #: The text drawn just before and just after the old words, each by where it starts: the new
    #: words go between them. No `before` is the start of the page; `placed` False leaves them drawn last.
    before: tuple[float, float] | None = None
    after: tuple[float, float] | None = None
    placed: bool = False
    streams: list[int] = field(default_factory=list)                 # the content streams that draw it
    #: The whole new phrase, on the first of the lines it is on: what is read back and counted.
    says: str | None = None
    #: An addition: the old word it goes after, which stays (the new words are drawn after it).
    behind: Any = None


class _Faces:
    """The fonts the new text is drawn with: found once, embedded as a subset of what is drawn."""

    def __init__(self) -> None:
        self.fonts: dict[str, Any] = {}        # face -> pymupdf.Font, for widths
        self.files: dict[str, Path] = {}       # face -> its file (none: a standard font)
        self.used: dict[str, set[str]] = {}    # face -> the characters drawn with it
        self.names: dict[str, str] = {}        # face -> the name it has in the PDF
        self.cut: dict[str, bytes] = {}        # face -> its file, cut down to the letters drawn

    def pick(self, span: dict[str, Any], text: str) -> tuple[str, bool]:
        """(face, whether it is the document's own typeface) for drawing `text` like `span`."""
        import pymupdf

        flags = int(span.get("flags", 0))
        bold, italic = bool(flags & 16), bool(flags & 2)
        named = font_key(str(span.get("font", "")), bold, italic)
        found = system_fonts().get(named)
        standard = _STANDARD[(bool(flags & 4), bool(flags & 8))][int(bold) + 2 * int(italic)]
        # A PDF that names a standard font (Helvetica, Times-Roman, Courier) carries no font at all:
        # the standard one is its own typeface, not a substitute.
        own = named.startswith(("helvetica", "courier")) and not named.startswith("couriernew") or bool(
            re.match(r"times(?:roman)?(?:bold|italic)*$", named))
        for face, file in ((f"file:{found}", found), (standard, None)):
            if face.startswith("file:") and file is None:
                continue
            if face not in self.fonts:
                try:
                    self.fonts[face] = pymupdf.Font(fontfile=str(file)) if file else pymupdf.Font(face)
                except Exception:  # noqa: BLE001 - a font that does not load is not a candidate
                    continue
                if file:
                    self.files[face] = file
            if all(self.fonts[face].has_glyph(ord(c)) for c in text if not c.isspace()):
                self.used.setdefault(face, set()).update(text)
                return face, file is not None or own
        raise DocumentError(f'no font here has the letters of "{text[:40]}"')

    def width(self, face: str, text: str, size: float) -> float:
        return float(self.fonts[face].text_length(text, fontsize=size))

    def embed(self, page: Any, face: str) -> str:
        """The font's name on `page`, embedding it there on first use."""
        if face not in self.files:
            return face                                   # a standard font needs no file
        name = self.names.setdefault(face, f"AtlasF{len(self.names)}")
        page.insert_font(fontname=name, fontbuffer=self._subset(face))
        return name

    def _subset(self, face: str) -> bytes:
        """The font cut down to the letters drawn: times.ttf whole adds 700 KB to every file."""
        if face in self.cut:
            return self.cut[face]
        data = self.files[face].read_bytes()
        try:
            logging.getLogger("fontTools").setLevel(logging.ERROR)   # it warns about every table it drops
            from fontTools import subset
            from fontTools.ttLib import TTFont

            font = TTFont(io.BytesIO(data), fontNumber=0)
            cutter = subset.Subsetter(subset.Options(notdef_outline=True, glyph_names=False))
            cutter.populate(text="".join(sorted(self.used.get(face, set()))))
            cutter.subset(font)
            out = io.BytesIO()
            font.save(out)
            data = out.getvalue()
        except Exception:  # noqa: BLE001 - shortcut: the whole font is embedded when it cannot be cut
            pass
        self.cut[face] = data
        return data


def _words(page: Any, tp: Any) -> list[_Word]:
    """The page's words in the order a person reads them: rows top to bottom, each left to right."""
    import pymupdf

    drawn = [(*w[:8], n) for n, w in enumerate(page.get_text("words", textpage=tp, sort=False))]
    raw = sorted(drawn, key=lambda w: ((w[1] + w[3]) / 2, w[0]))
    rows: list[list[Any]] = []
    band = (0.0, -1.0)
    for w in raw:
        if band[0] <= (w[1] + w[3]) / 2 <= band[1]:
            rows[-1].append(w)
        else:
            rows.append([w])
            band = (w[1], w[3])
    return [_Word(str(w[4]), pymupdf.Rect(w[:4]), (int(w[5]), int(w[6])), r, int(w[8]))
            for r, row in enumerate(rows) for w in sorted(row, key=lambda w: w[0])]


def _spans(page: Any, tp: Any) -> list[dict[str, Any]]:
    import pymupdf

    out = []
    for block in page.get_text("dict", textpage=tp)["blocks"]:
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                if span.get("text", "").strip():
                    out.append({**span, "rect": pymupdf.Rect(span["bbox"]), "dir": line.get("dir", (1, 0))})
    return out


def _span_of(word: _Word, spans: list[dict[str, Any]]) -> dict[str, Any] | None:
    best, area = None, 0.0
    for s in spans:
        overlap = (word.rect & s["rect"]).get_area()
        if overlap > area:
            best, area = s, overlap
    return best


def _style(span: dict[str, Any]) -> tuple[str, float, int]:
    return str(span.get("font", "")), round(float(span.get("size", 0)), 1), int(span.get("color", 0))


def _is_scan(page: Any) -> bool:
    area = abs(page.rect.get_area()) or 1.0
    return any(abs((page.rect & info["bbox"]).get_area()) / area >= SCAN_AREA for info in page.get_image_info())


def _room(page: Any, words: list[_Word], after: int, row: int, end: float, mid: float, size: float) -> float:
    """How far right text on this row may run: the next word, a rule or box edge, the page's text edge."""
    import pymupdf

    limit = max(max((w.rect.x1 for w in words), default=end), end)
    if after < len(words) and words[after].row == row:
        limit = min(limit, words[after].rect.x0 - 0.2 * size)
    for d in page.get_drawings():
        for item in d.get("items", []):       # a table is often one drawing: its lines one by one
            if item[0] == "l":
                r = pymupdf.Rect(item[1], item[2]).normalize()
            elif item[0] == "re":
                r = pymupdf.Rect(item[1]).normalize()
            elif item[0] == "qu":
                r = item[1].rect
            else:
                continue
            if not r.y0 - 1 <= mid <= r.y1 + 1:
                continue
            if r.width <= 3 and r.x0 >= end - 1:                               # a vertical rule to the right
                limit = min(limit, r.x0 - 1)
            elif r.height > 3 and r.x0 <= end and end - 1 < r.x1 < page.rect.x1 - 1:
                limit = min(limit, r.x1 - 1)                                   # the box the text sits in
    return limit


def _rest(words: list[_Word], after: int, last: _Word, span: dict[str, Any], spans: list[dict[str, Any]]) -> list[_Word]:
    """The words after a place on the same line, in the same style: they move with it."""
    out: list[_Word] = []
    for w in words[after:]:
        if w.row != last.row or w.line != last.line:
            break
        other = _span_of(w, spans)
        if other is None or _style(other) != _style(span):
            break
        out.append(w)
    return out


@dataclass
class _Page:
    """A page being planned: what every place on it needs."""

    page: Any
    number: int
    words: list[_Word]
    spans: list[dict[str, Any]]
    faces: _Faces
    #: Every word some replacement changes: a line's other words are drawn again only up to the next one.
    claimed: set[int] = field(default_factory=set)
    #: Per line, how far the replacements so far have moved what follows them, and up to which word.
    shift: dict[tuple[int, int], tuple[float, int]] = field(default_factory=dict)

    def moved(self, index: int) -> float:
        """How far earlier replacements on its line have moved word `index`."""
        by, until = self.shift.get(self.words[index].line, (0.0, -1))
        return by if index < until else 0.0


def _segment(pg: _Page, p: Pair, first: int, last: int, text: str, squeeze: bool,
             notes: list[str]) -> tuple[_Edit, tuple[float, int]]:
    """Words `first` to `last` (not included), all on one line, become `text` ("" removes them).
    Returns the edit, and how far what follows it on the line has moved, up to which word."""
    import pymupdf

    core = pg.words[first:last]
    old = " ".join(w.text for w in core)
    span = _span_of(core[0], pg.spans)
    if span is None or abs(span["dir"][0] - 1) > 0.01 or pg.page.rotation:
        raise DocumentError(f'"{old}" on page {pg.number} is rotated text; it cannot be changed')
    face, same = pg.faces.pick(span, text)
    if not same and text:
        notes.append(f'the new text is set in a standard font: "{str(span["font"]).split("+")[-1]}" '
                     "is not installed here")
    size = float(span["size"])
    shift = pg.moved(first)
    x, core_end = core[0].rect.x0 + shift, core[-1].rect.x1 + shift
    width = pg.faces.width(face, text, size)
    # Alone on its line and centred on the page: it stays centred.
    centre = pg.page.rect.x0 + pg.page.rect.width / 2
    centred = bool(text) and (sum(w.row == core[0].row for w in pg.words) == len(core)
                              and abs((x + core_end) / 2 - centre) < 2 and x - pg.page.rect.x0 > 40)
    # The words after it on the line, in its style: they move with it, up to the next replacement.
    tail = [] if centred else _rest(pg.words, last, core[-1], span, pg.spans)
    try:               # they are drawn again: the font must have their letters
        if tail and (not same or pg.faces.pick(span, " ".join(w.text for w in tail))[0] != face):
            tail = []
    except DocumentError:
        tail = []
    moves = abs(x + width - core_end) > 0.5 or bool(shift)
    rest = [w for k, w in enumerate(tail, last) if moves and not pg.claimed.intersection(range(last, k + 1))]
    line_end = (tail[-1] if tail else core[-1]).rect.x1 + shift
    if width > core_end - x + 0.5:
        if centred:
            room = max(w.rect.x1 for w in pg.words) - min(w.rect.x0 for w in pg.words)
        else:
            mid = (core[0].rect.y0 + core[0].rect.y1) / 2
            limit = _room(pg.page, pg.words, last + len(tail), core[-1].row, line_end - shift, mid, size)
            room = limit - (line_end - core_end) - x
        if width > room:
            if not squeeze or room / width < MIN_SCALE:
                raise DocumentError(f'"{text}" does not fit where "{old}" was on page {pg.number}')
            size, width = size * room / width, room
            notes.append("some new text is set slightly smaller, to fit its space")
    if centred:
        x = centre - width / 2
    # With nothing drawn, what follows starts where the old words did.
    moved = x + width - core[-1].rect.x1 if text or not tail else x - tail[0].rect.x0
    end = (rest[-1] if rest else core[-1]).rect.x1
    edit = _Edit(p, pymupdf.Rect(core[0].rect.x0, min(w.rect.y0 for w in core + rest),
                                 end, max(w.rect.y1 for w in core + rest)),
                 baseline=float(span["origin"][1]), size=size,
                 color=tuple(((int(span.get("color", 0)) >> s) & 255) / 255 for s in (16, 8, 0)), face=face)
    at = x
    for word in text.split():
        edit.draw.append((at, word))
        at += pg.faces.width(face, word + " ", size)
    edit.draw += [(w.rect.x0 + moved, w.text) for w in rest]
    right = max([end, x + width] + [d + pg.faces.width(face, t, size) for d, t in edit.draw])
    edit.mask = pymupdf.Rect(min(x, edit.wipe.x0) - 3, edit.wipe.y0 - 3, right + 3, edit.wipe.y1 + 3)
    if text.strip():
        edit.ink = pymupdf.Rect(x, edit.baseline - 0.6 * size, x + width, edit.baseline + 0.1 * size)
    return edit, ((moved, last + len(tail)) if tail else (0.0, -1))


def _place(pg: _Page, p: Pair, indices: list[int], text: str, notes: list[str]) -> list[_Edit]:
    """The edits that turn the words at `indices` (reading order) into `text`: one per line they are on."""
    runs: list[list[int]] = [[indices[0]]]
    for k in indices[1:]:
        if k == runs[-1][-1] + 1 and pg.words[k].row == pg.words[k - 1].row:
            runs[-1].append(k)
        else:
            runs.append([k])
    said = " ".join(pg.words[k].text for k in indices)
    if len(runs) > 2:
        raise DocumentError(f'"{said}" is split over three lines on page {pg.number}; it cannot be changed there')
    if len(runs) == 2 and pg.words[runs[1][0]].row <= pg.words[runs[0][0]].row:
        raise DocumentError(f'the words of "{said}" are not together on page {pg.number}')
    spans = [(r[0], r[-1] + 1) for r in runs]
    lines = [pg.words[a].line for a, _b in spans]
    made: list[_Edit] = []
    shifts: list[tuple[float, int]] = []
    if len(spans) == 1:
        edit, moved = _segment(pg, p, *spans[0], text, True, notes)
        made, shifts = [edit], [moved]
    else:
        # Wrapped onto a second line: as many of the new words as fit stay on the first.
        new, error = text.split(), None
        for squeeze in (False, True):
            for k in range(len(new), -1, -1):
                tried: list[str] = []
                try:
                    one, a = _segment(pg, p, *spans[0], " ".join(new[:k]), squeeze, tried)
                    two, b = _segment(pg, p, *spans[1], " ".join(new[k:]), squeeze, tried)
                except DocumentError as exc:
                    error = error or exc
                    continue
                made, shifts = [one, two], [a, b]
                notes += tried
                break
            if made:
                break
        if not made:
            raise error or DocumentError(f'"{text}" does not fit on page {pg.number}')
    for line, moved in zip(lines, shifts, strict=False):
        pg.shift[line] = moved
    made[0].says = text
    return made


def _rules(page: Any) -> list[Any]:
    """The page's vertical rules: thin lines and rectangles, and the sides of stroked boxes."""
    import pymupdf

    out = []
    for d in page.get_drawings():
        stroked = "s" in str(d.get("type") or "")
        for item in d.get("items", []):
            if item[0] == "l":
                r = pymupdf.Rect(item[1], item[2]).normalize()
            elif item[0] == "re":
                r = pymupdf.Rect(item[1]).normalize()
            else:
                continue
            if r.width <= 3 and r.height >= 8:
                out.append(r)
            elif stroked and r.height >= 8 and r.width >= 20:      # a box drawn as one rectangle
                out += [pymupdf.Rect(r.x0, r.y0, r.x0, r.y1), pymupdf.Rect(r.x1, r.y0, r.x1, r.y1)]
    return out


def _cell_beside(page: Any, words: list[_Word], word: _Word) -> Any:
    """The empty table cell to the right of `word`'s, from the ruled lines either side of it, or None."""
    import pymupdf

    mid = (word.rect.y0 + word.rect.y1) / 2
    right = sorted((r for r in _rules(page) if r.y0 - 1 <= mid <= r.y1 + 1 and r.x0 >= word.rect.x1 - 1),
                   key=lambda r: r.x0)
    if not right:
        return None
    first = right[0]
    beyond = next((r for r in right if r.x0 > first.x1 + 20), None)
    if beyond is None:
        return None
    cell = pymupdf.Rect(first.x1, max(first.y0, beyond.y0), beyond.x0, min(first.y1, beyond.y1))
    if any(cell.contains(pymupdf.Point((w.rect.x0 + w.rect.x1) / 2, (w.rect.y0 + w.rect.y1) / 2)) for w in words):
        return None
    return cell


def _addition(pg: _Page, p: Pair, indices: list[int], text: str, notes: list[str]) -> list[_Edit]:
    """`text` added after the words at `indices`: below them, in the empty cell beside them, or after them."""
    import pymupdf

    first, last = pg.words[indices[0]], pg.words[indices[-1]]
    span = _span_of(last, pg.spans)
    if span is None:
        raise DocumentError(f'"{last.text}" on page {pg.number} cannot be placed after')
    cell = None if p.below else _cell_beside(pg.page, pg.words, last)
    if not p.below and cell is None:
        return _place(pg, p, [indices[-1]], f"{last.text} {text}", notes)        # on the same line
    style = span
    if cell is not None:
        # The cell's text looks like the other values in its column, not like the label beside it.
        column = [w for w in pg.words if cell.x0 <= w.rect.x0 < cell.x1 and w.row != last.row]
        near = min(column, key=lambda w: abs(w.rect.y0 - last.rect.y0), default=None)
        style = (_span_of(near, pg.spans) if near is not None else None) or span
    face, same = pg.faces.pick(style, text)
    if not same:
        notes.append(f'the new text is set in a standard font: "{str(style["font"]).split("+")[-1]}" is not installed here')
    size = float(style["size"])
    width = pg.faces.width(face, text, size)
    if cell is not None:
        x, baseline = cell.x0 + max(2.0, first.rect.x0 - _left_rule(pg, first)), float(span["origin"][1])
        room = cell.x1 - 2 - x
    else:
        x, baseline = first.rect.x0, float(span["origin"][1]) + 1.3 * float(span["size"])
        room = max(w.rect.x1 for w in pg.words) - x
        line = pymupdf.Rect(x, baseline - 0.8 * size, x + min(width, room), baseline + 0.3 * size)
        if not pg.page.rect.contains(line) or any(line.intersects(w.rect) for w in pg.words) or any(
                line.intersects(r) for r in _rules(pg.page)):
            raise DocumentError(f'there is no blank line below "{" ".join(w.text for w in (first, last))}" on page '
                                f"{pg.number} to add the text to; a PDF cannot move its content down")
    if width > room:
        if room <= 0 or room / width < MIN_SCALE:
            raise DocumentError(f'"{text}" does not fit {"in the cell beside" if cell is not None else "below"} '
                                f'"{last.text}" on page {pg.number}')
        size, width = size * room / width, room
        notes.append("some new text is set slightly smaller, to fit its space")
    edit = _Edit(p, None, baseline=baseline, size=size, face=face,
                 color=tuple(((int(style.get("color", 0)) >> s) & 255) / 255 for s in (16, 8, 0)))
    at = x
    for word in text.split():
        edit.draw.append((at, word))
        at += pg.faces.width(face, word + " ", size)
    edit.ink = pymupdf.Rect(x, baseline - 0.6 * size, x + width, baseline + 0.1 * size)
    edit.mask = pymupdf.Rect(x - 3, baseline - size - 3, x + width + 3, baseline + 0.4 * size + 3)
    edit.says, edit.behind = text, last.rect
    return [edit]


def _left_rule(pg: _Page, word: _Word) -> float:
    """Where the cell `word` is in starts: the ruled line to its left, else the word itself."""
    mid = (word.rect.y0 + word.rect.y1) / 2
    left = [r.x1 for r in _rules(pg.page) if r.y0 - 1 <= mid <= r.y1 + 1 and r.x1 <= word.rect.x0 + 1]
    return max(left, default=word.rect.x0)


def _plan(page: Any, number: int, wanted: list[Pair], faces: _Faces, found: dict[Pair, list[tuple[str, str]]],
          notes: list[str], covered: set[Pair], bad: dict[Pair, DocumentError]) -> list[_Edit]:
    """The edits for one page. A place that cannot be changed goes into `bad`, for its pair."""
    import pymupdf

    tp = page.get_textpage(flags=pymupdf.TEXTFLAGS_WORDS & ~pymupdf.TEXT_PRESERVE_LIGATURES)
    words = _words(page, tp)
    if not words:
        return []
    # Reading order first; then drawing order, where a table cell's lines stay together.
    orders = [list(range(len(words))), sorted(range(len(words)), key=lambda k: words[k].drawn)]
    finders = [Finder([words[k].text for k in order]) for order in orders]
    hits: list[tuple[list[int], str, Pair]] = []
    claimed: set[int] = set()
    for p in wanted:
        for order, finder in zip(orders, finders, strict=True):
            got = [(sorted(order[j] for j in range(h.start, h.end)), h) for h in finder.hits(p)]
            got = [(ix, h) for ix, h in got if not claimed.intersection(ix)]
            for ix, h in got:
                hits.append((ix, h.text, p))
                claimed.update(ix)
                found[p].append(finder.place(h))
            # shortcut: a phrase found in reading order anywhere on the page is not looked for in drawing
            # order elsewhere on it; look in both and merge if a page has it once whole and once split.
            if got or p in finders[0].covered:
                break
    covered |= finders[0].covered
    if not hits:
        return []
    scan = _is_scan(page)
    pg = _Page(page, number, words, _spans(page, tp), faces, claimed=claimed)
    edits: list[_Edit] = []
    said: list[str] = []
    for ix, text, p in sorted(hits, key=lambda hit: hit[0][0]):     # in reading order: one on a line moves the next
        if p in bad:
            continue
        if scan:
            bad[p] = DocumentError(f"page {number} is a scanned picture: its words cannot be changed")
        elif any(unicodedata.bidirectional(c) in ("R", "AL") or unicodedata.category(c) in ("Mn", "Mc") for c in text):
            bad[p] = DocumentError(f'"{text}" is in a script that cannot be placed in a PDF yet')
        else:
            try:
                edits += _addition(pg, p, ix, text, said) if p.added else _place(pg, p, ix, text, said)
            except DocumentError as exc:
                bad[p] = exc
    notes += [n for n in dict.fromkeys(said) if n not in notes]
    edits = [e for e in edits if e.pair not in bad]
    _anchor(page, edits)
    return edits


def _anchor(page: Any, edits: list[_Edit]) -> None:
    """For each edit, the text drawn just before and just after its old words (in the page's drawing order)."""
    drawn: list[list[tuple[float, float]]] = []          # per text object, where each letter starts
    last = None
    for span in page.get_texttrace():
        if span.get("seqno") != last:
            drawn.append([])
            last = span.get("seqno")
        drawn[-1] += [(float(c[2][0]), float(c[2][1])) for c in span.get("chars", [])]

    def wiped(at: tuple[float, float]) -> _Edit | None:
        return next((e for e in edits if e.wipe is not None
                     and e.wipe.x0 - 0.5 <= at[0] <= e.wipe.x1 and e.wipe.y0 <= at[1] <= e.wipe.y1 + 1), None)

    def kept(letters: list[tuple[float, float]]) -> bool:
        """Still there afterwards, starting where it did: its first letter is not removed. (A whole
        line can be one piece of text; what is left of it is still drawn before what follows.)"""
        return bool(letters) and wiped(letters[0]) is None

    for e in edits:
        if e.behind is not None:
            # An addition goes after the text it follows: in the same piece, or the next one.
            r = e.behind
            mine = [k for k, letters in enumerate(drawn)
                    if any(r.x0 - 0.5 <= x <= r.x1 and r.y0 - 1 <= y <= r.y1 + 1 for x, y in letters)]
            if mine:
                e.placed = True
                e.before = next((letters[0] for letters in reversed(drawn[:mine[-1] + 1]) if kept(letters)), None)
                e.after = next((letters[0] for letters in drawn[mine[-1] + 1:] if kept(letters)), None)
            continue
        mine = [k for k, letters in enumerate(drawn) if any(wiped(at) is e for at in letters)]
        if not mine:
            continue                                     # text inside a form: it stays drawn last
        e.placed = True
        first, final = mine[0], mine[-1]
        e.before = next((letters[0] for letters in reversed(drawn[:first + 1]) if kept(letters)), None)
        e.after = next((letters[0] for letters in drawn[final + 1:] if kept(letters)), None)


def _apply(page: Any, edits: list[_Edit], faces: _Faces, in_order: bool) -> None:

    wipes = [e.wipe for e in edits if e.wipe is not None]
    for wipe in wipes:
        # Inset: a rectangle that touches the next line's letters would take them too.
        page.add_redact_annot(wipe + (0.2, 1.0, -0.2, -1.0), fill=False)
    if wipes:
        page.apply_redactions(images=KEEP, graphics=KEEP)
    if not page.is_wrapped:
        page.wrap_contents()          # now, or the first insert does it and shifts the list of streams
    for e in edits:
        name = faces.embed(page, e.face)
        known = set(page.get_contents())
        for x, word in e.draw:                       # word by word: no space glyphs, the gaps are the spaces
            page.insert_text((x, e.baseline), word, fontname=name, fontsize=e.size, color=e.color)
        e.streams = [x for x in page.get_contents() if x not in known]
    if in_order:
        _reorder(page, edits)


def _reorder(page: Any, edits: list[_Edit]) -> None:
    """Move what draws the new words to where the old words were drawn. Anything unexpected
    leaves them where they are: drawn last, so read last, but right."""
    import pymupdf

    doc = page.parent
    ours = {x for e in edits for x in e.streams}
    main = [x for x in page.get_contents() if x not in ours]
    if not main:
        return
    data = b"\n".join(doc.xref_stream(x) for x in main)
    to_page = page.transformation_matrix

    def on_page(x: float, y: float) -> tuple[float, float]:
        at = pymupdf.Point(x, y) * to_page
        return float(at.x), float(at.y)

    objects = text_objects(data, on_page)
    if objects is None:
        return

    def at(origin: tuple[float, float]) -> TextObject | None:
        near = [o for o in objects if abs(o.origin[0] - origin[0]) < 0.6 and abs(o.origin[1] - origin[1]) < 0.6]
        return near[-1] if near else None

    inserts: list[tuple[int, Matrix, bytes]] = []
    moved: set[int] = set()
    for e in edits:
        if not e.placed or not e.streams:
            continue
        box = (e.mask.x0 + 3, e.mask.y0 + 3, e.mask.x1 - 3, e.mask.y1 - 3)
        # After the text drawn before it, or before the text drawn after it: whichever place shows it
        # (a label in another table cell has that cell's clip).
        prior = at(e.before) if e.before is not None else None
        later = at(e.after) if e.after is not None else None
        if e.before is None:
            where: tuple[int, Matrix] | None = (0, IDENTITY)
        elif prior is not None and prior.shows(box):
            where = (prior.end, prior.ctm)
        elif later is not None and later.shows(box):
            where = (later.start, later.ctm)
        else:
            where = None
        if where is None:
            continue
        inserts.append((where[0], where[1], b"\n".join(doc.xref_stream(x) for x in e.streams)))
        moved.update(e.streams)
    merged = splice(data, inserts) if inserts else None
    if merged is None:
        return
    doc.update_stream(main[0], merged)
    keep = [main[0]] + [x for x in page.get_contents() if x not in main and x not in moved]
    doc.xref_set_key(page.xref, "Contents", "[" + " ".join(f"{x} 0 R" for x in keep) + "]")


def _info(doc: Any, wanted: list[Pair], out: Outcome) -> None:
    """The file's properties (author, title): the old words are there too."""
    meta = dict(doc.metadata or {})
    changed = False
    for name in ("title", "author", "subject", "keywords"):
        words = str(meta.get(name) or "").split()
        if not words:
            continue
        for p in wanted:
            for h in sorted(Finder(words).hits(p), key=lambda h: -h.start):
                words[h.start:h.end] = [h.text]
                out.add(p, "the file's properties")
                changed = True
        meta[name] = " ".join(words)
    if changed:
        doc.set_metadata(meta)
        doc.del_xml_metadata()        # the XMP copy would still say the old words


def _count(words: list[str], phrase: str) -> int:
    want = [key(w) for w in phrase.split()]
    keys = [key(w) for w in words]
    return sum(keys[i:i + len(want)] == want for i in range(len(keys) - len(want) + 1)) if want else 0


class _Hidden(DocumentError):
    """The new words are on the page but cannot be seen (clipped where they were put)."""


def _verify(src: Path, dst: Path, masks: dict[int, list[Any]], inks: dict[int, list[Any]],
            drawn: dict[int, dict[str, int]]) -> None:
    """The copy against the original, or DocumentError."""
    import pymupdf

    a, b = pymupdf.open(str(src)), pymupdf.open(str(dst))
    try:
        if a.page_count != b.page_count:
            raise DocumentError(f"the copy has {b.page_count} pages, the original {a.page_count}")
        for i in range(a.page_count):
            if len(a[i].get_images(full=True)) != len(b[i].get_images(full=True)):
                raise DocumentError(f"page {i + 1} of the copy lost a picture")
            for ink in inks.get(i, []):
                seen = b[i].get_pixmap(dpi=96, clip=ink, colorspace=pymupdf.csGRAY, alpha=False).samples
                if len(set(seen)) < 2:
                    raise _Hidden(f"the new text on page {i + 1} of the copy cannot be seen")
            for page in (a[i], b[i]):
                for m in masks.get(i, []):
                    page.draw_rect(m, color=None, fill=(1, 1, 1))
            one = a[i].get_pixmap(dpi=CHECK_DPI, colorspace=pymupdf.csGRAY, alpha=False).samples
            two = b[i].get_pixmap(dpi=CHECK_DPI, colorspace=pymupdf.csGRAY, alpha=False).samples
            if one != two:
                off = sum(1 for x, y in zip(one, two, strict=False) if abs(x - y) > CHECK_GREY)
                if len(one) != len(two) or off > max(12, len(one) // 4000):
                    raise DocumentError(f"page {i + 1} of the copy changed outside the replaced text")
        # Read back in the order the page draws its text, which is the order Atlas's reader gives
        # it in. Not with that reader (pypdfium): it is not safe to use from two threads, and the
        # ingest worker is using it (an access violation, 2026-11-15).
        for i, phrases in drawn.items():
            words = [str(w[4]) for w in b[i].get_text("words", sort=False)]
            for phrase, n in phrases.items():
                if phrase and _count(words, phrase) < n:
                    raise DocumentError(f'"{phrase}" does not read back from page {i + 1} of the copy')
    finally:
        a.close()
        b.close()


def replace_pdf(src: Path, dst: Path, wanted: list[Pair], pages: set[int] | None = None) -> Outcome:
    try:
        return _replace(src, dst, wanted, pages, in_order=True)
    except _Hidden:
        return _replace(src, dst, wanted, pages, in_order=False)


def _replace(src: Path, dst: Path, wanted: list[Pair], pages: set[int] | None, in_order: bool) -> Outcome:
    import pymupdf

    doc = pymupdf.open(str(src))
    try:
        if doc.needs_pass:
            raise DocumentError("it is password-protected")
        scope = [i for i in range(doc.page_count) if pages is None or i + 1 in pages]
        if not scope:
            raise DocumentError(f"it has {doc.page_count} pages; none of the pages asked for")
        out, faces = Outcome(), _Faces()
        everywhere = Finder([w for i in scope for w in str(doc[i].get_text("text")).split()])
        where = "" if pages is None else f" on page{'s' if len(scope) > 1 else ''} " + ", ".join(str(i + 1) for i in scope)

        def attempt(pairs: list[Pair]) -> tuple[dict[int, list[_Edit]], dict[Pair, DocumentError]]:
            """The edits for these pairs, nothing applied yet, and the pairs that cannot be made."""
            found: dict[Pair, list[tuple[str, str]]] = {p: [] for p in pairs}
            covered: set[Pair] = set()
            bad: dict[Pair, DocumentError] = {}
            out.notes.clear()
            plan = {i: edits for i in scope
                    if (edits := _plan(doc[i], i + 1, pairs, faces, found, out.notes, covered, bad))}
            for p, why in problems(found, everywhere, covered).items():
                bad.setdefault(p, why if isinstance(why, Ambiguous) or not where else
                               DocumentError(str(why).replace(" was not found.", f" was not found{where}.", 1)))
            return plan, bad

        plan, out.skipped = settle(wanted, attempt)
        drawn: dict[int, dict[str, int]] = {}
        for i, edits in plan.items():
            _apply(doc[i], edits, faces, in_order)
            for e in edits:
                if e.says is None:
                    continue                 # the second line of a phrase already counted
                out.add(e.pair, f"page {i + 1}")
                drawn.setdefault(i, {})[e.says] = drawn.get(i, {}).get(e.says, 0) + 1
        pictures = sum(1 for i in plan for info in doc[i].get_image_info() if min(info["width"], info["height"]) >= 64)
        if pictures:
            out.notes.append(f"{pictures} picture{'s' if pictures > 1 else ''} on the changed pages may show the old "
                             "text too; pictures are not changed")
        if doc.get_sigflags() in (1, 3):
            out.notes.append("the original is digitally signed; the copy's signature is no longer valid")
        _info(doc, [p for p in wanted if not p.added and " ".join(p.old) not in dict(out.skipped)], out)
        doc.save(str(dst), garbage=4, deflate=True)
    finally:
        doc.close()
    _verify(src, dst, {i: [e.mask for e in edits] for i, edits in plan.items()},
            {i: [e.ink for e in edits if e.ink is not None] for i, edits in plan.items()}, drawn)
    return out


__all__ = ["font_key", "replace_pdf", "system_fonts"]
