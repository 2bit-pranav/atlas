"""A file into ordered blocks: what the read tools fetch, by ids a tool that writes can use.

A block is a dict: `id`, `kind` (heading, para, table, image, rows), `text`,
`page` (PDFs), `section` (the numbered outline path, docx). Ids per format:

    pdf    p27.3          page 27, block 3 of what was read; nothing in the file itself
    docx   b12, t1        the file's 12th body paragraph, 1st table (a cell is t1.r3.c3)
    xlsx   Mar!A1:C51     a run of rows, the header repeated in each block

Images are saved under the entry's folder and printed as
`![caption](asset:<sha12>/<file>)`, which `create_file` resolves for a
chat that owns the file (store.py), so nothing is written beside the user's
file and no `.data` path is shown to the model.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agent.ingest import ocr
from agent.ingest.pdf_tables import page_parts

#: Bumped for a type when its blocks change shape, so its stored entries are parsed again.
PARSER = {"pdf": 2, "docx": 2, "xlsx": 1}
#: A paragraph longer than this is split at line ends.
MAX_BLOCK = 1200
#: Images smaller than this on both sides are icons and rules, not figures.
MIN_IMAGE_PX = 64
#: Per document: a brochure with 200 thumbnails would flood every read.
MAX_IMAGES = 30
#: Rows per spreadsheet block.
XLSX_ROWS = 50

Block = dict[str, Any]


def _split(text: str) -> list[str]:
    """Paragraphs (blank-line separated), long ones cut at line ends."""
    out: list[str] = []
    for para in "\n".join(line.rstrip() for line in text.replace("\r", "").split("\n")).split("\n\n"):
        para = para.strip()
        while len(para) > MAX_BLOCK:
            cut = para.rfind("\n", 0, MAX_BLOCK)
            cut = cut if cut > MAX_BLOCK // 3 else MAX_BLOCK
            out.append(para[:cut].strip())
            para = para[cut:].strip()
        if para:
            out.append(para)
    return out


def _table_blocks(rows: list[list[str]]) -> list[str]:
    """A table as blocks a search can show: a long one by rows, each piece under the header."""
    out, start, size = [], 1, 0
    for i, row in enumerate(rows[1:], 1):
        size += sum(len(c) + 3 for c in row)
        if size > MAX_BLOCK and i > start:
            out.append(table_markdown([rows[0], *rows[start:i]]))
            start, size = i, sum(len(c) + 3 for c in row)
    return [*out, table_markdown([rows[0], *rows[start:]])]


def image_line(sha: str, name: str, caption: str) -> str:
    return f"![{caption}](asset:{sha[:12]}/{name})"


# -------------------------------------------------------------------- pdf --


def pdf_open(path: Path) -> Any:
    import pypdfium2 as pdfium

    return pdfium.PdfDocument(str(path))


def pdf_outline(doc: Any) -> list[dict[str, Any]]:
    out = []
    try:
        for item in doc.get_toc():
            if item.page_index is not None:
                out.append({"level": item.level + 1, "title": item.title, "page": item.page_index + 1})
    except Exception:  # noqa: BLE001 - a broken outline is no outline
        return []
    return out


def pdf_page(doc: Any, index: int, sha: str, assets: Path, budget: list[int]) -> tuple[str, list[Block]]:
    """One page from its text layer: (status, blocks).

    Status: `text`, `scan` (needs OCR of the page), `pictures` (text done; large
    pictures to read) or `blank`.
    """
    page = doc[index]
    text = page.get_textpage().get_text_range()
    n = index + 1
    if ocr.is_scanned(page, text):
        return "scan", []
    blocks: list[Block] = []
    for part in page_parts(page):
        found = ([{"kind": "para", "text": t} for t in _split(part)] if isinstance(part, str)
                 else [{"kind": "table", "text": t, "more": k > 0} for k, t in enumerate(_table_blocks(part))])
        blocks += [{"id": f"p{n}.{i}", "page": n, **b} for i, b in enumerate(found, len(blocks) + 1)]
    blocks += _pdf_images(page, n, sha, assets, budget, len(blocks))
    big = any(share >= ocr.PICTURE_MIN_AREA for _, _, share in ocr.pictures(page))
    if not blocks:
        return "blank", []
    return ("pictures" if big else "text"), blocks


def pdf_ocr(doc: Any, index: int, status: str, sha: str, assets: Path, budget: list[int],
            blocks: list[Block]) -> tuple[str, list[Block]]:
    """Finish a page the text pass left pending: OCR the scan, or its pictures."""
    page = doc[index]
    n = index + 1
    if status == "pictures":
        extra = ocr.picture_text(page)
        start = len(blocks)
        return "text", blocks + [{"id": f"p{n}.{start + i}", "kind": "para", "text": t, "page": n}
                                 for i, t in enumerate(extra, 1)]
    text, score = ocr.read_image(ocr.render_page(page))
    out = [{"id": f"p{n}.{i}", "kind": "para", "text": t, "page": n, "conf": round(score, 2)}
           for i, t in enumerate(_split(text), 1)]
    # The page-sized image is the scan itself: its text is above, not an image to keep.
    out += _pdf_images(page, n, sha, assets, budget, len(out), skip_page_sized=True)
    return ("ocr" if out else "blank"), out


def _pdf_images(page: Any, n: int, sha: str, assets: Path, budget: list[int], start: int,
                skip_page_sized: bool = False) -> list[Block]:
    out = []
    for k, obj, share in ocr.pictures(page):
        if budget[0] <= 0 or (skip_page_sized and share >= ocr.PAGE_SIZED):
            continue
        try:
            w, h = obj.get_px_size()
            if w < MIN_IMAGE_PX and h < MIN_IMAGE_PX:
                continue
            name = f"p{n}-{k}.png"
            assets.mkdir(parents=True, exist_ok=True)
            ocr.bitmap(obj).save(assets / name)
        except Exception:  # noqa: BLE001 - one odd image must not lose the page
            continue
        budget[0] -= 1
        out.append({"id": f"p{n}.{start + len(out) + 1}", "kind": "image", "page": n,
                    "text": image_line(sha, name, f"page {n}, image {k}")})
    return out


def table_markdown(rows: list[list[str]]) -> str:
    width = max((len(r) for r in rows), default=0)
    rows = [r + [""] * (width - len(r)) for r in rows]
    head, *rest = rows
    lines = ["| " + " | ".join(head) + " |", "|" + "|".join(["---"] * width) + "|"]
    return "\n".join(lines + ["| " + " | ".join(r) + " |" for r in rest])


# ------------------------------------------------------------------- xlsx --


def column(n: int) -> str:
    """1 -> A, 27 -> AA."""
    out = ""
    while n:
        n, r = divmod(n - 1, 26)
        out = chr(65 + r) + out
    return out


def cell_text(value: Any) -> str:
    return "" if value is None else str(value).replace("\n", " ")


def xlsx_blocks(path: Path) -> tuple[list[Block], list[dict[str, Any]]]:
    """(blocks for search, sheets with their sizes). Reads by sheet and range go
    to the workbook itself (reading.py): exact cells, formulas on request."""
    import openpyxl

    book = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    blocks: list[Block] = []
    sheets = []
    try:
        for ws in book.worksheets:
            rows = [[cell_text(v) for v in r] for r in ws.iter_rows(values_only=True)]
            while rows and not any(rows[-1]):
                rows.pop()
            width = max((len(r) for r in rows), default=0)
            sheets.append({"name": ws.title, "rows": len(rows), "cols": width})
            if not rows:
                continue
            header = rows[0]
            for start in range(1, len(rows), XLSX_ROWS):
                chunk = rows[start:start + XLSX_ROWS]
                first, last = start + 1, start + len(chunk)
                lines = [" | ".join(header)] + [f"{first + i}: " + " | ".join(r) for i, r in enumerate(chunk)]
                blocks.append({"id": f"{ws.title}!A{first}:{column(width)}{last}", "kind": "rows",
                               "section": ws.title, "text": "\n".join(lines)})
            if len(rows) == 1:
                blocks.append({"id": f"{ws.title}!A1:{column(width)}1", "kind": "rows",
                               "section": ws.title, "text": " | ".join(header)})
    finally:
        book.close()
    return blocks, sheets
