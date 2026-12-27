"""The stored fold (server/run/transcript.py) against the shared cases the client fold also runs."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from server.run.transcript import Transcript

CASES = json.loads((Path(__file__).parent / "fixtures" / "transcript.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_events_fold_into_the_shared_parts(case) -> None:
    t = Transcript(0)
    for event in case["events"]:
        t.fold(event)
    assert t.parts == case["parts"]
