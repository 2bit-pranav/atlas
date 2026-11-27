---
name: docx
description: Change words inside existing Word documents keeping their formatting and pictures, convert Word documents (.docx) to PDF, write new ones from Markdown, and change paragraphs or table cells in existing ones. Use this to turn a .docx into a PDF, produce a new Word document, or edit one. Its script, run with run_skill: docx_to_pdf.py. To read or search a .docx, or compare two versions, use the read_file tool; no skill is needed.
---

# Word documents

Reading is the `read_file` tool, not this skill. Use `run_skill` to run the
script below. Do not write `python-docx` code yourself.

## Change words in a Word document that exists

A name, a number, a date to change, in one file or many: call **`replace_in_doc`**.
It changes only those words inside a copy of each file; the layout, fonts,
pictures and tables stay exactly as they were. Do not read the files first, and
never make the document again with `create_file` to change it: that loses
its formatting and pictures.

```
replace_in_doc(files=["offer.docx"], old=["Acme Ltd", "Invoice no 104"], new=["Apex Ltd", "Invoice no 105"])
```

Give every file in one call, and one `new` text for each `old` one, in the same
order. For a short value put the word before it in both ("Invoice no 104", not
"104"), so only that one changes. The new text must be what the user wrote.
The copies are saved in a folder named `edited`.

To add text, put the words it goes after in `old` and the same words followed
by the new text in `new`, in the same call as any other change:

```
replace_in_doc(files=["form.pdf"], old=["Faculty Name Prof. A", "Batch / Division"], new=["Faculty Name Prof. B", "Batch / Division D20C"])
replace_in_doc(files=["form.pdf"], old=["Sign"], new=["Sign\nSubmitted on 10 Nov 2026"])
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

To rewrite one whole paragraph or table cell of an existing document, read it
with `read_file`, then call **`edit_docx`** with the id it printed and the new text. A paragraph is `b12`;
a table cell is `t1.r3.c3` (table 1, row 3, column 3), read off the row
numbers `read_file` shows:

```
edit_docx(path="report.docx", block="t1.r3.c3", text="18 days")
```

Change one paragraph or cell per call. Do not rebuild the whole document
with `create_file` to change part of it: it is saved as a new file and
everything you did not copy exactly is lost.

Legacy `.doc` is not supported: ask the user to save it as `.docx`.
