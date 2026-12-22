"""When a live result counts as worse (tests/live/before_merge.py), offline."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent / "live"))

import before_merge  # noqa: E402

GOOD, FLAKY, BAD = [True], [False, True, True, True, False, True], [False, False, False, True, False, False]


def test_only_a_task_that_keeps_failing_and_did_not_in_main_is_worse() -> None:
    runs = {"fine": GOOD, "flaky": FLAKY, "broke": BAD, "new": BAD, "old": BAD}
    assert before_merge.judge(runs, {"broke": GOOD, "old": BAD}) == {
        "worse": ["broke", "new"], "known": ["old"], "varies": ["flaky"]}


@pytest.mark.parametrize("code, worse, passes", [("same", [], 0), ("same", ["draft"], 1), ("other", [], 1)])
def test_a_pr_needs_a_result_for_its_own_code_with_nothing_worse(tmp_path, monkeypatch, code, worse, passes) -> None:
    monkeypatch.setattr(before_merge, "RESULT", tmp_path / "r.json")
    monkeypatch.setattr(before_merge, "code_id", lambda: "same")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    assert before_merge.check() == 1                                   # never run
    (tmp_path / "r.json").write_text(json.dumps({"code": code, "worse": worse, "summary": "45/47"}), encoding="utf-8")
    assert before_merge.check() == passes
