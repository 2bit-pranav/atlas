---
name: xlsx
description: Change words inside existing workbooks keeping their formatting and charts, combine Excel workbooks or sheets, export sheets as CSV, create spreadsheets from Markdown tables, and change cells in existing ones. Its scripts, run with run_skill: combine_xlsx.py (args: the new .xlsx, then the workbooks; this is how to combine or merge workbooks), xlsx_to_csv.py. To read a workbook or compute totals, use the read_xlsx tool (its sql argument); no skill is needed.
---

# Spreadsheets

Reading and totals are the `read_xlsx` tool, not this skill. Run the scripts
below with `run_skill`.

`python` is already the right interpreter -- do not look for another one, and
do not run `pip install` to fix a complaint about a missing library. That is
a setup problem to report to the user.

## Change words in a workbook that exists

A name, a number, a date to change, in one file or many: call **`replace_text`**.
It changes only those words inside a copy of each file; the layout, fonts,
pictures and tables stay exactly as they were. Do not read the files first, and
never make the document again with `create_document` to change it: that loses
its formatting and pictures.

```
replace_text(files=["marks.xlsx"], old=["Acme Ltd", "Invoice no 104"], new=["Apex Ltd", "Invoice no 105"])
```

Give every file in one call, and one `new` text for each `old` one, in the same
order. For a short value put the word before it in both ("Invoice no 104", not
"104"), so only that one changes. The new text must be what the user wrote.
The copies are saved in a folder named `edited`.

Only text cells change this way; set a number with `set_cell`.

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
them one by one. Call **`extract_table`** once; it reads every file, checks each
value against its file and adds the total itself:

```
extract_table(files=["inv-1.pdf", "inv-2.pdf"], columns=["vendor", "date", "amount due"],
              path="invoices.xlsx", total="amount due")
```

`files` can also be a folder. Give the user the total it reports, exactly.

## Create or change a spreadsheet

Do not use `run_skill` or `write` for this. Call the **`create_document`** tool
with the whole workbook as **Markdown**: every Markdown table becomes a
sheet, named after the heading above it; numbers become real numbers.

```
## Mar
| region | revenue |
|---|---|
| North | 4100.5 |
```

To change a value in an existing workbook, call **`set_cell`** with the cell
and the new value; `read_xlsx` shows the row numbers and column letters:

```
set_cell(path="sales.xlsx", cell="Mar!B2", value="5000")
```

One cell per call. Do not rebuild the workbook with `create_document` to
change part of it: it is saved as a new file and anything not copied exactly
is lost.

## Things that bite

- `.xls` is not supported. Ask the user to save as `.xlsx`.
- **If a script says a library is missing, tell the user. Do not install it.**
