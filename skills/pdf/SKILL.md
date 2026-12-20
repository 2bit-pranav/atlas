---
name: pdf
description: Merge, split, rotate and convert PDF files. Use this to combine PDFs or chosen pages, split one into parts, turn pages, or make a Word document from a PDF. Its scripts, run with run_skill: merge_pdf.py (args: the new file, then the PDFs), split_pdf.py, rotate_pdf.py, pdf_to_docx.py. Do NOT use it to read, search or summarise a PDF (use read_file) or to change the words in one.
---

# PDFs

Run these with `run_skill`. Do not read the file first and do not write PDF code
yourself: each script does the whole job in one call and never replaces a file.

Combine files, or chosen pages of them, in the order given (`5-` runs to the last page):

```
run_skill(skill="pdf", script="merge_pdf.py", args=["combined.pdf", "a.pdf", "b.pdf:2-5", "c.pdf:1,3"])
```

Split into one file per page, or one per range:

```
run_skill(skill="pdf", script="split_pdf.py", args=["<file>"])
run_skill(skill="pdf", script="split_pdf.py", args=["<file>", "1-3", "4-10", "11-"])
```

Rotate pages clockwise (90, 180, 270; -90 is anticlockwise), all or some:

```
run_skill(skill="pdf", script="rotate_pdf.py", args=["<file>", "90"])
run_skill(skill="pdf", script="rotate_pdf.py", args=["<file>", "180", "--pages", "2-3"])
```

Make a Word document from a PDF (`--pages 1-3` for part of it):

```
run_skill(skill="pdf", script="pdf_to_docx.py", args=["<file>"])
```
