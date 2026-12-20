"""Rotate pages of a PDF, into a new file.

    python rotate_pdf.py scan.pdf 90              # every page, clockwise
    python rotate_pdf.py scan.pdf 180 --pages 2-3 # only pages 2 and 3
    python rotate_pdf.py scan.pdf -90             # anticlockwise

The new file is named after the source: `scan_rotated.pdf`.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from _shared import created, default_output, fail, main_wrapper, page_list, require, resolve  # noqa: E402

pdfium, = require("pypdfium2")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file")
    parser.add_argument("degrees", help="90, 180, 270 or -90 (clockwise; -90 is anticlockwise)")
    parser.add_argument("--pages", default="all", help="pages to rotate, e.g. 1-3,5 (default: every page)")
    args = parser.parse_args()

    path = resolve(args.file)
    if not path.is_file():
        return fail(f"no such file: {path}")
    try:
        turn = int(str(args.degrees).strip().rstrip("°"))
    except ValueError:
        return fail(f"degrees must be 90, 180, 270 or -90, not {args.degrees!r}")
    if turn % 90:
        return fail(f"degrees must be a multiple of 90, not {turn}")
    doc = pdfium.PdfDocument(str(path))
    try:
        pages = sorted(set(page_list(args.pages, len(doc))))
    except ValueError as exc:
        return fail(str(exc))
    for i in pages:
        page = doc[i]
        page.set_rotation((page.get_rotation() + turn) % 360)
    out = default_output(path.with_name(f"{path.stem}_rotated.pdf"), ".pdf")
    doc.save(str(out))
    print(created(out, pages=len(pages), degrees=turn % 360))
    return 0


if __name__ == "__main__":
    sys.exit(main_wrapper(main))
