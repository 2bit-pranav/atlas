---
name: pdf
description: "Merge, split or rotate PDFs, take chosen pages out of them, or turn a PDF into a Word document. Reading one is read_file's job."
---

# PDFs

Run these with `run_skill`. Each script does the whole job in one call, from the file
itself, and saves its result as a new file.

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
