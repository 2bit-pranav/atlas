---
name: docx
description: "Convert a Word document (.docx) to PDF, and only that: read_file reads one, create_file writes one."
---

# Word documents

To turn a Word document into a PDF, run this with `run_skill`. The one call does the whole
job from the file itself and saves the PDF as a new file.

```
run_skill(skill="docx", script="docx_to_pdf.py", args=["<file>"])
```

It uses Microsoft Word or LibreOffice. If the script says both are missing, tell the user.

For a legacy `.doc`, ask the user to save it as `.docx` first.
