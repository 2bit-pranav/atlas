"""What a document says survives being read, copied and written again, however it was made and however the
model copied it (agent/ingest/word_blocks.py, agent/tools/writing/)."""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import messy
import pytest
from docx import Document

from agent.ingest.word_blocks import docx_blocks
from agent.tools.reading.word import _joined, block_text
from agent.tools.writing.markdown import parse_markdown, plain, tidy
from agent.tools.writing.references import expand
from agent.tools.writing.write import create


def _shown(path: Path) -> str:
    blocks, _ = docx_blocks(path, "0" * 64, path.parent / "assets")
    return _joined([block_text(b, path.name) for b in blocks])


#: How a model has copied what it read: as it is, and with some of the notation lost.
COPIES = {
    "as it is": lambda t: t,
    "addresses dropped": lambda t: re.sub(r"(?m)\s*\[(?:b|r)\d+[^\]\n]*\]$|^\[t\d+: table.*\n", "", t),
    "block ids dropped": lambda t: re.sub(r"\[b\d+, section", "[section", t),
    "table rules dropped": lambda t: re.sub(r"(?m)^\|(?:---\|)+\n", "", t),
    "brackets and outer pipes dropped": lambda t: re.sub(r"(?m)^\| (.*) \|(?: \[r\d+\])?$", r"\1",
                                                         re.sub(r"(?m)^\[(t\d+: table.*)\]$", r"\1", t)),
}


@pytest.mark.parametrize("copied", COPIES)
@pytest.mark.parametrize("name", messy.ALL)
def test_a_document_read_and_written_again_says_the_same(tmp_path, name, copied) -> None:
    source = messy.ALL[name](tmp_path / name)
    content = expand(COPIES[copied](_shown(source)), lambda f: tmp_path / f)
    create(tmp_path / "again.docx", content)
    # A typed bullet becomes a list's own, and a list's numbers are Word's: neither is a word of the text.
    said = Counter(w for w in messy.words(source) if w != "•")
    assert Counter(messy.words(tmp_path / "again.docx")) == said
    assert len(Document(str(tmp_path / "again.docx")).tables) == len(Document(str(source)).tables)


def test_a_word_file_is_read_as_the_markdown_it_looks_like(tmp_path) -> None:
    report = _shown(messy.club_report(tmp_path / "r.docx"))
    assert "# Robotics Club [b1, section 1]" in report and "### What we did [" in report        # titles by size alone
    assert "**Club code**:RC7" in report                                             # a mark Markdown reads
    assert "met **four** times and finished the ~~line follower~~ maze solver." in report
    assert re.search(r"^- Soldered the motor board \[b\d+\]\n- Tested both sensors", report, re.M)
    assert re.search(r"^1\. Book .*\n2\. Order .*\n3\. Register ", report, re.M)
    assert "| Spending in August |  |  |" in report                                            # merged: said once
    letter = _shown(messy.offer_letter(tmp_path / "l.docx"))
    assert "Travel is paid." in letter and "[our page](https://example.com/interns)" in letter
    assert r"| Location | Pune \| Remote | [r3]" in letter


def test_headings_in_a_row_do_not_drag_each_other_to_the_next_page(tmp_path) -> None:
    create(tmp_path / "again.docx", _shown(messy.lab_manual(tmp_path / "m.docx")))
    run = longest = 0
    for p in Document(str(tmp_path / "again.docx")).paragraphs:
        own = p.paragraph_format.keep_with_next
        run = run + 1 if (own if own is not None else p.style.paragraph_format.keep_with_next) else 0
        longest = max(longest, run)
    assert longest <= 2                      # a heading and the smaller one under it


#: Markdown a parser hides, joins or renames unless told otherwise.
ROUGH = """Dear <Your Name>,
<div>inside a tag</div>
[Phone]: 98200

Name: Asha
Class: D16

    indented by hand
Totals
---
<!-- a comment --> kept
Roll | Name
7 | Asha | late

• one
• two

1. first

text between

2. second

~~old~~ [site](https://example.com) <br> below ____________
_______________
| a | b |
|---|---|
| 1 | 2 | 3 |
"""


@pytest.mark.parametrize("suffix", [".docx", ".pdf"])
def test_rough_markdown_loses_no_word(tmp_path, suffix) -> None:
    create(tmp_path / f"r{suffix}", ROUGH)
    if suffix == ".docx":
        text = " ".join(messy.words(tmp_path / "r.docx"))
    else:
        import pymupdf

        with pymupdf.open(str(tmp_path / "r.pdf")) as doc:
            text = " ".join(" ".join(page.get_text() for page in doc).split())
    for said in ("<Your Name>,", "<div>inside a tag</div>", "[Phone]: 98200", "indented by hand", "Totals", "a comment",
                 "Roll", "late", "one", "first", "text between", "second", "old", "site", "below ____________"):
        assert said in text, said
    assert "Asha Class" not in plain(parse_markdown("Name: Asha\nClass: D16")[0].runs)      # each line its own


def test_lists_count_from_the_number_written(tmp_path) -> None:
    create(tmp_path / "l.docx", "1. a\n2. b\n\ntext\n\n1. c\n\ntext\n\n4. d\n5. e")
    doc = Document(str(tmp_path / "l.docx"))
    root = doc.part.numbering_part.element
    starts = [root.num_having_numId(p._p.pPr.numPr.numId.val).xpath("w:lvlOverride/w:startOverride/@w:val")[0]
              for p in doc.paragraphs if p.text in "abcde" and p._p.pPr.numPr is not None]
    assert starts == ["1", "1", "1", "4", "4"]


def test_text_wrapped_to_a_width_is_one_paragraph() -> None:
    line = "a line of a page that was wrapped to its width by the reader it came from"
    assert plain(parse_markdown(f"{line}\n{line}\nand the end")[0].runs).count("\n") == 0


def test_tidy_leaves_other_text_alone() -> None:
    for text in ("# Plan [draft]\n\nSee [b2 notes](x) and r2: not a row, as in [section 3]\n\n| a | b |\n|---|---|\n| 1 | 2 |\n",
                 "```\na | b\nc | d\n____\n```", "- a | b\n- c | d", "One a | b in a sentence."):
        assert re.sub(r"\n+", "\n", tidy(text)).strip() == re.sub(r"\n+", "\n", text).strip()


def test_a_pdf_table_has_lines(tmp_path) -> None:
    import pymupdf

    create(tmp_path / "t.pdf", "| a | b |\n|---|---|\n| 1 | 2 |")
    with pymupdf.open(str(tmp_path / "t.pdf")) as doc:
        assert sum(d["type"] == "s" for d in doc[0].get_drawings()) >= 4
