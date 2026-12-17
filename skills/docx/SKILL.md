---
name: docx
description: Change words inside existing Word documents keeping their formatting and pictures, convert Word documents (.docx) to PDF, write new ones from Markdown, and change paragraphs or table cells in existing ones. Use this to turn a .docx into a PDF, produce a new Word document, or edit one. Its script, run with run_skill: docx_to_pdf.py. To read or search a .docx, or compare two versions, use the read_file tool; no skill is needed.
---

# Word documents

Reading is the `read_file` tool, not this skill. Use `run_skill` to run the
script below. Do not write `python-docx` code yourself.

## Change a Word document that exists

Call **`edit_file`**. It changes the file itself, only what you name; the layout,
fonts, pictures and tables stay as they were, and the version before is kept, so the user can undo it.

```
edit_file(path="offer.docx", old=["Acme Ltd", "Invoice no 104"], new=["Apex Ltd", "Invoice no 105"])
```

One `new` text for each `old` one, in the same order; each is changed everywhere it
appears, headers included. For a short value put the word before it in both
("Invoice no 104", not "104"), so only that one changes. Several files: give a list
in `path`. For a changed version under another name, `copy_file` first and edit the copy.

To add text, put the words it goes after in `old` and the same words followed
by the new text in `new`:

```
edit_file(path="form.docx", old=["Batch / Division"], new=["Batch / Division D20C"])
edit_file(path="form.docx", old=["Sign"], new=["Sign\nSubmitted on 10 Nov 2026"])
```

The first fills the empty table cell beside "Batch / Division"; the second, with
a line break, adds a line below "Sign".

By the ids `read_file` printed: a paragraph (`b12`) or a table cell (`t1.r3.c3`,
table 1, row 3, column 3) gets the new text; several lines make several paragraphs.
A range (`b6-b9`) or a table (`t1`) with `new=""` is deleted. To reorder, move a
section or blocks, formatting and all:

```
edit_file(path="report.docx", old=["t1.r3.c3"], new=["18 days"])
edit_file(path="handbook.docx", old=[], new=[], move="section 3", before="section 2")
```

## Convert to PDF

Do not read the document first: the script converts it in one call.

```
run_skill(skill="docx", script="docx_to_pdf.py", args=["<file>"])
```

This needs Microsoft Word or LibreOffice. If the script says neither is
installed, follow its hint: read the document with `read_file` and create the
PDF from that Markdown with `create_file`.

A template's blanks ({{Name}}, [Client Name], <<date>>) are filled the same way:
`old` is each blank as written, `new` its value from the user's message or saved
details.

## Create or change a document

Do not use `run_skill` for this. Call the **`create_file`** tool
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

To change part of an existing document, use `edit_file` (above): a document
rebuilt with `create_file` is a new file, and everything not copied exactly is lost.

Legacy `.doc` is not supported: ask the user to save it as `.docx`.
