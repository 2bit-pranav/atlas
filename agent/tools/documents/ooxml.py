"""A Word, Excel or PowerPoint file's words changed in place.

These files are zips of XML. Text sits in a few kinds of element, grouped by a
container: a paragraph's runs, a shared string's runs. A phrase is found in a
container's joined text and written back into the elements that held it: the
new words go into the first of them, the old words are cut from the others, so
every run keeps its own formatting. Every other byte of the file, pictures,
charts, styles and macros included, is copied as it is. The whole per-format
knowledge is the table `UNITS`.

python-docx and openpyxl are not used: openpyxl rebuilds a workbook from what
it understood of it, and python-docx does not reach text boxes or footnotes.

Where a phrase may run across containers. In a document's body two paragraphs
follow each other (a table's "Roll no" cell, then its "33" cell), so context may
sit in the one before; an Excel shared string says nothing about the next.

An addition goes into the empty table cell beside the old words, or into a new
paragraph after theirs (a copy of it, so it looks the same) when the new text
has a line break after the old, or else after them in their run. A workbook's
cells are not added to here: `edit_file` sets a cell by its address.

Also changed, so the file agrees with itself: the properties (author, title),
and an Excel table's column names, which must equal its header cells.
Never changed: numbers, formulas, sheet names, field codes, deleted (tracked)
text.

Checked before the copy is kept: it opens, every part that was not changed is
byte-for-byte the original, and the changed parts have the same elements.
"""

from __future__ import annotations

import hashlib
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agent.tools.documents.base import DocumentError
from agent.tools.documents.replace import GAP, Finder, Outcome, Pair, problems, settle

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"

#: container -> (its text element, whether the next container continues the text).
UNITS: dict[str, tuple[str, bool]] = {
    f"{{{W}}}p": (f"{{{W}}}t", True),          # a Word paragraph and its runs
    f"{{{A}}}p": (f"{{{A}}}t", True),          # a paragraph in a slide, a chart, a text box
    f"{{{S}}}si": (f"{{{S}}}t", False),        # an Excel shared string
    f"{{{S}}}is": (f"{{{S}}}t", False),        # ... an inline one
    f"{{{S}}}text": (f"{{{S}}}t", False),      # ... a cell comment
}
#: Elements that stand for white space between two text elements.
BREAKS = {f"{{{W}}}tab", f"{{{W}}}br", f"{{{W}}}cr", f"{{{A}}}br"}
#: Text under these is not the text shown: phonetic guides.
SKIPPED = {f"{{{S}}}rPh"}
#: Attributes that repeat a cell's text and must agree with it.
NAMES = {f"{{{S}}}tableColumn": "name"}
#: Parts with no text of the user's: styles, themes, settings, layouts.
_NOT_TEXT = re.compile(r"(?:^\[Content_Types\]\.xml$|/_rels/|^_rels/|/theme/|styles\.xml$|[sS]ettings\.xml$|"
                       r"fontTable\.xml$|numbering\.xml$|^xl/workbook\.xml$|calcChain\.xml$|pivotCacheRecords|"
                       r"/slideMasters/|/slideLayouts/|^customXml/itemProps|printerSettings)")
#: Parts read whole as text: each leaf element is a container of its own.
_LEAVES = re.compile(r"^(?:docProps/(?:core|app|custom)\.xml|customXml/item\d+\.xml)$")
#: In docProps/app.xml only these are the user's words (the rest names the program and its parts).
_APP = ("}Company", "}Manager")
MAX_BYTES = 512 * 1024 * 1024


@dataclass
class _Piece:
    """One element's text, or one attribute's: where words are read from and written to."""

    el: Any
    attr: str | None = None

    @property
    def text(self) -> str:
        return (self.el.get(self.attr) if self.attr else self.el.text) or ""

    @text.setter
    def text(self, value: str) -> None:
        if self.attr:
            self.el.set(self.attr, value)
            return
        self.el.text = value
        # Word and Excel drop a text element's outer spaces without this; DrawingML keeps them
        # anyway and does not declare the attribute.
        if value != value.strip() and not self.el.tag.startswith(f"{{{A}}}"):
            self.el.set(XML_SPACE, "preserve")


@dataclass
class _Unit:
    """A container: its pieces in order (None is a tab or line break), and whether it counts."""

    pieces: list[_Piece | None]
    joins: bool
    #: A fallback copy of a text box (mc:Fallback): changed too, counted once.
    shadow: bool = False
    #: The container element (a paragraph), for an addition beside or after it.
    el: Any = None

    @property
    def text(self) -> str:
        return "".join(" " if p is None else p.text for p in self.pieces)

    def insert(self, at: int, new: str) -> None:
        """`new` after character `at` of the joined text, in the piece that holds that character."""
        pos = 0
        for piece in self.pieces:
            text = " " if piece is None else piece.text
            if piece is not None and pos < at <= pos + len(text):
                piece.text = text[:at - pos] + new + text[at - pos:]
                return
            pos += len(text)

    def put(self, start: int, end: int, new: str) -> None:
        """Characters `start` to `end` of the joined text become `new`, in the first piece that held them."""
        pos, placed = 0, False
        for piece in self.pieces:
            text = " " if piece is None else piece.text
            a, b = max(start, pos), min(end, pos + len(text))
            if piece is not None and a < b:
                piece.text = text[:a - pos] + ("" if placed else new) + text[b - pos:]
                placed = True
            pos += len(text)


def _run_like(paragraph: Any, text: str, plain: bool) -> Any:
    """A run with `text`, formatted like the paragraph's first run with text (not bold when `plain`)."""
    from copy import deepcopy

    ns = paragraph.tag.split("}")[0] + "}"
    source = next((r for r in paragraph.iter(f"{ns}r") if r.find(f"{ns}t") is not None), None)
    run = deepcopy(source) if source is not None else paragraph.makeelement(f"{ns}r", {})
    for child in list(run):
        if child.tag != f"{ns}rPr":
            run.remove(child)
    props = run.find(f"{ns}rPr")
    if plain and props is not None:
        for tag in ("b", "bCs"):
            for el in props.findall(f"{ns}{tag}"):
                props.remove(el)
        props.attrib.pop("b", None)                              # DrawingML keeps bold as an attribute
    t = run.makeelement(f"{ns}t", {})
    t.text = text
    if text != text.strip() and ns == f"{{{W}}}":
        t.set(XML_SPACE, "preserve")
    run.append(t)
    return run


def _add(unit: _Unit, end: int, text: str, below: bool) -> str:
    """`text` added after character `end` of the unit: below, in the empty cell beside, or after it.
    Returns where, for the result, or "" when only the same line could take it."""
    from copy import deepcopy

    p = unit.el
    ns = p.tag.split("}")[0] + "}"
    if below:
        copy = deepcopy(p)
        for child in list(copy):
            if child.tag != f"{ns}pPr":
                copy.remove(child)
        copy.append(_run_like(p, text, plain=False))
        p.addnext(copy)
        return "below"
    cell = p.getparent()
    if cell is not None and cell.tag == f"{{{W}}}tc":
        beside = cell.getnext()
        while beside is not None and beside.tag != f"{{{W}}}tc":
            beside = beside.getnext()
        if beside is not None and not "".join(beside.itertext()).strip():
            target = beside.find(f"{{{W}}}p")
            if target is None:
                target = beside.makeelement(f"{{{W}}}p", {})
                beside.append(target)
            target.append(_run_like(p, text, plain=True))
            return "beside"
    unit.insert(end, " " + text)
    return ""


def _owner(node: Any, containers: set[str]) -> Any:
    return next((a for a in node.iterancestors() if a.tag in containers), None)


def _units(root: Any, name: str) -> list[_Unit]:
    if _LEAVES.match(name):
        return [_Unit([_Piece(el)], False) for el in root.iter()
                if isinstance(el.tag, str) and len(el) == 0 and (el.text or "").strip()
                and (not name.endswith("app.xml") or el.tag.endswith(_APP))]
    containers = set(UNITS)
    out: list[_Unit] = []
    for el in root.iter(*containers):
        text_tag, joins = UNITS[el.tag]
        pieces: list[_Piece | None] = []
        for node in el.iter(text_tag, *BREAKS):
            if _owner(node, containers) is not el:
                continue                                    # a text box's paragraph inside this one
            if node.tag in BREAKS:
                pieces.append(None)
            elif not any(a.tag in SKIPPED for a in node.iterancestors()):
                pieces.append(_Piece(node))
        if any(p is not None for p in pieces):
            shadow = any(a.tag == f"{{{MC}}}Fallback" for a in el.iterancestors())
            out.append(_Unit(pieces, joins, shadow, el))
    for tag, attr in NAMES.items():
        out += [_Unit([_Piece(el, attr)], False) for el in root.iter(tag) if el.get(attr)]
    return out


def _where(name: str) -> str:
    """A part's name as a person would say it."""
    for pattern, said in ((r"^word/document", ""), (r"^word/header", "a header"), (r"^word/footer", "a footer"),
                          (r"^word/(?:foot|end)notes", "a footnote"), (r"comments", "a comment"),
                          (r"/charts?/", "a chart"), (r"/diagrams/", "a diagram"), (r"/drawings/", "a text box"),
                          (r"^xl/tables/", "a table header"), (r"^xl/", "cells"),
                          (r"^(?:docProps|customXml)/", "the file's properties")):
        if re.search(pattern, name):
            return said
    m = re.match(r"^ppt/(slides|notesSlides)/\D*(\d+)", name)
    return f"{'slide' if m[1] == 'slides' else 'the notes of slide'} {m[2]}" if m else ""


def _change(root: Any, name: str, wanted: list[Pair], out: Outcome, found: dict[Pair, list[tuple[str, str]]],
            everything: list[str], covered: set[Pair], bad: dict[Pair, DocumentError]) -> bool:
    """Apply the pairs to one part; returns whether it changed."""
    units = _units(root, name)
    words: list[str] = []
    at: list[tuple[int, int, int] | None] = []           # per word: (unit, start, end), None for a gap
    for u, unit in enumerate(units):
        if words and not (unit.joins and units[u - 1].joins):
            words.append(GAP)
            at.append(None)
        for m in re.finditer(r"\S+", unit.text):
            words.append(m.group())
            at.append((u, m.start(), m.end()))
    properties = _where(name) == "the file's properties"
    if not properties:
        everything += [*words, GAP]
    finder = Finder(words)
    puts: list[tuple[int, int, int, str]] = []
    adds: list[tuple[int, int, Pair]] = []
    for p in wanted:
        for h in finder.hits(p):
            spots = [at[k] for k in range(h.start, h.end)]
            if any(s is None for s in spots) or len({s[0] for s in spots if s}) != 1:
                bad.setdefault(p, DocumentError(f'"{" ".join(words[h.start:h.end])}" runs across two paragraphs; '
                                                "it cannot be changed there"))
                continue
            first, final = spots[0], spots[-1]
            assert first is not None and final is not None
            if p.added:
                if units[first[0]].el is None or units[first[0]].el.tag.startswith(f"{{{S}}}"):
                    bad.setdefault(p, DocumentError("text is not added to a workbook's cells here; set the "
                                                    "cell with edit_file, old=[\"B4\"] (its address)"))
                    continue
                adds.append((first[0], final[2], p))
                if not units[first[0]].shadow:
                    out.add(p, _where(name))
                    found[p].append(finder.place(h))
                continue
            # The punctuation at its ends stays in the runs it is in, with their formatting.
            puts.append((first[0], first[1] + h.keep[0], final[2] - h.keep[1], h.inner))
            if units[first[0]].shadow:
                continue
            out.add(p, _where(name))
            if not properties:                           # the properties alone do not make a pair found
                found[p].append(finder.place(h))
    covered |= finder.covered
    for u, start, end, text in sorted(puts, key=lambda put: (put[0], -put[1])):    # from the end: offsets stay true
        units[u].put(start, end, text)
    for u, end, p in sorted(adds, key=lambda a: (a[0], -a[1])):
        _add(units[u], end, p.added, p.below)
    return bool(puts or adds)


def _shape(root: Any) -> list[str]:
    return [el.tag for el in root.iter() if isinstance(el.tag, str)]


def _pass(zin: zipfile.ZipFile, wanted: list[Pair]) -> tuple[tuple[Outcome, dict[str, bytes]], dict[Pair, DocumentError]]:
    """Every part with the pairs applied, in memory: ((the outcome, the changed parts), the problems)."""
    import lxml.etree as etree

    parser = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False)
    out = Outcome()
    found: dict[Pair, list[tuple[str, str]]] = {p: [] for p in wanted}
    everything: list[str] = []
    covered: set[Pair] = set()
    bad: dict[Pair, DocumentError] = {}
    changed: dict[str, bytes] = {}
    for info in zin.infolist():
        name = info.filename
        if not name.endswith(".xml") or _NOT_TEXT.search(name):
            continue
        data = zin.read(name)
        if name.startswith("xl/worksheets/") and b"inlineStr" not in data:
            continue                             # a sheet's text is in the shared strings
        try:
            root = etree.fromstring(data, parser)
        except etree.XMLSyntaxError:
            continue
        before = _shape(root)
        if not _change(root, name, wanted, out, found, everything, covered, bad):
            continue
        if not any(p.added for p in wanted) and _shape(root) != before:
            raise DocumentError(f"changing {name} would alter the file's structure")
        standalone = True if b'standalone="yes"' in data[:200] else None
        changed[name] = etree.tostring(root.getroottree(), xml_declaration=True, encoding="UTF-8",
                                       standalone=standalone)
    return (out, changed), {**problems(found, Finder(everything), covered), **bad}


def replace_ooxml(src: Path, dst: Path, wanted: list[Pair]) -> Outcome:
    try:
        with zipfile.ZipFile(src) as zin:
            infos = zin.infolist()
            if sum(i.file_size for i in infos) > MAX_BYTES:
                raise DocumentError("it is too large to change in place")
            (out, changed), out_skipped = settle(wanted, lambda pairs: _pass(zin, pairs))
            out.skipped = out_skipped
            with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zout:
                for info in infos:                       # the same parts in the same order
                    zout.writestr(info, changed.get(info.filename) or zin.read(info.filename))
    except zipfile.BadZipFile as exc:
        raise DocumentError(f"it is not a valid {src.suffix} file ({exc})") from exc
    _verify(src, dst, set(changed))
    if any(w for w in out.places.values() if "cells" in w) and src.suffix.lower() in (".xlsx", ".xlsm"):
        out.notes.append("numbers, formulas and sheet names are never changed by this: only text cells")
    return out


def _digests(path: Path) -> dict[str, str]:
    with zipfile.ZipFile(path) as z:
        return {i.filename: hashlib.sha256(z.read(i.filename)).hexdigest() for i in z.infolist()}


def _verify(src: Path, dst: Path, changed: set[str]) -> None:
    """The copy against the original, or DocumentError."""
    before, after = _digests(src), _digests(dst)
    if list(before) != list(after):
        raise DocumentError("the copy does not have the original's parts")
    if (moved := [n for n in before if n not in changed and before[n] != after[n]]):
        raise DocumentError(f"the copy changed a part it should not have: {moved[0]}")
    suffix = src.suffix.lower()
    try:
        with zipfile.ZipFile(dst) as z:
            if z.testzip() is not None:
                raise DocumentError("the copy is damaged")
        # Opened as the readers will open it, when their library is here (the docx and xlsx skills).
        if suffix in (".docx", ".docm"):
            from docx import Document

            Document(str(dst))
        elif suffix in (".xlsx", ".xlsm"):
            from openpyxl import load_workbook

            load_workbook(str(dst), read_only=True, keep_vba=suffix == ".xlsm").close()
    except (DocumentError, ImportError) as exc:
        if isinstance(exc, DocumentError):
            raise
    except Exception as exc:  # noqa: BLE001 - any failure to open is the answer
        raise DocumentError(f"the copy does not open ({type(exc).__name__}: {str(exc)[:120]})") from exc


__all__ = ["UNITS", "replace_ooxml"]
