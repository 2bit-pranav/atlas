---
name: xlsx
description: Combine Excel workbooks, sheets or CSVs into one workbook, and export sheets as CSV. Its scripts, run with run_skill: combine_xlsx.py (args: the new .xlsx, then the workbooks; this is how to combine or merge workbooks), xlsx_to_csv.py. Do NOT use it to read a workbook or compute totals (use read_file and its sql argument) or to change cells in one.
---

# Spreadsheets

Run these with `run_skill`. Do not read the files first: one call does every file or
sheet and never replaces a file.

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

`.xls` is not supported: ask the user to save it as `.xlsx`. If a script says a library
is missing, tell the user. Do not install it.
