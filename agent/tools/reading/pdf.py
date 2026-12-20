"""PDFs (scans included): pages, search, and the map. Read from the ingest store, never parsed here."""

from __future__ import annotations

from typing import Any

from agent.ingest.store import PENDING
from agent.tools.context import ToolContext
from agent.tools.reading.base import MAP_CHARS, MAP_MARK, first_line, listing, open_document
from agent.tools.result import error

#: A PDF this short is shown whole when no pages are asked for.
SHORT_PAGES = 5
#: How long a read waits for pages being OCR'd.
WAIT_PAGES = 15.0
#: A search covers every page, so it waits longer for OCR to finish. Returning at
#: once, the model searched a 12-page scan 3 s after upload, found nothing, and gave up.
WAIT_SEARCH = 30.0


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
    """`at` is pages, e.g. "3" or "3-5". A long PDF read without pages shows its first page."""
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
        found = sorted({b["page"] for b in hits})
        return (f"{name}: {len(hits)} passages match \"{search}\", on pages {span(found)}; best first"
                + (f", showing {len(parts)}" if cut else "") + f". Read a whole page with "
                f"read_file(path=\"{name}\", at=\"N\").{note}\n\n" + "\n\n".join(parts))

    if at.strip():
        wanted = parse_pages(at, total)
        if not wanted:
            return error(f"no pages in {at!r}; {name} has {total} pages.")
    else:
        wanted = list(range(1, total + 1)) if total <= SHORT_PAGES else [1]
    store.want(sha, wanted)
    e = store.wait(sha, lambda e: all(e["page_status"][p - 1] not in PENDING for p in wanted), WAIT_PAGES) or e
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
    shown, cut = ctx.fit(parts)
    last = wanted[len(shown) - 1]
    head = f"{name}: page{'s' * (len(shown) > 1)} {span(wanted[:len(shown)])} of {total}"
    if last < total or cut:
        # Search first: offered pages first, the model walked 18 pages of 40 and gave up.
        head += (f". The other {total - len(shown)} pages are NOT shown; do not conclude something is absent. "
                 f"To find something, search: read_file(path=\"{name}\", search=\"a few words\"). "
                 f"To read on: read_file(path=\"{name}\", at=\"{last + 1}-{min(total, last + 2)}\")")
    ocr = any(status[p - 1] == "ocr" for p in wanted)
    return (head + ("\nOCR text can have recognition errors; quote numbers and names as printed." if ocr else "")
            + "\n\n" + "\n\n".join(shown))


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
        return head + "\nOutline: " + listing([f"{o['title']} (p{o['page']})" for o in marks], MAP_CHARS)
    first: dict[int, str] = {}
    for b in blocks:
        if b["kind"] == "para" and b.get("page") not in first and b.get("text"):
            first[b["page"]] = first_line(b["text"])
    if e["pages"] <= 1:
        return head
    return head + "\nPages: " + listing([f"p{p} {t}" for p, t in sorted(first.items())], MAP_CHARS)


__all__ = ["outline", "parse_pages", "read", "span"]
