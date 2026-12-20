"""The pipelines (agent/tools/reading/fields.py): code loops and checks, the model answers one question at a time.

The model is a script here. What is tested is what code guarantees whatever the
model says: a value not in its file is never kept, every change is found.
"""

from __future__ import annotations

import re
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent / "live"))
import harder  # noqa: E402

from agent.ingest import parse  # noqa: E402
from agent.tools.reading.compare import changes  # noqa: E402
from agent.tools.reading.fields import extract, numbers_grounded  # noqa: E402


class Script:
    """A stand-in for ModelCall: `answer(prompt)` gives each reply."""

    def __init__(self, answer) -> None:
        self.answer, self.prompts = answer, []

    def ask(self, prompt, schema, **kw):
        self.prompts.append(prompt)
        return self.answer(prompt)


@pytest.fixture(scope="module")
def inputs(tmp_path_factory) -> Path:
    folder = tmp_path_factory.mktemp("inputs")
    harder.build(folder)
    return folder


def _pdf_blocks(path: Path) -> list[dict]:
    doc, out = parse.pdf_open(path), []
    for i in range(len(doc)):
        out += parse.pdf_page(doc, i, "x", Path(tempfile.mkdtemp()), [0])[1]
    return out


def test_a_table_from_twelve_invoices_keeps_only_values_in_each_file(inputs) -> None:
    files = [(f"{no.lower()}.pdf", _pdf_blocks(inputs / f"{no.lower()}.pdf")) for no, *_ in harder.DATA["invoices"]]

    def read(prompt):   # a good model, except that it invents the vendor of one invoice
        vendor = re.search(r"From: (.+)", prompt)[1].strip()
        return {"number": re.search(r"Invoice number: (\S+)", prompt)[1], "vendor": "Acme" if "INV-7305" in prompt else vendor,
                "amount due": re.search(r"Amount due: ([\d,.]+)", prompt)[1]}

    made = extract(Script(read), files, ["number", "vendor", "amount due"])
    assert len(made["rows"]) == 12 and made["rows"][0][1] == "INV-7301"
    assert made["rows"][4][2] == "" and any("Acme" in f for f in made["flagged"])          # invented: left empty


def test_every_change_is_found() -> None:
    old = [{"kind": "heading", "text": "Terms"}, {"kind": "para", "text": "Payment is due in 30 days."},
           {"kind": "table", "text": "r1: Item | Price\nr2: Bolt | 4.00\nr3: Gear | 9.00"},
           {"kind": "para", "text": "Disputes go to arbitration."}]
    new = [{"kind": "heading", "text": "Terms"}, {"kind": "para", "text": "Payment is due in 45 days."},
           {"kind": "table", "text": "r1: Item | Price\nr2: Bolt | 4.50\nr3: Gear | 9.00"},
           {"kind": "para", "text": "Disputes go to arbitration."}, {"kind": "para", "text": "Either side may end it."}]
    found = changes(old, new)
    assert [(c["before"], c["after"]) for c in found] == [
        ("Payment is due in 30 days.", "Payment is due in 45 days."), ("r2: Bolt | 4.00", "r2: Bolt | 4.50"),
        ("", "Either side may end it.")]
    assert found[0]["where"] == "Terms"


def test_numbers_are_checked_loosely_but_not_invented() -> None:
    assert numbers_grounded("trout rose to 1,340 in 2026", "counts rose to 1340 this year (2026)") == []
    assert numbers_grounded("about 1,400 trout", "1,340 trout") == ["1,400"]


def test_the_policy_reads_every_input_and_creates_the_table(tmp_path, monkeypatch) -> None:
    from agent.safety.effects import effects
    from agent.safety.scope import Scope

    ws = tmp_path / "ws"
    ws.mkdir()
    scope = Scope(ws, folders=[])
    elsewhere = tmp_path / "Elsewhere"
    got = effects("read_file", {"path": str(elsewhere), "fields": ["x"]}, None, scope)
    assert {(e.action, e.path) for e in got} == {("read", elsewhere), ("create", ws / "Elsewhere_fields.csv")}
    got = effects("read_file", {"path": "v2.docx", "against": "v1.docx"}, None, scope)
    assert {(e.action, e.path.name) for e in got} == {("read", "v1.docx"), ("read", "v2.docx")}


def test_a_removed_clause_next_to_an_edit_is_its_own_change() -> None:
    """Three paragraphs replaced by one were reported as one change; the removal went unseen (2026-11-15)."""
    old = [{"kind": "heading", "text": "Warranty"}, {"kind": "para", "text": "Each unit carries a 12-month warranty."},
           {"kind": "para", "text": "Neither party discloses the terms."}]
    new = [{"kind": "heading", "text": "Warranty"}, {"kind": "para", "text": "Each unit carries a 24-month warranty."}]
    assert [(c["before"], c["after"]) for c in changes(old, new)] == [
        ("Each unit carries a 12-month warranty.", "Each unit carries a 24-month warranty."),
        ("Neither party discloses the terms.", "")]
