---
name: docx
description: "Convert a Word document (.docx) to PDF. Do NOT use it to read or summarise one: use read_file."
---

# Word documents

Run this with `run_skill`. Do not read the document first: the script converts it in
one call and never replaces a file.

```
run_skill(skill="docx", script="docx_to_pdf.py", args=["<file>"])
```

This needs Microsoft Word or LibreOffice. If the script says neither is installed,
tell the user.

Legacy `.doc` is not supported: ask the user to save it as `.docx`.
