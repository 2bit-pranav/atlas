"""Words changed inside an existing document; everything else stays as it was.

Asked to put another name on six PDFs, the model read each one and made it again
with `create_document`: one page of plain text for six formatted pages, every
picture gone, 17 files for 6 (2026-11-15). A document that exists is never
retyped. Here the model gives only the old and new words, and code changes them
inside a copy of the file:

- a PDF through PyMuPDF (`pdf_edit.py`): the old words are removed from the
  page and the new ones drawn in their place, same font, size and colour;
- a Word, Excel or PowerPoint file as what it is, a zip of XML (`ooxml.py`):
  only the text nodes that hold the words change, every other byte is copied.

This module is what both share: how a phrase is found. A phrase is matched word
by word, case and edge punctuation ignored, so "john smith" finds
"John Smith," and never the 33 inside 2033. Words that old and new have in
common at their ends are context, not change: {"Roll no 33": "Roll no 43"}
changes the 33 after "Roll no" and leaves every other 33 alone.

What can be changed is changed, and what cannot is said, pair by pair: a value
not found, ambiguous or too long to fit is left out and named in the result
(`Outcome.skipped`). One missing pair used to block the file: a semester that
was right waited behind a name the matcher could not find (2026-11-16). A file
with nothing to change is not written.

Adding is a pair whose new text starts with the old: {"Sign": "Sign\nSubmitted on
10 Nov"} adds a line below "Sign", {"Batch / Division": "Batch / Division D20C"}
fills the empty table cell beside that label, or else goes on the same line.
That is how the model asked for both additions it was given, unprompted
(2026-11-17): a second tool for inserting is a choice it would have to get right.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from agent.tools.documents.base import DocumentError

#: Punctuation at a word's ends, ignored when comparing and kept when replacing.
EDGE = ".,;:!?()[]{}\"'“”‘’«»"
#: A lone value shorter than this that is found more than once needs context.
SHORT = 4
#: Never matches a word: put between words that are not next to each other.
GAP = "\x00"

PDF = {".pdf"}
OOXML = {".docx", ".docm", ".xlsx", ".xlsm", ".pptx", ".pptm"}
SUPPORTED = PDF | OOXML


def key(word: str) -> str:
    """A word as it is compared: case, the punctuation at its ends and letter forms (a ligature, a
    full-width digit) ignored."""
    word = unicodedata.normalize("NFKC", word)
    return word.strip(EDGE).casefold() or word.casefold()


def _edges(word: str) -> tuple[str, str]:
    """The punctuation before and after a word's letters."""
    core = word.strip(EDGE)
    if not core:
        return "", ""
    at = word.index(core)
    return word[:at], word[at + len(core):]


@dataclass(frozen=True)
class Pair:
    """One replacement: the words to find, and which of them change."""

    old: tuple[str, ...]
    new: tuple[str, ...]
    #: Words old and new share at the start and the end: where it is, not what changes.
    lead: int = 0
    tail: int = 0
    #: An addition: the words that go after `old`, which stays as it is ...
    added: str = ""
    #: ... on a line of its own below it (the new text had a line break after the old).
    below: bool = False

    @property
    def core(self) -> tuple[str, ...]:
        return self.old if self.added else self.old[self.lead:len(self.old) - self.tail]

    @property
    def becomes(self) -> str:
        return self.added or " ".join(self.new[self.lead:len(self.new) - self.tail])

    @property
    def bare(self) -> bool:
        """A short lone value, e.g. "33": found twice, which one is meant?"""
        return len(self.old) == 1 and len(key(self.old[0])) < SHORT

    @property
    def label(self) -> str:
        if self.added:
            return f'"{self.added}" added {"below" if self.below else "after"} "{" ".join(self.old)}"'
        return f'"{" ".join(self.core)}" -> "{self.becomes}"'


def pair(old: str, new: str) -> Pair:
    new = new.replace("\\n", "\n")              # a line break the model wrote as the two characters \n
    o, n = tuple(old.split()), tuple(new.split())
    if not o:
        raise DocumentError("a replacement has no text to find")
    if len(n) > len(o) and [key(w) for w in n[:len(o)]] == [key(w) for w in o]:
        # The old text kept and words after it: an addition. A line break after the old makes it a line below.
        tokens = list(re.finditer(r"\S+", new))
        gap = new[tokens[len(o) - 1].end():tokens[len(o)].start()]
        return Pair(o, n, len(o), 0, " ".join(n[len(o):]), "\n" in gap)
    lead = 0
    while lead < min(len(o), len(n)) and key(o[lead]) == key(n[lead]):
        lead += 1
    tail = 0
    while tail < min(len(o), len(n)) - lead and key(o[-1 - tail]) == key(n[-1 - tail]):
        tail += 1
    if lead + tail >= len(o):          # nothing of old is left to change: keep its last shared word
        lead, tail = (lead - 1, tail) if lead else (lead, tail - 1)
    made = Pair(o, n, lead, tail)
    if " ".join(made.core) == made.becomes:
        raise DocumentError(f'"{old}" and "{new}" are the same text')
    return made


def pairs(replacements: dict[str, str]) -> list[Pair]:
    """The replacements as pairs, longest first: "Acme Ltd" before "Acme"."""
    if not replacements:
        raise DocumentError('give the text to change, e.g. replacements={"Acme Ltd": "Apex Ltd"}')
    made = [pair(str(old), str(new)) for old, new in replacements.items()]
    return sorted(made, key=lambda p: -len(p.old))


@dataclass(frozen=True)
class Hit:
    """Words `start` to `end` (not included) become `text`."""

    start: int
    end: int
    text: str
    #: The same without the punctuation the first and last word had at their ends, and how many
    #: characters that is at each end: where the punctuation can stay as it is, only `inner` is written.
    inner: str = ""
    keep: tuple[int, int] = (0, 0)


class Finder:
    """Finds pairs in a document's words, in reading order. A word is taken once:
    the longer pair that found it first keeps it."""

    def __init__(self, words: Sequence[str]) -> None:
        self.words = words
        self.keys = [key(w) for w in words]
        self._taken: set[int] = set()
        #: Pairs whose words were here but already changed by a longer pair ("33" after "Roll no 33").
        self.covered: set[Pair] = set()

    def hits(self, p: Pair) -> list[Hit]:
        want = [key(w) for w in p.old]
        out: list[Hit] = []
        for i in range(len(self.keys) - len(want) + 1):
            if self.keys[i:i + len(want)] != want:
                continue
            if p.added:              # the old words are where it goes: they are found, not taken
                out.append(Hit(i, i + len(want), p.added, p.added))
                continue
            start, end = i + p.lead, i + len(want) - p.tail
            if self._taken.intersection(range(start, end)):
                self.covered.add(p)
                continue
            before, _ = _edges(self.words[start])
            _, after = _edges(self.words[end - 1])
            inner = p.becomes                        # punctuation the new text repeats is not doubled
            inner = inner[len(before):] if before and inner.startswith(before) else inner
            inner = inner[:-len(after)] if after and inner.endswith(after) else inner
            out.append(Hit(start, end, before + inner + after, inner, (len(before), len(after))))
        # Never for an addition: "Sign" found inside "assigned" put a line below the wrong word (2026-11-17).
        if not out and not p.added and len(p.old) == 1 and len(want[0]) >= SHORT:
            # Not a word of its own: part of one ("2025" in "FY2025-26").
            part = re.compile(re.escape(p.old[0].strip(EDGE)), re.I)
            out = [Hit(i, i + 1, new, new) for i, w in enumerate(self.words)
                   if i not in self._taken and w != GAP and part.search(w)
                   for new in [part.sub(lambda _m: p.becomes, w)]]
        for h in out:
            if not p.added:
                self._taken.update(range(h.start, h.end))
        return out

    def around(self, start: int, end: int, n: int = 3) -> str:
        """The words either side of a place, to tell two places apart."""
        near = [w for w in self.words[max(0, start - n):end + n] if w != GAP]
        return " ".join(near)[:80]

    def place(self, h: Hit) -> tuple[str, str]:
        """(the word before the hit, its neighbouring words): what `unresolved` shows."""
        before = self.words[h.start - 1] if h.start and self.words[h.start - 1] != GAP else ""
        return before.strip(EDGE), self.around(h.start, h.end)


@dataclass
class Outcome:
    """What was done to one file."""

    #: How many times each pair was applied, by its label.
    done: dict[str, int] = field(default_factory=dict)
    #: Where, in words: "page 1", "the header".
    places: dict[str, list[str]] = field(default_factory=dict)
    #: What the user should know: a font that had to be substituted, a signature now invalid.
    notes: list[str] = field(default_factory=list)
    #: The pairs left out, by their old text, and why.
    skipped: list[tuple[str, DocumentError]] = field(default_factory=list)

    def add(self, p: Pair, where: str) -> None:
        self.done[p.label] = self.done.get(p.label, 0) + 1
        seen = self.places.setdefault(p.label, [])
        if where and where not in seen:
            seen.append(where)

    def line(self) -> str:
        return "; ".join(f"{label}{f' x{n}' if n > 1 else ''}"
                         f"{f' ({', '.join(self.places[label][:4])})' if self.places.get(label) else ''}"
                         for label, n in self.done.items())


class Ambiguous(DocumentError):
    """A short value found at several places: which one is meant? `old` is the value."""

    def __init__(self, message: str, old: str) -> None:
        super().__init__(message)
        self.old = old


def problems(found: dict[Pair, list[tuple[str, str]]], everywhere: Finder | None = None,
             covered: set[Pair] | frozenset[Pair] = frozenset()) -> dict[Pair, DocumentError]:
    """Per pair that cannot be applied, why. `found` has, per pair, each hit as (the word before
    it, its neighbouring words); `covered`, the pairs another pair did the work of."""
    out: dict[Pair, DocumentError] = {}
    for p, places in found.items():
        if not places and p in covered:
            continue
        if not places:
            hint = ""
            if everywhere is not None and len(p.old) > len(p.core):
                alone = Finder(everywhere.words).hits(Pair(p.core, tuple(p.becomes.split())))
                if alone:
                    near = "; ".join(f'"{everywhere.around(h.start, h.end)}"' for h in alone[:3])
                    hint = f' "{" ".join(p.core)}" alone is at: {near}. Use the words the document has.'
            out[p] = DocumentError(f'"{" ".join(p.old)}" was not found.{hint}')
        elif p.added and len(places) > 1:
            listed = "; ".join(f'"{near}"' for _before, near in places[:4])
            out[p] = Ambiguous(f'"{" ".join(p.old)}" is at {len(places)} places ({listed}); say after which one '
                               "with more of the words around it, or give pages for a PDF.", " ".join(p.old))
        elif p.bare and len(places) > 1:
            listed = "; ".join(f'"{near}"' for _before, near in places[:4])
            before = next((b for b, _near in places if b), "No.")
            out[p] = Ambiguous(f'"{p.old[0]}" is at {len(places)} places ({listed}). Say which one: give the word '
                               f'before it in both lists, e.g. old=["{before} {p.old[0]}"], new=["{before} {p.becomes}"], '
                               'or pages="1" for a PDF.', p.old[0])
    return out


def unresolved(found: dict[Pair, list[tuple[str, str]]], everywhere: Finder | None = None,
               covered: set[Pair] | frozenset[Pair] = frozenset()) -> DocumentError | None:
    """Why the file cannot be changed as asked, or None: the first of `problems`."""
    return next(iter(problems(found, everywhere, covered).values()), None)


def settle[T](wanted: list[Pair], attempt: Callable[[list[Pair]], tuple[T, dict[Pair, DocumentError]]]
              ) -> tuple[T, list[tuple[str, DocumentError]]]:
    """`attempt` with every pair, or again with only the pairs that had no problem. Returns its
    result and the pairs left out; raises the first problem when no pair is left."""
    result, bad = attempt(wanted)
    if not bad:
        return result, []
    good = [p for p in wanted if p not in bad]
    if not good:
        raise next(iter(bad.values()))
    result, again = attempt(good)
    if again:                      # left out, another pair failed: nothing is guessed further
        raise next(iter(again.values()))
    return result, [(" ".join(p.old), e) for p, e in bad.items()]


def replace_in(src: Path, dst: Path, wanted: list[Pair], pages: set[int] | None = None) -> Outcome:
    """`src` with every pair that can be applied, written to `dst` (the rest in `Outcome.skipped`).
    DocumentError says why nothing was written."""
    suffix = src.suffix.lower()
    if suffix in PDF:
        from agent.tools.documents.pdf_edit import replace_pdf

        return replace_pdf(src, dst, wanted, pages)
    if suffix in OOXML:
        from agent.tools.documents.ooxml import replace_ooxml

        return replace_ooxml(src, dst, wanted)
    old = {".doc": ".docx", ".xls": ".xlsx", ".ppt": ".pptx"}.get(suffix)
    raise DocumentError(f"{suffix} is the old Office format; save it as {old} first" if old
                        else f"{suffix or 'this kind of file'} cannot be changed in place (PDF, Word, Excel, PowerPoint can)")


def page_set(pages: str, total: int | None = None) -> set[int] | None:
    """"1", "1-3", "1,4" as page numbers; "" is every page."""
    text = (pages or "").strip().lower().replace("pages", "").replace("page", "").replace("first", "1").strip()
    if not text or text in ("all", "every"):
        return None
    out: set[int] = set()
    for part in re.split(r"[,\s]+", text):
        m = re.fullmatch(r"(\d+)(?:\s*-\s*(\d+))?", part)
        if not m:
            raise DocumentError(f'pages="{pages}" is not a page or range; give e.g. "1" or "1-3"')
        a, b = int(m[1]), int(m[2] or m[1])
        out.update(range(min(a, b), max(a, b) + 1))
    return {p for p in out if total is None or p <= total}


__all__ = ["GAP", "OOXML", "PDF", "SUPPORTED", "Ambiguous", "Finder", "Hit", "Outcome", "Pair", "page_set", "pair", "pairs",
           "problems", "replace_in", "settle", "unresolved"]
