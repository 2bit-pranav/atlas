"""edit_file: words changed inside an existing document, everything else as it was.

What is tested is what code guarantees whatever the model passes: only the
words change (every other part of an Office file byte for byte, every other
pixel of a PDF page), a reader still gets the text in its order, and a file
that cannot be changed completely is not written at all.
"""

from __future__ import annotations

import hashlib
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from helpers import text_of

from agent.ingest import parse
from agent.ingest.store import Store
from agent.tools.documents.base import DocumentError
from agent.tools.documents.pdf_edit import font_key, replace_pdf
from agent.tools.documents.pdf_stream import IDENTITY, inverse, mul, splice, text_objects
from agent.tools.documents.replace import Finder, page_set, pair, pairs, replace_in, unresolved
from agent.tools.documents.tool import document_tools

ARIAL = Path(r"C:\Windows\Fonts\arial.ttf")
windows = pytest.mark.skipif(not ARIAL.is_file(), reason="needs an installed TrueType font (Windows)")

# ------------------------------------------------------------------ finding


def test_shared_words_are_context_not_change() -> None:
    p = pair("roll no 33", "Roll no. 43")
    assert p.core == ("33",) and p.becomes == "43" and p.lead == 2
    added = pair("Dr Smith", "Dr Smith Jr")                              # old kept, words after it: an addition
    assert (added.added, added.below, added.core) == ("Jr", False, ("Dr", "Smith"))
    assert pair("Sign", "Sign\\nSubmitted on 10 Nov").below and pair("Sign", "Sign\nSubmitted").below
    assert not pair("Sign", "Sign Submitted").below
    assert pair("Draft", "").becomes == ""                                # removing words is a change
    assert pair("same text", "Same Text.").becomes == "Text."            # a change of case is a change
    with pytest.raises(DocumentError):
        pair("same text", "same  text")


def test_a_phrase_is_found_by_words_whatever_its_case_or_punctuation() -> None:
    words = "Prepared by John Smith, (john smith) in 2033 for room 33 .".split()
    f = Finder(words)
    hits = f.hits(pair("john smith", "Asha Rao"))
    assert [(h.start, h.text) for h in hits] == [(2, "Asha Rao,"), (4, "(Asha Rao)")]      # its punctuation stays
    assert [(h.inner, h.keep) for h in hits] == [("Asha Rao", (0, 1)), ("Asha Rao", (1, 1))]
    assert [h.start for h in Finder(words).hits(pair("33", "43"))] == [10]                 # never the 33 in 2033
    assert [h.text for h in Finder(["FY2025-26", "report"]).hits(pair("2025", "2026"))] == ["FY2026-26"]
    assert Finder(["room", "12"]).hits(pair("1", "2")) == []                               # too short to be a part


def test_context_picks_one_place_and_a_longer_pair_goes_first() -> None:
    words = "Roll no 33 Sign page 33".split()
    wanted = pairs({"33": "43", "roll no 33": "roll no 43"})
    assert [p.old for p in wanted][0] == ("roll", "no", "33")
    f = Finder(words)
    assert [h.start for h in f.hits(wanted[0])] == [2]
    assert [h.start for h in f.hits(wanted[1])] == [5] and wanted[1] in f.covered


def test_what_cannot_be_decided_is_said_with_the_documents_own_words() -> None:
    f = Finder("Roll no 33 Sign page 33".split())
    bare = pair("33", "43")
    why = unresolved({bare: [f.place(h) for h in f.hits(bare)]})
    assert '"33" is at 2 places' in str(why) and 'old=["no 33"], new=["no 43"]' in str(why)
    missing = pair("roll number 33", "roll number 43")
    why = unresolved({missing: []}, Finder("Roll no 33 Sign".split()))
    assert "was not found" in str(why) and '"33" alone is at' in str(why) and "Roll no 33 Sign" in str(why)
    assert unresolved({bare: []}, covered={bare}) is None                 # another pair did its work


def test_pages_are_read_leniently() -> None:
    assert page_set("") is None and page_set("1") == {1} and page_set("1-3, 5") == {1, 2, 3, 5}
    assert page_set("first page") == {1}
    with pytest.raises(DocumentError):
        page_set("the cover")


# -------------------------------------------------------------------- Office


def _parts(path: Path) -> dict[str, str]:
    with zipfile.ZipFile(path) as z:
        return {i.filename: hashlib.sha256(z.read(i.filename)).hexdigest() for i in z.infolist()}


def _png(path: Path) -> Path:
    from PIL import Image

    Image.new("RGB", (120, 80), (170, 170, 170)).save(path)
    return path


def _docx(path: Path) -> Path:
    from docx import Document
    from docx.shared import Inches, Pt

    d = Document()
    d.sections[0].header.paragraphs[0].text = "Lab journal of John Smith"
    d.add_heading("Experiment 3", 0)
    p = d.add_paragraph("Name: ")
    first = p.add_run("Jo")
    first.bold, first.font.size = True, Pt(16)
    p.add_run("hn Sm").italic = True
    p.add_run("ith, student").underline = True
    t = d.add_table(rows=2, cols=2)
    for (r, c), value in {(0, 0): "Roll no", (0, 1): "33", (1, 0): "Room", (1, 1): "33"}.items():
        t.cell(r, c).text = value
    d.add_picture(str(_png(path.with_name("pic.png"))), width=Inches(1.5))
    d.add_paragraph("Submitted by john smith in 2033.")
    d.save(str(path))
    return path


def test_a_word_file_keeps_every_runs_formatting_and_every_other_part(tmp_path) -> None:
    from docx import Document

    src, dst = _docx(tmp_path / "in.docx"), tmp_path / "out.docx"
    made = replace_in(src, dst, pairs({"john smith": "Asha Rao", "roll no 33": "roll no 43"}))
    assert made.done == {'"john smith" -> "Asha Rao"': 3, '"33" -> "43"': 1}
    d = Document(str(dst))
    assert d.sections[0].header.paragraphs[0].text == "Lab journal of Asha Rao"
    runs = d.paragraphs[1].runs
    assert [r.text for r in runs] == ["Name: ", "Asha Rao", "", ", student"]
    assert runs[1].bold and runs[1].font.size.pt == 16 and runs[3].underline       # the comma stays underlined
    assert d.paragraphs[-1].text == "Submitted by Asha Rao in 2033."
    assert [c.text for row in d.tables[0].rows for c in row.cells] == ["Roll no", "43", "Room", "33"]   # the 33 after "Roll no" only
    assert len(d.inline_shapes) == 1
    before, after = _parts(src), _parts(dst)
    assert list(before) == list(after)
    assert {n for n in before if before[n] != after[n]} == {"word/document.xml", "word/header1.xml"}


def _xlsx(path: Path) -> Path:
    from openpyxl import Workbook
    from openpyxl.chart import BarChart, Reference
    from openpyxl.comments import Comment
    from openpyxl.drawing.image import Image
    from openpyxl.styles import Font
    from openpyxl.worksheet.table import Table

    wb = Workbook()
    ws = wb.active
    ws.title = "Marks"
    for row in (["Student", "Roll no", "Score"], ["John Smith", 33, 91], ["Asha Rao", 34, 85]):
        ws.append(row)
    ws["A5"] = "Prepared by John Smith"
    ws["A5"].font = Font(bold=True)
    ws["C4"] = "=SUM(C2:C3)"
    ws["A2"].comment = Comment("Checked by John Smith", "x")
    ws.add_table(Table(displayName="Results", ref="A1:C3"))
    chart = BarChart()
    chart.add_data(Reference(ws, min_col=3, min_row=1, max_row=3), titles_from_data=True)
    ws.add_chart(chart, "E2")
    ws.add_image(Image(str(_png(path.with_name("pic.png")))), "E18")
    wb.save(str(path))
    return path


def test_a_workbook_changes_text_cells_and_nothing_that_is_a_number_or_formula(tmp_path) -> None:
    from openpyxl import load_workbook

    src, dst = _xlsx(tmp_path / "in.xlsx"), tmp_path / "out.xlsx"
    made = replace_in(src, dst, pairs({"john smith": "Dev Mehta", "Score": "Marks"}))
    assert made.done['"john smith" -> "Dev Mehta"'] == 3
    ws = load_workbook(str(dst))["Marks"]
    assert [c.value for c in ws[2]] == ["Dev Mehta", 33, 91] and ws["A5"].value == "Prepared by Dev Mehta"
    assert ws["A5"].font.bold and ws["C4"].value == "=SUM(C2:C3)" and ws["A2"].comment.text == "Checked by Dev Mehta"
    # A table's column names must equal its header cells, or Excel repairs the file.
    assert ws["C1"].value == "Marks" and [c.name for c in ws.tables["Results"].tableColumns][-1] == "Marks"
    assert len(ws._charts) == 1 and len(ws._images) == 1
    with pytest.raises(DocumentError, match="was not found"):          # 33 is a number here, not text
        replace_in(src, tmp_path / "no.xlsx", pairs({"33": "43"}))


def test_a_presentation_is_the_same_engine(tmp_path) -> None:
    slide = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
             '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
             'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"><p:cSld><p:spTree><p:sp><p:txBody>'
             '<a:p><a:r><a:rPr b="1"/><a:t>Quarterly review by Jo</a:t></a:r><a:r><a:t>hn Smith</a:t></a:r></a:p>'
             '</p:txBody></p:sp></p:spTree></p:cSld></p:sld>')
    src, dst = tmp_path / "deck.pptx", tmp_path / "out.pptx"
    with zipfile.ZipFile(src, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("ppt/slides/slide1.xml", slide)
        z.writestr("ppt/media/image1.png", b"not really a picture")
    made = replace_in(src, dst, pairs({"John Smith": "Asha Rao"}))
    assert made.places == {'"John Smith" -> "Asha Rao"': ["slide 1"]}
    with zipfile.ZipFile(dst) as z:
        assert b'<a:rPr b="1"/><a:t>Quarterly review by Asha Rao</a:t>' in z.read("ppt/slides/slide1.xml")
        assert z.read("ppt/media/image1.png") == b"not really a picture"


def test_what_is_found_is_made_and_the_rest_is_named(tmp_path) -> None:
    """One missing pair blocked a pair that was right (2026-11-16)."""
    from docx import Document

    src, dst = _docx(tmp_path / "in.docx"), tmp_path / "out.docx"
    made = replace_in(src, dst, pairs({"john smith": "Asha Rao", "Jane Doe": "Dev Mehta"}))
    assert made.done == {'"john smith" -> "Asha Rao"': 3}
    assert [(o, str(e)) for o, e in made.skipped] == [("Jane Doe", '"Jane Doe" was not found.')]
    assert "Asha Rao" in Document(str(dst)).paragraphs[-1].text
    dst.unlink()
    with pytest.raises(DocumentError, match='"Jane Doe" was not found'):     # nothing to make: no file
        replace_in(src, dst, pairs({"Jane Doe": "Dev Mehta"}))
    with pytest.raises(DocumentError, match="old Office format"):
        replace_in(tmp_path / "old.doc", dst, pairs({"a b": "c d"}))
    assert not dst.exists()


# ----------------------------------------------------------------------- PDF


def _pdf(path: Path, body: bool = True) -> Path:
    """A cover with a two-row table and a picture, and a page of running text."""
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page()
    kw = {"fontname": "F0", "fontfile": str(ARIAL), "fontsize": 12}
    page.insert_text((72, 80), "Experiment No - 03", fontname="F0", fontfile=str(ARIAL), fontsize=24)
    for row, (label, value) in enumerate((("Name", "John Smith"), ("Roll no", "33"))):
        y = 140 + 30 * row
        page.draw_rect(pymupdf.Rect(72, y - 18, 200, y + 8))
        page.draw_rect(pymupdf.Rect(200, y - 18, 420, y + 8))
        page.insert_text((80, y), label, **kw)
        page.insert_text((208, y), value, **kw)
    page.insert_text((72, 230), "Room 33, second floor.", **kw)
    page.insert_image(pymupdf.Rect(72, 260, 192, 340), filename=str(_png(path.with_name("pic.png"))))
    if body:
        page = doc.new_page()
        page.insert_text((72, 80), "The report was written by John Smith, who thanks the", **kw)
        page.insert_text((72, 96), "department. Cloud platforms such as Amazon Web", **kw)
        page.insert_text((72, 112), "Services and others were compared by cost, by region and by the support they offer.", **kw)
    doc.save(str(path))
    return path


def _read(path: Path, page: int = 0) -> str:
    """The page as Atlas's reader gives it (ingest/parse.py)."""
    doc = parse.pdf_open(path)
    try:
        return " ".join(doc[page].get_textpage().get_text_range().split())
    finally:
        doc.close()


@windows
def test_a_pdf_keeps_its_pages_its_pictures_and_its_reading_order(tmp_path) -> None:
    import pymupdf

    src, dst = _pdf(tmp_path / "in.pdf"), tmp_path / "out.pdf"
    made = replace_pdf(src, dst, pairs({"john smith": "Asha Rao", "roll no 33": "roll no. 43"}))
    assert made.done == {'"john smith" -> "Asha Rao"': 2, '"33" -> "43"': 1}
    assert made.notes == ["1 picture on the changed pages may show the old text too; pictures are not changed"]
    # The reader gets the same text in the same order, with only the words changed: the new
    # value beside its label, not at the foot of the page.
    assert _read(dst) == _read(src).replace("John Smith", "Asha Rao").replace("Roll no 33", "Roll no 43")
    assert "Room 33" in _read(dst)                                        # the other 33 is left
    assert _read(dst, 1) == _read(src, 1).replace("John Smith", "Asha Rao")
    a, b = pymupdf.open(str(src)), pymupdf.open(str(dst))
    assert len(a) == len(b) and [len(p.get_images()) for p in a] == [len(p.get_images()) for p in b]
    assert dst.stat().st_size < src.stat().st_size + 60_000              # the font is cut down to the letters drawn


@windows
def test_the_line_moves_with_a_longer_or_shorter_word_and_a_wrapped_phrase_is_kept_together(tmp_path) -> None:
    import pymupdf

    src, dst = _pdf(tmp_path / "in.pdf"), tmp_path / "out.pdf"
    replace_pdf(src, dst, pairs({"John Smith": "Dr Anantharaman Iyer", "Amazon Web Services": "AWS"}), {2})
    page = pymupdf.open(str(dst))[1]
    words = {w[4]: w for w in page.get_text("words")}
    assert words["who"][0] > words["Iyer,"][2]                           # what follows moved along, no overlap
    assert _read(dst, 1) == (_read(src, 1).replace("John Smith", "Dr Anantharaman Iyer")
                             .replace("Amazon Web Services", "AWS"))
    assert _read(dst) == _read(src)                                      # page 1 was not asked for


@windows
def test_a_pdf_that_cannot_be_changed_completely_is_not_written(tmp_path) -> None:
    src, dst = _pdf(tmp_path / "in.pdf"), tmp_path / "out.pdf"
    with pytest.raises(DocumentError, match="does not fit"):
        replace_pdf(src, dst, pairs({"roll no 33": "roll no " + "4" * 60}))
    with pytest.raises(DocumentError, match=r'"33" is at 2 places .*old=\["no 33"\], new=\["no 43"\]'):
        replace_pdf(src, dst, pairs({"33": "43"}))
    with pytest.raises(DocumentError, match="was not found on page 2"):
        replace_pdf(src, dst, pairs({"roll no 33": "roll no 43"}), {2})


def test_a_standard_font_is_its_own_typeface_and_a_missing_one_is_replaced_and_said(tmp_path, monkeypatch) -> None:
    import pymupdf

    from agent.tools.documents import pdf_edit

    src, dst = tmp_path / "in.pdf", tmp_path / "out.pdf"
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 80), "Invoice for John Smith", fontname="tiro", fontsize=12)
    doc.save(str(src))
    made = replace_pdf(src, dst, pairs({"John Smith": "Asha Rao"}))
    assert made.notes == [] and _read(dst) == "Invoice for Asha Rao"       # Times-Roman is in every reader
    if ARIAL.is_file():
        monkeypatch.setattr(pdf_edit, "_FONTS", {})                        # as if Arial were not installed
        made = replace_pdf(_pdf(tmp_path / "arial.pdf", body=False), dst, pairs({"John Smith": "Asha Rao"}))
        assert made.notes[0].startswith("the new text is set in a standard font") and "Asha Rao" in _read(dst)


def test_font_names_are_matched_to_the_registrys() -> None:
    assert font_key("ABCDEF+TimesNewRomanPS-BoldMT", False, False) == "timesnewromanbold"
    assert font_key("ArialMT", False, False) == "arial" and font_key("Calibri", True, True) == "calibribolditalic"
    assert font_key("Verdana-Oblique", False, False) == "verdanaitalic"


def test_the_page_commands_are_followed_far_enough_to_put_text_back_in_order() -> None:
    stream = (b"q 1 0 0 -1 0 792 cm 100 300 200 40 re W* n q .5 0 0 .5 100 300 cm "
              b"BT /F1 12 Tf 1 0 0 -1 0 20 Tm (Name \\(x\\)) Tj ET "
              b"BT /F1 12 Tf 1 0 0 -1 80 20 Tm [<0041> -20 <0042>] TJ ET Q Q "
              b"BT 72 700 Td (free) Tj ET")
    found = text_objects(stream, lambda x, y: (x, 792 - y))
    assert [tuple(round(v, 1) for v in o.origin) for o in found] == [(100.0, 310.0), (140.0, 310.0), (72.0, 92.0)]
    assert found[0].clip == (100.0, 300.0, 300.0, 340.0) and found[2].clip is None
    assert found[0].shows((120, 305, 280, 335)) and not found[0].shows((120, 305, 320, 335))
    assert stream[found[0].start:found[0].end].startswith(b"BT") and stream[:found[0].end].endswith(b"ET")
    # Commands written for the plain page, dropped in under a transform, are drawn where they were meant.
    out = splice(stream, [(found[1].end, found[1].ctm, b"BT (new) Tj ET")])
    back = inverse(found[1].ctm)
    assert back is not None and all(abs(v - w) < 1e-9 for v, w in zip(mul(back, found[1].ctm), IDENTITY, strict=True))
    assert out is not None and out.index(b"(new)") > out.index(b"<0042>") and out.index(b"(new)") < out.index(b"(free)")
    assert text_objects(b"BI /W 1 ID x EI", lambda x, y: (x, y)) is None      # an inline image: not followed


# ------------------------------------------------------------------ the tool


@pytest.fixture
def env(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    tools = document_tools(ws, lambda p: p.relative_to(ws).as_posix(), lambda p: ws / p, Store(tmp_path / "parsed"),
                           "c1", set())
    return SimpleNamespace(ws=ws, **tools)


def test_an_edit_changes_the_file_itself_and_undo_puts_it_back(env) -> None:
    """A changed copy beside the original was a second file the model tried to move back over it
    (64 refused moves in one run, 2026-12-17): the file itself changes, and the version before is kept."""
    from docx import Document

    original = _docx(env.ws / "a.docx").read_bytes()
    out = text_of(env.edit_file(path="a.docx", old=["john smith", "roll no 33"], new=["Asha Rao", "roll no. 43"]))
    assert "Edited 1 of 1 file" in out and "Checked by code" in out and "undo" in out
    d = Document(str(env.ws / "a.docx"))
    assert d.paragraphs[-1].text == "Submitted by Asha Rao in 2033." and d.tables[0].cell(0, 1).text == "43"
    assert sorted(p.name for p in env.ws.iterdir() if not p.name.startswith(".")) == ["a.docx", "pic.png"]
    # A second edit builds on the first; undo goes back one edit at a time.
    from agent.tools.documents.versions import Versions
    env.edit_file(path="a.docx", old=["Asha Rao"], new=["Asha R. Rao"])
    kept = Versions(env.ws)
    assert kept.restore(env.ws / "a.docx") is not None
    assert Document(str(env.ws / "a.docx")).paragraphs[-1].text == "Submitted by Asha Rao in 2033."
    kept.restore(env.ws / "a.docx")
    assert (env.ws / "a.docx").read_bytes() == original
    assert kept.restore(env.ws / "a.docx") is None
    assert "undo" not in env.edit_file.tool_spec["inputSchema"]["json"]["properties"]   # the user's, not the model's
    assert len(list((env.ws / ".versions").glob("01*"))) == 2       # what the two undos replaced is still kept


def test_several_files_and_a_folder_get_the_same_edits(env) -> None:
    for name in ("a.docx", "b.docx"):
        _docx(env.ws / name)
    out = text_of(env.edit_file(path=["a.docx", "b.docx"], old=['<|"|>john smith<|"|>'], new=["Asha Rao"]))   # Gemma's marks
    assert "Edited 2 of 2 files" in out
    folder = env.ws / "reports"
    folder.mkdir()
    for name in ("x.docx", "y.docx"):
        _docx(folder / name)
    (folder / "notes.txt").write_text("john smith")
    assert "Edited 2 of 2 files" in text_of(env.edit_file(path="reports", old=["john smith"], new=["Asha Rao"]))
    assert (folder / "notes.txt").read_text() == "john smith"                 # a folder means its documents
    out = env.edit_file(path="a.docx", old=["john smith", "33"], new=["Asha Rao"])
    assert out["status"] == "error" and "one new text for each old one" in text_of(out)


def test_a_short_value_found_twice_is_asked_about_and_a_failed_file_is_named(env) -> None:
    _docx(env.ws / "a.docx")
    _xlsx(env.ws / "b.xlsx")
    out = env.edit_file(path="a.docx", old=["33"], new=["43"])
    assert out["status"] == "error" and '"33" is at 2 places' in text_of(out)
    out = text_of(env.edit_file(path=["a.docx", "b.xlsx"], old=["roll no 33"], new=["roll no. 43"]))
    assert "Edited 1 of 2 files" in out and "NOT changed" in out and "b.xlsx" in out.split("NOT changed")[1]
    out = env.edit_file(path="missing.pdf", old=["john smith"], new=["Asha Rao"])
    assert out["status"] == "error" and "no file missing.pdf" in text_of(out) and str(env.ws) not in text_of(out)


def test_a_text_file_is_edited_exactly_and_keeps_its_line_endings(env) -> None:
    notes = env.ws / "notes.md"
    notes.write_bytes(b"# Plan\r\n\r\n    indent kept\r\nNorthwind, then Northwind again.\r\n")
    out = text_of(env.edit_file(path="notes.md", old=["    indent kept\nNorthwind"], new=["    still kept\nHalden"]))
    assert "Edited 1 of 1 file" in out
    assert notes.read_bytes() == b"# Plan\r\n\r\n    still kept\r\nHalden, then Northwind again.\r\n"
    out = text_of(env.edit_file(path="notes.md", old=["Northwind", "not there"], new=["Halden", "x"]))
    assert '"Northwind" -> "Halden"' in out and '"not there" was not found' in out
    from agent.tools.documents.versions import Versions
    Versions(env.ws).restore(notes)
    assert b"Halden, then Northwind again." in notes.read_bytes()


def test_the_policy_changes_the_files_in_place_and_the_card_shows_the_words(tmp_path) -> None:
    from agent.config.settings import TIERS
    from agent.safety.grid import EDITS_IN_PLACE, effects, placed_or_elsewhere, verdict
    from agent.safety.scope import Scope
    from agent.tools.manager import ATLAS_TOOLS

    ws = tmp_path / "ws"
    ws.mkdir()
    scope = Scope(ws, folders=[])
    got = effects("edit_file", {"path": ["a.pdf", str(tmp_path / "Elsewhere" / "b.docx")],
                                "old": ["Acme Ltd"], "new": ["Apex Ltd"]}, None, scope)
    assert {(e.action, e.path) for e in got} == {("change", ws / "a.pdf"), ("change", tmp_path / "Elsewhere" / "b.docx")}
    first = next(e for e in got if e.path == ws / "a.pdf")
    assert placed_or_elsewhere(first, scope) == "workspace" and verdict("ask", "workspace", "change") == "run"
    assert first.what == '"Acme Ltd" -> "Apex Ltd"'
    assert "edit_file" in EDITS_IN_PLACE and "edit_file" in ATLAS_TOOLS and "tools.atlas.edit_file" in TIERS


# -------------------------------------------------------------- additions


def test_an_addition_fills_the_empty_cell_beside_or_adds_a_paragraph_below_in_word(tmp_path) -> None:
    """The model asked for both additions it was given this way, unprompted (2026-11-17)."""
    from docx import Document

    d = Document()
    t = d.add_table(rows=2, cols=2)
    t.cell(0, 0).paragraphs[0].add_run("Batch / Division").bold = True
    t.cell(1, 0).text, t.cell(1, 1).text = "Roll no", "33"
    d.add_paragraph().add_run("Sign").italic = True
    d.add_paragraph("Last line.")
    src, dst = tmp_path / "in.docx", tmp_path / "out.docx"
    d.save(str(src))
    made = replace_in(src, dst, pairs({"Batch / Division": "Batch / Division D20C", "Sign": "Sign\nSubmitted on 10 Nov",
                                       "roll no 33": "roll no 43"}))
    assert made.skipped == [] and len(made.done) == 3
    out = Document(str(dst))
    cell = out.tables[0].cell(0, 1).paragraphs[0]
    assert cell.text == "D20C" and not cell.runs[0].bold                         # the value, not bold like its label
    assert out.tables[0].cell(0, 0).text == "Batch / Division" and out.tables[0].cell(1, 1).text == "43"
    texts = [p.text for p in out.paragraphs]
    assert texts[texts.index("Sign") + 1] == "Submitted on 10 Nov" and texts[-1] == "Last line."
    assert out.paragraphs[texts.index("Sign") + 1].runs[0].italic                  # looks like the line it follows
    with pytest.raises(DocumentError, match="set the cell"):                         # a workbook: by its address
        replace_in(_xlsx(tmp_path / "w.xlsx"), tmp_path / "w2.xlsx", pairs({"Prepared by": "Prepared by Asha"}))


@windows
def test_an_addition_in_a_pdf_goes_in_the_empty_cell_or_on_a_blank_line_and_reads_in_order(tmp_path) -> None:
    import pymupdf

    src, dst = tmp_path / "in.pdf", tmp_path / "out.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    kw = {"fontname": "F0", "fontfile": str(ARIAL), "fontsize": 12}
    for row, (label, value) in enumerate((("Name", "John Smith"), ("Division", ""))):
        y = 140 + 30 * row
        page.draw_rect(pymupdf.Rect(72, y - 18, 200, y + 8))
        page.draw_rect(pymupdf.Rect(200, y - 18, 420, y + 8))
        page.insert_text((80, y), label, **kw)
        if value:
            page.insert_text((208, y), value, **kw)
    page.insert_text((72, 300), "Sign", **kw)
    page.insert_text((72, 400), "Remarks follow on the next page.", **kw)
    doc.save(str(src))
    made = replace_pdf(src, dst, pairs({"Division": "Division D20C", "Sign": "Sign\nSubmitted on 10 Nov"}))
    assert made.skipped == [] and len(made.done) == 2
    words = {w[4]: w for w in pymupdf.open(str(dst))[0].get_text("words")}
    assert 200 < words["D20C"][0] < 420 and abs(words["D20C"][3] - words["Division"][3]) < 1    # in the cell, same line
    assert words["Submitted"][1] > words["Sign"][3] - 1 and words["Submitted"][0] == pytest.approx(72, abs=1)
    assert _read(dst) == ("Name John Smith Division D20C Sign Submitted on 10 Nov Remarks follow on the next page.")
    with pytest.raises(DocumentError, match="no blank line below"):                # a PDF cannot move content down
        replace_pdf(src, tmp_path / "x.pdf", pairs({"Name": "Name\nAsha"}))


def test_an_addition_is_never_placed_inside_a_longer_word() -> None:
    """"Sign" matched inside "assigned" on another page, where a line could not be added (2026-11-17)."""
    assert Finder(["The", "task", "was", "assigned", "today."]).hits(pair("Sign", "Sign\nSubmitted")) == []
    assert Finder(["assigned"]).hits(pair("sign", "seal"))                          # a plain replacement still may


def test_edits_sent_at_once_each_keep_their_version(env) -> None:
    """A model sent six edits at once; they ran in parallel and one failed on the versions' index (2026-12-17)."""
    from concurrent.futures import ThreadPoolExecutor

    from agent.tools.documents.versions import Versions
    names = [f"n{i}.md" for i in range(8)]
    for n in names:
        (env.ws / n).write_text("john smith")
    with ThreadPoolExecutor(8) as pool:
        outs = list(pool.map(lambda n: text_of(env.edit_file(path=n, old=["john smith"], new=["Asha Rao"])), names))
    assert all("Edited 1 of 1 file" in o for o in outs), outs
    assert all(len(Versions(env.ws).of(env.ws / n)) == 1 for n in names)
