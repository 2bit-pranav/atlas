---
name: pdf
description: Change words inside existing PDFs (a name, a number) keeping their layout and pictures, merge, split and convert PDF documents, and create PDFs from Markdown. Use this to edit text in a PDF, combine PDFs or chosen pages, split one into parts, turn one into a Word document, or write a new PDF. Its scripts, run with run_skill: merge_pdf.py (args: the new file, then the PDFs), split_pdf.py, pdf_to_docx.py. To read or search a PDF, use the read_pdf tool; no skill is needed.
---

# PDFs

Reading is the `read_pdf` tool, not this skill. Use `run_skill` to run the
scripts below. Do not write PDF code yourself.

Facts from many PDFs into a spreadsheet (invoices, receipts): `extract_table`
on the PDFs as they are. A summary of a long PDF: `write_summary`. Never merge
or split for those.

## Change words in a PDF that exists

A name, a number, a date to change, in one file or many: call **`replace_text`**.
It changes only those words inside a copy of each file; the layout, fonts,
pictures and tables stay exactly as they were. Do not read the files first, and
never make the document again with `create_document` to change it: that loses
its formatting and pictures.

```
replace_text(files=["a.pdf", "b.pdf"], old=["Acme Ltd", "Invoice no 104"], new=["Apex Ltd", "Invoice no 105"], pages="1")
```

Give every file in one call, and one `new` text for each `old` one, in the same
order. For a short value put the word before it in both ("Invoice no 104", not
"104"), so only that one changes. The new text must be what the user wrote.
The copies are saved in a folder named `edited`.

To add text, put the words it goes after in `old` and the same words followed
by the new text in `new`, in the same call as any other change:

```
replace_text(files=["form.pdf"], old=["Faculty Name Prof. A", "Batch / Division"], new=["Faculty Name Prof. B", "Batch / Division D20C"])
replace_text(files=["form.pdf"], old=["Sign"], new=["Sign\nSubmitted on 10 Nov 2026"])
```

The first fills the empty table cell beside "Batch / Division"; the second, with
a line break, adds a line below "Sign". A PDF cannot move its content down, so
an addition needs blank space there; if there is none, the result says so.

`pages` is optional: the pages to change ("1", "1-2"); leave it out for every page.

## Merge, split, convert

**For these, do not read the file first and do not rebuild it with `create_document`.** The scripts copy pages exactly, images included, in one call.

Combine files, or chosen pages of them, in the order given (`5-` runs to the
last page):

```
run_skill(skill="pdf", script="merge_pdf.py", args=["combined.pdf", "a.pdf", "b.pdf:2-5", "c.pdf:1,3"])
```

Split into one file per page, or one per range:

```
run_skill(skill="pdf", script="split_pdf.py", args=["<file>"])
run_skill(skill="pdf", script="split_pdf.py", args=["<file>", "1-3", "4-10", "11-"])
```

Make an editable Word document (`--pages 1-3` for part of it):

```
run_skill(skill="pdf", script="pdf_to_docx.py", args=["<file>"])
```

## Summarise or compare

- A summary of a long document, as a file: **`write_summary`**(file, path). It
  reads every page, section by section, and checks each figure.
- What changed between two versions: **`compare_documents`**(old, new, path).
  Code finds every change; give `path` to write them to a document too.

## Create a PDF

Do not use `run_skill` or `write` for this. Call the **`create_document`** tool
with the whole document as **Markdown**:

- `path`: a file name such as `summary.pdf` (it is saved in your workspace)
- `content`: Markdown -- `#` headings, paragraphs, `**bold**`, `- bullets`,
  `1. numbered`, and tables:

```
| Month | Total |
|---|---|
| Jan | 489337.15 |
```

To keep a source document's images, copy the `![...](asset:...)` lines
`read_pdf` printed into the Markdown, exactly. This is for a new PDF: to change
words in one that exists, use `replace_text` (above).
