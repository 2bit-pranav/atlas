"""A Word document into blocks, as Markdown where Markdown can say it.

Each block has its plain `text` (search, comparing, checks) and, when they differ, `md`: the same with
bold, italic, strikethrough, links and list marks, which is what the model reads and copies.
What Markdown has no way to say (fonts, colours, alignment, spacing) is not read.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from agent.ingest.parse import MAX_IMAGES, Block, image_line, table_markdown

#: A line this short can be a title made by hand; a longer one in large type is text.
TITLE_CHARS = 120
#: Larger than the body text by this much, it reads as a title.
TITLE_SCALE = 1.15
#: Word's size when neither the text nor any style names one.
WORD_DEFAULT_PT = 10.0

BLIP = "{http://schemas.openxmlformats.org/drawingml/2006/main}blip"
EMBED = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed"
_NS = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
#: Text inside these is not the paragraph's own: a text box's is read after it, a deleted or moved one is gone.
_NOT_OWN = {_W + "txbxContent", _W + "del", _W + "moveFrom"}


def _find(element: Any, path: str) -> list[Any]:
    """XPath with `w:` known, on any element: python-docx gives only some of them its own `xpath`."""
    from lxml import etree  # pyright: ignore[reportAttributeAccessIssue]

    return etree._Element.xpath(element, path, namespaces=_NS)


def body(document: Any) -> Iterator[tuple[str, Any]]:
    """("p", Paragraph) and ("t", Table) in document order, those inside content controls included."""
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    def walk(parent: Any) -> Iterator[tuple[str, Any]]:
        for child in parent.iterchildren():
            if child.tag == _W + "p":
                yield "p", Paragraph(child, document)
            elif child.tag == _W + "tbl":
                yield "t", Table(child, document)
            elif child.tag == _W + "sdt" and "Table of Contents" not in _find(child, ".//w:docPartGallery/@w:val"):
                for content in child.iterchildren(_W + "sdtContent"):
                    yield from walk(content)

    yield from walk(document.element.body)


def _runs(paragraph: Any) -> Iterator[tuple[Any, str]]:
    """(run, link address) of the paragraph itself, those in links and tracked insertions included."""
    from docx.oxml.ns import qn
    from docx.text.run import Run

    root = paragraph._p
    for r in root.iter(_W + "r"):
        link, own = "", True
        for up in r.iterancestors():
            if up is root:
                break
            if up.tag in _NOT_OWN:
                own = False
                break
            if up.tag == _W + "hyperlink" and (rel := paragraph.part.rels.get(up.get(qn("r:id")))):
                link = rel.target_ref if rel.is_external else ""
        if own:
            yield Run(r, paragraph), link


class _Looks:
    """How text looks once its styles are applied, and what its list says."""

    def __init__(self, document: Any) -> None:
        from docx.opc.constants import RELATIONSHIP_TYPE as RT

        self.styles = {s.style_id: s for s in document.styles}
        sizes = _find(document.styles.element, "w:docDefaults/w:rPrDefault/w:rPr/w:sz/@w:val")
        self.default = int(sizes[0]) / 2 if sizes else WORD_DEFAULT_PT
        self._sizes: dict[str, float] = {}
        self._counts: dict[int, list[int]] = {}
        self._formats: dict[int, dict[int, tuple[str, int]]] = {}
        try:
            self._read_lists(document.part.part_related_by(RT.NUMBERING).element)
        except KeyError:
            pass     # a document without lists has no numbering part

    def _read_lists(self, root: Any) -> None:
        def levels(parent: Any) -> dict[int, tuple[str, int]]:
            return {int(lv.get(_W + "ilvl")): ((_find(lv, "w:numFmt/@w:val") or ["bullet"])[0],
                                              int((_find(lv, "w:start/@w:val") or [1])[0]))
                    for lv in parent.iterchildren(_W + "lvl")}
        shapes = {a.get(_W + "abstractNumId"): levels(a) for a in root.iterchildren(_W + "abstractNum")}
        for num in root.iterchildren(_W + "num"):
            shape = dict(shapes.get((_find(num, "w:abstractNumId/@w:val") or [""])[0], {}))
            for over in num.iterchildren(_W + "lvlOverride"):
                level, start = int(over.get(_W + "ilvl")), _find(over, "w:startOverride/@w:val")
                if start:
                    shape[level] = (shape.get(level, ("decimal", 1))[0], int(start[0]))
            self._formats[int(num.get(_W + "numId"))] = shape

    def _chain(self, style: Any) -> Iterator[Any]:
        while style is not None:
            yield style
            style = style.base_style

    def size(self, paragraph: Any) -> float:
        """The size most of the paragraph's text has."""
        style = paragraph.style
        key = style.style_id if style is not None else ""
        if key not in self._sizes:
            named = (s.font.size.pt for s in self._chain(style) if s.font.size is not None)
            self._sizes[key] = next(named, self.default)
        by_size: Counter[float] = Counter()
        for run, _ in _runs(paragraph):
            by_size[run.font.size.pt if run.font.size is not None else self._sizes[key]] += len(run.text.strip())
        return by_size.most_common(1)[0][0] if by_size else self._sizes[key]

    def flags(self, run: Any) -> tuple[bool, bool, bool]:
        """(bold, italic, struck through), as the run or its character style says."""
        style = self.styles.get(run._r.style) if run._r.style else None
        def on(name: str) -> bool:
            value = getattr(run.font, name)
            return bool(getattr(style.font, name) if value is None and style is not None else value)
        return on("bold"), on("italic"), on("strike")

    def list_mark(self, paragraph: Any) -> str:
        """"- " or "3. ", indented by its level; "" for a paragraph in no list."""
        found = [p.numPr for p in (paragraph._p.pPr, *(s.element.pPr for s in self._chain(paragraph.style)))
                 if p is not None and p.numPr is not None]
        numbers = [n.numId.val for n in found if n.numId is not None]
        if not numbers or not numbers[0]:      # list 0 takes a paragraph out of its style's list
            return ""
        level = next((n.ilvl.val for n in found if n.ilvl is not None), 0)
        kind, start = self._formats.get(numbers[0], {}).get(level, ("bullet", 1))
        counts = self._counts.setdefault(numbers[0], [])
        del counts[level + 1:]                 # a new item starts the lists below it again
        while len(counts) <= level:
            counts.append(self._formats.get(numbers[0], {}).get(len(counts), ("", 1))[1] - 1)
        counts[level] += 1
        if kind == "none":
            return ""
        return "    " * level + ("- " if kind == "bullet" else f"{counts[level]}. ")


def _wrap(text: str, bold: bool, italic: bool, struck: bool, link: str) -> str:
    mark = "**" * bold + "*" * italic
    text = f"{mark}{text}{mark[::-1]}"
    text = f"~~{text}~~" if struck else text
    return f"[{text}]({link})" if link and re.match(r"(?:https?://|mailto:)\S+$", link) else text


def marked(paragraph: Any, looks: _Looks, bold: bool = True) -> str:
    """The paragraph's text with Markdown for its looks; without bold where a title or header is bold anyway."""
    parts: list[tuple[str, tuple[bool, bool, bool, str]]] = []
    for run, link in _runs(paragraph):
        b, i, s = looks.flags(run)
        look = (b and bold, i, s, link)
        if not run.text:
            continue
        # Word splits a phrase into many runs: those that look the same, and blanks between them, are one.
        if parts and (parts[-1][1] == look or not run.text.strip()):
            parts[-1] = (parts[-1][0] + run.text, parts[-1][1])
        else:
            parts.append((run.text, look))
    out = ""
    for n, (text, look) in enumerate(parts):
        core = text.strip()
        if not core or not any(look):
            out += text
            continue
        lead, trail = text[:len(text) - len(text.lstrip())], text[len(text.rstrip()):]
        after = trail or (parts[n + 1][0] if n + 1 < len(parts) else "")
        # Between a letter and punctuation a mark is plain text ("**Name:**Asha" shows its stars), so
        # the punctuation goes outside it.
        if out[-1:].isalnum() and not lead and len(core) > 1 and not core[0].isalnum():
            lead, core = core[0], core[1:]
        if after[:1].isalnum() and len(core) > 1 and not core[-1].isalnum():
            core, trail = core[:-1], core[-1] + trail
        out += lead + _wrap(core, *look) + trail
    return out.strip()


def _boxes(paragraph: Any, looks: _Looks) -> Iterator[tuple[str, str]]:
    """(text, md) of each paragraph in the text boxes drawn at this one."""
    from docx.text.paragraph import Paragraph

    for p in _find(paragraph._p, ".//w:txbxContent//w:p[not(ancestor::*[local-name()='Fallback'])]"):
        inner = Paragraph(p, paragraph._parent)
        if text := "".join(r.text for r, _ in _runs(inner)).strip():
            yield text, marked(inner, looks)


def _level(paragraph: Any) -> int:
    """A heading style's level (Heading 2 is 2), or 0. A Title is the document's name, not a section."""
    name = (paragraph.style.name or "") if paragraph.style is not None else ""
    m = re.match(r"heading (\d)", name, re.I)
    return int(m[1]) if m else 0


class _Titles:
    """Which paragraphs are titles: by their heading style, or made by hand with larger type."""

    def __init__(self, paragraphs: list[tuple[Any, str]], looks: _Looks) -> None:
        self.looks = looks
        chars: Counter[float] = Counter()
        styled: dict[int, float] = {}
        sizes = [(p, text, _level(p), looks.size(p)) for p, text in paragraphs if text]
        for _, text, level, size in sizes:
            if level:
                styled[level] = max(size, styled.get(level, 0))
            else:
                chars[size] += len(text)
        self.body = chars.most_common(1)[0][0] if chars else 0.0
        self.styled = sorted(styled.items())
        self.by_hand = {s for p, text, level, s in sizes if not level and self._large(p, text, s)}

    def _large(self, p: Any, text: str, size: float) -> bool:
        return (len(text) <= TITLE_CHARS and "\n" not in text and any(c.isalpha() for c in text)
                and size >= self.body * TITLE_SCALE and (p._p.pPr is None or p._p.pPr.numPr is None))

    def level(self, p: Any, text: str) -> int:
        if level := _level(p):
            return level
        size = self.looks.size(p)
        if not self._large(p, text, size):
            return 0
        if self.styled:         # beside real headings: as high as the first one it is as large as
            return next((lv for lv, s in self.styled if size >= s), min(6, self.styled[-1][0] + 1))
        return min(6, 1 + sum(s > size for s in self.by_hand))


def _table(item: Any, looks: _Looks) -> tuple[list[list[str]], list[list[str]]]:
    """(plain cells, cells as Markdown). A cell merged across columns is said once, in its first column."""
    plain, md = [], []
    for n, row in enumerate(item.rows):
        a, b, before = [], [], None
        for cell in row.cells:
            again, before = cell._tc is before, cell._tc
            texts = [] if again else [(t, marked(p, looks, bold=n > 0)) for p in cell.paragraphs
                                      if (t := "".join(r.text for r, _ in _runs(p)).strip())]
            a.append(" ".join(t for t, _ in texts).replace("\n", " "))
            b.append("<br>".join(m for _, m in texts).replace("\n", "<br>").replace("|", "\\|"))
        plain.append(a)
        md.append(b)
    return plain, md


def docx_blocks(path: Path, sha: str, assets: Path) -> tuple[list[Block], list[dict[str, Any]]]:
    """(blocks, outline). Paragraph ids count every body paragraph, empty ones too: `b12` is the 12th."""
    import docx

    document = docx.Document(str(path))
    items = [(kind, item, "" if kind == "t" else "".join(r.text for r, _ in _runs(item)).strip())
             for kind, item in body(document)]
    looks = _Looks(document)
    titles = _Titles([(item, text) for kind, item, text in items if kind == "p"], looks)
    # Large lines above the first real heading are a cover page, not sections.
    cover = bool(titles.styled)
    blocks: list[Block] = []
    outline: list[dict[str, Any]] = []
    counters: list[int] = []
    section = ""
    p_no = t_no = images = 0

    def add(id_: str, kind: str, text: str, md: str, **more: Any) -> None:
        blocks.append({"id": id_, "kind": kind, "section": section, "text": text, **more,
                       **({"md": md} if md != text else {})})

    for kind, item, text in items:
        if kind == "t":
            t_no += 1
            rows, md_rows = _table(item, looks)
            if rows:
                add(f"t{t_no}", "table", table_markdown(rows), table_markdown(md_rows),
                    rows=len(rows), cols=max(map(len, rows)))
            continue
        p_no += 1
        style = item.style.name if item.style is not None else ""
        level = titles.level(item, text) if text else 0
        cover = cover and not (text and _level(item))
        if text and (style == "Title" or (level and cover)):
            blocks.append({"id": f"b{p_no}", "kind": "heading", "level": max(1, level), "section": "", "text": text})
        elif level:
            counters = (counters + [0] * level)[:level]
            counters[-1] += 1
            section = ".".join(map(str, counters))
            outline.append({"section": section, "title": text, "block": f"b{p_no}"})
            add(f"b{p_no}", "heading", text, marked(item, looks, bold=False), level=level)
        elif text:
            add(f"b{p_no}", "para", text, looks.list_mark(item) + marked(item, looks))
        for n, (boxed, md) in enumerate(_boxes(item, looks), 1):
            add(f"b{p_no}.box{n}", "para", boxed, md)
        for blip in item._p.iter(BLIP):
            if images >= MAX_IMAGES:
                break
            rid = blip.get(EMBED)
            part = document.part.related_parts.get(rid) if rid else None
            ext = Path(getattr(part, "partname", "x.png")).suffix.lower() if part is not None else ""
            if part is None or ext not in (".png", ".jpg", ".jpeg", ".gif", ".bmp") or not part.blob:
                continue  # EMF/WMF: a rewritten document may not draw them
            images += 1
            name = f"image{images}{ext}"
            assets.mkdir(parents=True, exist_ok=True)
            (assets / name).write_bytes(part.blob)
            add(f"b{p_no}.img{images}", "image", image_line(sha, name, f"image {images}"),
                image_line(sha, name, f"image {images}"))
    return blocks, outline


__all__ = ["body", "docx_blocks", "marked"]
