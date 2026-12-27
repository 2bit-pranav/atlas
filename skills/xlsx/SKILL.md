---
name: xlsx
description: "Combine workbooks, sheets or CSVs into one workbook, or export sheets as CSV. Reading one and working out totals is read_file's job."
---

# Spreadsheets

Run these with `run_skill`. One call does every file or sheet, from the files
themselves, and saves its result as a new file.

Several workbooks, chosen sheets (`file.xlsx:Sheet`) or CSVs into one workbook, a sheet each:

```
run_skill(skill="xlsx", script="combine_xlsx.py", args=["combined.xlsx", "jan.xlsx", "feb.xlsx:Sales", "mar.csv"])
```

Add `--stack` to append all rows into one sheet instead (the headers must match; a
`source` column records where each row came from).

Export every sheet as CSV, one file each (add `--sheet Mar` for just one):

```
run_skill(skill="xlsx", script="xlsx_to_csv.py", args=["<file>"])
```

For a legacy `.xls`, ask the user to save it as `.xlsx` first. If a script says a library
is missing, tell the user: installing it is theirs to do.
