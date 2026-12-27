"""Web sources by number: the model writes `[7]`, code writes the link.

Each address has one number for the whole chat (`IngestStore.cite`), so two searches never use the same
number for different pages, and no link depends on the model copying it right.
"""

from __future__ import annotations

import re

#: [7] or [7, 12]; not a[7], and not the text of a Markdown link.
_MARK = re.compile(r"(?<!\w)\[(\d{1,3}(?:\s*,\s*\d{1,3})*)\](?!\()")
_CODE = re.compile(r"```.*?(?:```|\Z)|`[^`\n]*`", re.S)


def source_list(text: str, known: dict[int, tuple[str, str]]) -> str:
    """A Markdown list of the sources `text` cites, or "". One whose address is already in `text` is left out."""
    marks = _MARK.findall(_CODE.sub(" ", text))
    cited = sorted({int(n) for m in marks for n in m.split(",")} & known.keys())
    lines = []
    for n in cited:
        url, title = known[n]
        if not re.search(re.escape(url) + r"(?![\w/?#&=%-])", text):
            # The title is a page's own words: nothing in it may act as Markdown.
            lines.append(f"- [{n}] {' '.join(re.sub(r'[][<>|*`!]', ' ', title).split())} - {url}")
    return "\n".join(lines)


__all__ = ["source_list"]
