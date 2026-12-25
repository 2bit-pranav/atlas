"""PDFs (scans included): pages, search, and the map. Read from the ingest store, never parsed here."""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

from agent.ingest.store import PENDING
from agent.tools.context import ToolContext
from agent.tools.reading.base import MAP_MARK, contents, first_line, found, open_document, rows_only
from agent.tools.result import error

#: A PDF this short is shown whole when no pages are asked for.
SHORT_PAGES = 5
#: A place inside a page: "p2.14", its 14th block (agent/ingest/parse.py).
PLACE = re.compile(r"\[?p(\d+)\.(\d+)", re.I)
#: How far down a page its map line is looked for, past a running header and a page number.
TOP_LINES = 10
PAGE_NUMBER = re.compile(r"(?:page\s*)?\d+(?:\s*(?:of|/)\s*\d+)?|[ivxl]+", re.I)
#: The page number inside a header: "Page 5 of 90" anywhere, or a number that starts or ends the line.
NUMBERED = re.compile(r"\bpage\s*\d+(?:\s*(?:of|/)\s*\d+)?|^\d+\b|(?<![\w.,/-])\d+$", re.I)
#: A document's own numbering can be this far from the count of pages: a cover, a table of contents.
FRONT_PAGES = 30
#: How long a read waits for pages being OCR'd.
WAIT_PAGES = 15.0
#: A search covers every page, so it waits longer for OCR to finish. Returning at
#: once, the model searched a 12-page scan 3 s after upload, found nothing, and gave up.
WAIT_SEARCH = 30.0


def parse_pages(spec: str, total: int) -> list[int]:
    """`1-3,7` -> [1, 2, 3, 7], within the document; `p3`, as the map writes it, is 3; `all` is every page."""
    if spec.strip().lower() in ("all", "*"):
        return list(range(1, total + 1))
    out: set[int] = set()
    for part in re.sub(r"[\sp]", "", spec.lower()).split(","):
        a, _, b = part.partition("-")
        try:
            lo, hi = int(a), int(b or a)
        except ValueError:
            continue
        out.update(range(max(1, lo), min(hi, total) + 1))
    return sorted(out)


def span(pages: list[int]) -> str:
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


def read(ctx: ToolContext, path: str, at: str = "", search: str = "") -> Any:
    """`at` is pages, e.g. "3" or "3-5", or a place in one, "p3.14". A long PDF read without pages
    shows its first page."""
    got = open_document(ctx, path, "pdf")
    if isinstance(got, dict):
        return got
    target, e = got
    name, total, sha = target.name, e["pages"], e["sha"]
    store = ctx.store
    if search.strip():
        if any(s in PENDING for s in e["page_status"]):
            e = store.wait(sha, lambda e: not any(s in PENDING for s in e["page_status"]), WAIT_SEARCH) or e
        hits = store.search(sha, search)
        pending = [i + 1 for i, s in enumerate(e["page_status"]) if s in PENDING]
        note = (f"\nPages {span(pending)} are still being read (OCR); search again shortly to include them."
                if pending else "")
        if not hits:
            return f"No passage in {name} ({total} pages) holds any of: {search}.{note}"
        parts, cut = ctx.fit([f"--- page {b['page']} ---\n{b['text']}" for b in hits])
        pages = sorted({b["page"] for b in hits})
        return (found(hits, name, "passages", search) + f", on pages {span(pages)}; best first"
                + (f", showing {len(parts)}" if cut else "") + f". Read a whole page with "
                f"read_file(path=\"{name}\", at=\"N\").{note}\n\n" + "\n\n".join(parts))

    place = PLACE.match(at.strip())
    first = int(place[2]) if place else 1
    if at.strip():
        wanted = parse_pages(place[1] if place else at, total)
        if not wanted:
            return error(f"no pages in {at!r}; {name} has {total} pages.")
    else:
        wanted = list(range(1, total + 1)) if total <= SHORT_PAGES else [1]
    store.want(sha, wanted)
    e = store.wait(sha, lambda e: all(e["page_status"][p - 1] not in PENDING for p in wanted), WAIT_PAGES) or e
    status = e["page_status"]
    by_page: dict[int, list[dict[str, Any]]] = {}
    for b in store.blocks(sha, wanted):
        if int(b["id"].rsplit(".", 1)[1]) >= first:
            by_page.setdefault(b["page"], []).append(b)
    if place and not by_page and status[wanted[0] - 1] not in PENDING:
        return error(f"page {wanted[0]} of {name} ends before {at.strip()}; read the page with at=\"{wanted[0]}\".")

    def page(p: int) -> list[str]:
        s = status[p - 1]
        title = (f"--- page {p} of {total}" + (f", from p{p}.{first}" if first > 1 else "")
                 + (" (scanned, read by OCR)" if s == "ocr" else "") + " ---")
        if s in PENDING:
            return [f"{title}\n[still being read by OCR; read this page again shortly]"]
        # The first block shown keeps its header: a read can go on from inside a table.
        texts = [rows_only(b) if i else b["text"] for i, b in enumerate(by_page.get(p, []))] or ["[no text on this page]"]
        return [f"{title}\n{texts[0]}", *texts[1:]]

    shown, _ = ctx.fit(["\n\n".join(page(p)) for p in wanted])
    read_to, rest = wanted[:len(shown)], wanted[len(shown):]
    onward = span(rest) if rest != [read_to[-1] + 1] else ""   # one page left: name two, for fewer calls
    if len(shown) == 1 and len("\n\n".join(page(wanted[0]))) > ctx.budget:
        # One page longer than a read: stop between two blocks, and go on from the next.
        some, _ = ctx.fit(page(wanted[0]))
        left = by_page[wanted[0]][len(some):]
        shown, onward = ["\n\n".join(some)], left[0]["id"] if left else onward
    last = read_to[-1]
    head = f"{name}: page{'s' * (len(shown) > 1)} {span(read_to)} of {total}"
    if rest:   # unsaid, a model that asked for 2-5 and got 2-4 went on from 6
        head += f"; page{'s' * (len(rest) > 1)} {span(rest)}, also asked for, did not fit"
    if last < total or onward:
        inside = "." in onward
        more = [f"the rest of page {last}"] if inside else []
        if total > len(shown):
            more.append(f"the other {total - len(shown)} page{'s' * (total - len(shown) != 1)}")
        what = " and ".join(more)
        onward = onward or span(list(range(last + 1, min(total, last + 2) + 1)))
        # Search first: offered pages first, the model walked 18 pages of 40 and gave up.
        head += (f". {what[0].upper()}{what[1:]} {'is' if more == [f'the rest of page {last}'] else 'are'} NOT shown; "
                 "do not conclude something is absent. "
                 f"To find something, search: read_file(path=\"{name}\", search=\"a few words\"). "
                 f"To read on: read_file(path=\"{name}\", at=\"{onward}\")")
    ocr = any(status[p - 1] == "ocr" for p in wanted)
    return (head + ("\nOCR text can have recognition errors; quote numbers and names as printed." if ocr else "")
            + "\n\n" + "\n\n".join(shown))


def _header(line: str, page: int) -> str:
    """The line without its page number, so that a running header is the same on every page.
    "Invoice 104" on page 4 keeps its number: that is no page number."""
    def number(m: re.Match[str]) -> str:
        return "#" if not m[0].isdigit() or abs(int(m[0]) - page) <= FRONT_PAGES else m[0]
    return NUMBERED.sub(number, line)


def outline(name: str, e: dict[str, Any], blocks: list[dict[str, Any]], images: int) -> str:
    """The PDF's map: pages, scans, the outline or each page's first line."""
    status = e.get("page_status") or []
    ocr = sum(s == "ocr" for s in status)
    pending = [i + 1 for i, s in enumerate(status) if s in PENDING]
    head = (f"{MAP_MARK}{name}: PDF, {e['pages']} page{'s' * (e['pages'] != 1)}"
            + (f", {ocr} scanned (read by OCR)" if ocr else "")
            + (f", pages {span(pending)} still being read" if pending else "")
            + (f", {images} image{'s' * (images != 1)}" if images else "") + ".")
    marks = [o for o in e.get("outline") or [] if o.get("level", 1) <= 2]
    if marks:
        return head + "\nOutline: " + contents([(o.get("level", 1), f"{o['title']} (p{o['page']})") for o in marks])
    if e["pages"] <= 1:
        return head
    tops: dict[int, list[str]] = {}   # each page's first lines
    for b in blocks:
        if b["kind"] in ("para", "table") and len(tops.setdefault(b["page"], [])) < TOP_LINES:
            tops[b["page"]] += [ln.strip(" |") for ln in b["text"].splitlines() if ln.strip(" |-")]
    often = Counter(h for p, top in tops.items() for h in {_header(ln, p) for ln in top[:TOP_LINES]})
    # A line at the top of page after page is a running header, a number alone a page number: neither says what is there.
    lines = [(p, next((ln for ln in top[:TOP_LINES] if not PAGE_NUMBER.fullmatch(ln)
                       and not (often[_header(ln, p)] >= 3 and often[_header(ln, p)] * 3 > len(tops))), top[0]))
             for p, top in sorted(tops.items()) if top]
    return head + "\nPages: " + contents([(1, f"p{p} {first_line(t)}") for p, t in lines])


__all__ = ["outline", "parse_pages", "read", "span"]
