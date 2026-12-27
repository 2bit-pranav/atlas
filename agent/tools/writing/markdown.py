"""The Markdown the model writes, parsed into blocks the writers render.

Whatever the model wrote ends up in the document: Markdown that is a little off is completed (`tidy`), and
the rules of Markdown that would hide or join text are switched off (`HIDING`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from markdown_it import MarkdownIt

# ------------------------------------------------------------- parsing --


@dataclass
class Run:
    text: str
    bold: bool = False
    italic: bool = False
    code: bool = False
    link: str | None = None
    strike: bool = False


@dataclass
class Block:
    kind: str                       # heading | para | item | table | code | quote | hr | image
    runs: list[Run] = field(default_factory=list)
    level: int = 0                  # heading level, or list nesting depth
    ordered: bool = False
    number: int = 0
    rows: list[list[list[Run]]] = field(default_factory=list)  # table: first row is the header
    text: str = ""                  # code; image: the path as written
    group: int = 0                  # list items: which top-level list they belong to
    list_id: int = 0                # list items: which list, nested ones counted


def _images(token: Any) -> list[Block]:
    """`![alt](src)` inside a paragraph, as image blocks in order."""
    return [Block("image", [Run(c.content or "")], text=c.attrGet("src") or "")
            for c in token.children or [] if c.type == "image" and c.attrGet("src")]


def _inline(token: Any) -> list[Run]:
    runs: list[Run] = []
    bold = italic = strike = False
    link: str | None = None
    lines = token.content.split("\n")
    softbreak = " " if all(len(ln) >= WRAPPED for ln in lines[:-1]) else "\n"
    for child in token.children or []:
        t = child.type
        if t == "strong_open":
            bold = True
        elif t == "strong_close":
            bold = False
        elif t == "em_open":
            italic = True
        elif t == "em_close":
            italic = False
        elif t in ("s_open", "s_close"):
            strike = t == "s_open"
        elif t == "link_open":
            link = child.attrGet("href")
        elif t == "link_close":
            link = None
        elif t == "code_inline":
            runs.append(Run(child.content, bold, italic, True, link, strike))
        elif t in ("softbreak", "hardbreak"):
            runs.append(Run("\n" if t == "hardbreak" else softbreak, bold, italic, False, link, strike))
        elif t == "text" and child.content:
            runs.append(Run(_BREAK.sub("\n", child.content), bold, italic, False, link, strike))
    return runs


#: The readers' addresses, at the start or end of a line: `[b12]`, `[b12, section 3.1]`, `[r4]`, `r4: ` of a row.
_MARK = re.compile(r"^\s{0,3}\[b\d+\]\s+|^\s*r\d+:\s+(?=[^|]*\|)|\s*\[(?:b\d+(?:\.\w+)?|r\d+)(?:, section [\d.]+)?\]\s*\|?\s*$")
#: A heading's address with its block id left out.
_SECTION = re.compile(r"^(\s{0,3}#{1,6} .*?)\s*\[section [\d.]+\]\s*$")
#: The Word reader's line above a table, with or without its brackets. A row on the same line stays.
TABLE_LABEL = re.compile(r"^\W*t\d+: table,[^|\n]*", re.M)
_FENCE = re.compile(r"^\s*(?:```|~~~)")
_BULLET = re.compile(r"^(\s*)[•●▪■◦○‣·]\s+(?=\S)")
#: A line that has a job of its own in Markdown, so a `|` in it is text.
_OTHER = re.compile(r"^\s*(?:[-*+>]\s|#{1,6}\s|\d+[.)]\s)")
_BLANK = re.compile(r"_{4,}")
_BREAK = re.compile(r"\s*<br\s*/?>\s*", re.I)
#: A paragraph whose lines are all this long was wrapped to a width: its line breaks mean nothing.
WRAPPED = 60
#: Markdown's rules that make text vanish (HTML tags, `[name]: value`) or change what it is (indented
#: text as code, a line over `---` as a heading). In a document "<Your name>" is text.
HIDING = ["html_block", "html_inline", "reference", "code", "lheading"]


def _cells(line: str) -> list[str]:
    s = line.strip().removeprefix("|")
    s = s[:-1] if s.endswith("|") and not s.endswith("\\|") else s
    return [c.strip() for c in re.split(r"(?<!\\)\|", s)]


def _table(lines: list[str]) -> list[str]:
    """Lines with `|` in them as a whole Markdown table, or as they are when they are not one."""
    cells = [_cells(ln) for ln in lines]
    rows = [c for c in cells if not all(re.fullmatch(r":?-+:?", x) for x in c)]
    ruled = len(rows) < len(cells)
    if not rows or not (ruled or (len(rows) > 1 and len({len(r) for r in rows}) == 1)):
        return lines
    width = max(map(len, rows))
    whole = ["| " + " | ".join(r + [""] * (width - len(r))) + " |" for r in rows]
    return ["", whole[0], "|" + "---|" * width, *whole[1:], ""]


def tidy(text: str) -> str:
    """The text as Markdown a parser reads the way its writer meant it.

    The readers' addresses are taken out, rows of `a | b` without the `|---|` line become a table (one with
    uneven rows keeps every cell), typed bullets become list items, and a line to fill in (`____`) stays one.
    """
    out: list[str] = []
    table: list[str] = []
    fenced = False
    for line in [*TABLE_LABEL.sub("", text).split("\n"), ""]:
        fence = bool(_FENCE.match(line))
        if not fenced and not fence:
            line = _BULLET.sub(r"\1- ", _SECTION.sub(r"\1", _MARK.sub("", line)))
            if "|" in line and not _OTHER.match(line):
                table.append(line)
                continue
            line = _BLANK.sub(lambda m: "\\_" * len(m[0]), line)
        out += _table(table)
        table.clear()
        out.append(line)
        fenced ^= fence
    return "\n".join(out[:-1])


def parse_markdown(text: str) -> list[Block]:
    md = MarkdownIt("commonmark").enable("table").enable("strikethrough").disable(HIDING)
    tokens = md.parse(tidy(text))
    blocks: list[Block] = []
    lists: list[dict[str, Any]] = []      # stack of {"ordered", "n"}
    quote = 0
    table: Block | None = None
    row: list[list[Run]] | None = None
    in_item_para = False
    group = made = 0

    i = 0
    while i < len(tokens):
        tok = tokens[i]
        t = tok.type
        if t == "heading_open":
            blocks.append(Block("heading", _inline(tokens[i + 1]), level=int(tok.tag[1])))
            i += 3
            continue
        if t in ("bullet_list_open", "ordered_list_open"):
            start = int(tok.attrGet("start") or 1)
            if not lists:
                group += 1
            made += 1
            lists.append({"ordered": t == "ordered_list_open", "n": start - 1, "id": made})
        elif t in ("bullet_list_close", "ordered_list_close"):
            lists.pop()
        elif t == "list_item_open":
            lists[-1]["n"] += 1
            in_item_para = True
        elif t == "paragraph_open":
            runs = _inline(tokens[i + 1])
            images = _images(tokens[i + 1])
            if images and not plain(runs).strip():
                # A paragraph that is only an image: the image is the block.
                blocks.extend(images)
                in_item_para = False
                i += 3
                continue
            if lists and in_item_para:
                blocks.append(Block("item", runs, level=len(lists) - 1, group=group, list_id=lists[-1]["id"],
                                    ordered=lists[-1]["ordered"], number=lists[-1]["n"]))
                in_item_para = False
            else:
                blocks.append(Block("quote" if quote else "para", runs))
            blocks.extend(images)
            i += 3
            continue
        elif t == "blockquote_open":
            quote += 1
        elif t == "blockquote_close":
            quote -= 1
        elif t in ("fence", "code_block"):
            blocks.append(Block("code", text=tok.content.rstrip("\n")))
        elif t == "hr":
            blocks.append(Block("hr"))
        elif t == "table_open":
            table = Block("table")
        elif t == "tr_open":
            row = []
        elif t in ("th_open", "td_open"):
            row.append(_inline(tokens[i + 1]))  # type: ignore[union-attr]
            i += 3
            continue
        elif t == "tr_close" and table is not None and row is not None:
            table.rows.append(row)
            row = None
        elif t == "table_close" and table is not None:
            blocks.append(table)
            table = None
        i += 1
    return blocks


def plain(runs: list[Run]) -> str:
    return "".join(r.text for r in runs)


def runs_on(block: Block, after: Block | None) -> bool:
    """Whether a heading must stay on the page of what follows. Not with another of its level: kept
    together one by one, a page of headings moves as a whole and leaves the page before it empty."""
    return after is not None and not (after.kind == "heading" and after.level <= block.level)


__all__ = ["TABLE_LABEL", "Block", "Run", "parse_markdown", "plain", "runs_on", "tidy"]
