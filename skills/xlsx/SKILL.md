---
name: xlsx
description: Change words inside existing workbooks keeping their formatting and charts, combine Excel workbooks or sheets, export sheets as CSV, create spreadsheets from Markdown tables, and change cells in existing ones. Its scripts, run with run_skill: combine_xlsx.py (args: the new .xlsx, then the workbooks; this is how to combine or merge workbooks), xlsx_to_csv.py. To read a workbook or compute totals, use the read_file tool (its sql argument); no skill is needed.
---

# Spreadsheets

Reading and totals are the `read_file` tool, not this skill. Run the scripts
below with `run_skill`.

`python` is already the right interpreter -- do not look for another one, and
do not run `pip install` to fix a complaint about a missing library. That is
a setup problem to report to the user.

## Change words in a workbook that exists

A name or a word to change, in one file or many: call **`edit_file`**. It changes
every text cell that has it, in the file itself; numbers, formulas, charts and
formatting stay as they were, and the version before is kept, so the user can undo it.

```
edit_file(path="marks.xlsx", old=["Acme Ltd", "Invoice no 104"], new=["Apex Ltd", "Invoice no 105"])
```

To set a cell, a number included, give its address as `old` (`read_file` shows the
row numbers and column letters):

```
edit_file(path="sales.xlsx", old=["Mar!B2", "Mar!B3"], new=["5000", "2950"])
```

## Combine and export

These need no reading first, and one call does every file or sheet.

Several workbooks, chosen sheets (`file.xlsx:Sheet`) or CSVs into one
workbook, a sheet each:

```
run_skill(skill="xlsx", script="combine_xlsx.py", args=["combined.xlsx", "jan.xlsx", "feb.xlsx:Sales", "mar.csv"])
```

Add `--stack` to append all rows into one sheet instead (the headers must
match; a `source` column records where each row came from).

Export every sheet as CSV, one file each (add `--sheet Mar` for just one):

```
run_skill(skill="xlsx", script="xlsx_to_csv.py", args=["<file>"])
```

## A table from many files

Invoices, receipts, CVs: the same facts in many files, one row each. Do not read
them one by one. Call **`read_file`** once with `fields`; it reads every file,
checks each value against its file, adds up the amounts and saves the table as a CSV:

```
read_file(path="invoices", fields=["vendor", "date", "amount due"])
read_file(path="invoices/*.pdf", fields=["vendor", "date", "amount due"])
```

`path` is a folder or a pattern. Give the user the totals it reports, exactly. To
make the spreadsheet, put the reference it gives on its own line in `create_file`
(`{{invoices_fields.csv sql: SELECT * FROM invoices_fields}}`): never retype the rows.

## Create or change a spreadsheet

Do not use `run_skill` for this. Call the **`create_file`** tool
with the whole workbook as **Markdown**: every Markdown table becomes a
sheet, named after the heading above it; numbers become real numbers.

```
## Mar
| region | revenue |
|---|---|
| North | 4100.5 |
```

To change part of an existing workbook, use `edit_file` (above): a workbook rebuilt
with `create_file` is a new file, and anything not copied exactly is lost.

## Things that bite

- `.xls` is not supported. Ask the user to save as `.xlsx`.
- **If a script says a library is missing, tell the user. Do not install it.**
