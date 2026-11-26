---
name: docx
description: Change words inside existing Word documents keeping their formatting and pictures, convert Word documents (.docx) to PDF, write new ones from Markdown, and change paragraphs or table cells in existing ones. Use this to turn a .docx into a PDF, produce a new Word document, or edit one. Its script, run with run_skill: docx_to_pdf.py. To read or search a .docx, use the read_docx tool; no skill is needed.
---

# Word documents

Reading is the `read_docx` tool, not this skill. Use `run_skill` to run the
script below. Do not write `python-docx` code yourself.

## Change words in a Word document that exists

A name, a number, a date to change, in one file or many: call **`replace_text`**.
It changes only those words inside a copy of each file; the layout, fonts,
pictures and tables stay exactly as they were. Do not read the files first, and
never make the document again with `create_document` to change it: that loses
its formatting and pictures.

```
replace_text(files=["offer.docx"], old=["Acme Ltd", "Invoice no 104"], new=["Apex Ltd", "Invoice no 105"])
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

## Convert to PDF

Do not read the document first: the script converts it in one call.

```
run_skill(skill="docx", script="docx_to_pdf.py", args=["<file>"])
```

This needs Microsoft Word or LibreOffice. If the script says neither is
installed, follow its hint: read the document with `read_docx` and create the
PDF from that Markdown with `create_document`.

## Summarise or compare

- A summary of a long document, as a file: **`write_summary`**(file, path). It
  reads every page, section by section, and checks each figure.
- A template with blanks ({{Name}}, [Client Name], <<date>>) filled from the user's
  details: **`fill_template`**(template, path, details). Put facts from the
  message in `details`.
- What changed between two versions: **`compare_documents`**(old, new, path).
  Code finds every change; give `path` to write them to a document too.

## Create or change a document

Do not use `run_skill` or `write` for this. Call the **`create_document`** tool
with the whole document as **Markdown**:

- `path`: a file name such as `summary.docx` (it is saved in your workspace)
- `content`: Markdown -- `#` headings, paragraphs, `**bold**`, `- bullets`,
  `1. numbered`, and tables:

```
| Month | Total |
|---|---|
| Jan | 489337.15 |
```

To keep a source document's images, copy the `![...](asset:...)` lines its
reader printed, exactly.

To rewrite one whole paragraph or table cell of an existing document, read it
with `read_docx`, then call **`edit_docx`** with the id it printed and the new text. A paragraph is `b12`;
a table cell is `t1.r3.c3` (table 1, row 3, column 3), read off the row
numbers `read_docx` shows:

```
edit_docx(path="report.docx", block="t1.r3.c3", text="18 days")
```

Change one paragraph or cell per call. Do not rebuild the whole document
with `create_document` to change part of it: it is saved as a new file and
everything you did not copy exactly is lost.

Legacy `.doc` is not supported: ask the user to save it as `.docx`.
