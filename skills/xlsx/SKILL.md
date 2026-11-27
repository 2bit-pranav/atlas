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

A name, a number, a date to change, in one file or many: call **`replace_in_doc`**.
It changes only those words inside a copy of each file; the layout, fonts,
pictures and tables stay exactly as they were. Do not read the files first, and
never make the document again with `create_file` to change it: that loses
its formatting and pictures.

```
replace_in_doc(files=["marks.xlsx"], old=["Acme Ltd", "Invoice no 104"], new=["Apex Ltd", "Invoice no 105"])
```

Give every file in one call, and one `new` text for each `old` one, in the same
order. For a short value put the word before it in both ("Invoice no 104", not
"104"), so only that one changes. The new text must be what the user wrote.
The copies are saved in a folder named `edited`.

Only text cells change this way; set a number with `edit_xlsx`.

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

To change a value in an existing workbook, call **`edit_xlsx`** with the cell
and the new value; `read_file` shows the row numbers and column letters:

```
edit_xlsx(path="sales.xlsx", cell="Mar!B2", value="5000")
```

One cell per call. Do not rebuild the workbook with `create_file` to
change part of it: it is saved as a new file and anything not copied exactly
is lost.

## Things that bite

- `.xls` is not supported. Ask the user to save as `.xlsx`.
- **If a script says a library is missing, tell the user. Do not install it.**
