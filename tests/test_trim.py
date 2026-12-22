"""Earlier tool results shortened near the window (agent/harness/trim.py)."""

from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest

from agent.harness.trim import ContextTrimmer, trim


def _turn(n: int, size: int) -> list[dict]:
    """One earlier turn: the question, a tool call, its result, the answer."""
    return [{"role": "user", "content": [{"text": f"question {n}"}]},
            {"role": "assistant", "content": [{"toolUse": {"toolUseId": f"t{n}", "name": "read_pdf", "input": {}}}]},
            {"role": "user", "content": [{"toolResult": {"toolUseId": f"t{n}", "status": "success",
                                                         "content": [{"text": "x" * size}]}}]},
            {"role": "assistant", "content": [{"text": f"answer {n}: the figure is {n}00"}]}]


def _result(messages: list[dict], n: int) -> str:
    return messages[4 * n + 2]["content"][0]["toolResult"]["content"][0]["text"]


def _agent(messages: list[dict], prompt: str = "") -> SimpleNamespace:
    return SimpleNamespace(messages=messages, system_prompt=prompt, model=SimpleNamespace(prompt_tokens=0),
                           tool_registry=SimpleNamespace(get_all_tool_specs=lambda: []))


def test_old_results_go_oldest_first_and_the_answers_and_the_current_turn_stay() -> None:
    messages = _turn(0, 30_000) + _turn(1, 30_000) + _turn(2, 30_000)
    assert trim(messages, 70_000) == 1
    assert _result(messages, 0).startswith("[Earlier result of read_pdf(), 30,000 characters")
    assert _result(messages, 1) == "x" * 30_000
    assert [m["content"][0]["text"] for m in messages[3::4]] == ["answer 0: the figure is 000",
                                                                 "answer 1: the figure is 100", "answer 2: the figure is 200"]
    assert trim(messages, 0) == 1 and _result(messages, 2) == "x" * 30_000      # turn 2 is the current turn


def test_nothing_changes_under_the_trigger() -> None:
    manager = ContextTrimmer(32768, 0.75, 0.5)
    agent = _agent(_turn(0, 30_000) + _turn(1, 30_000))
    before = repr(agent.messages)
    manager.apply_management(agent)
    assert repr(agent.messages) == before            # llama.cpp's cached prefix survives
    agent.messages += _turn(2, 40_000)
    manager.apply_management(agent)
    assert _result(agent.messages, 0).startswith("[Earlier result")


def test_an_overflow_with_nothing_left_to_trim_is_raised() -> None:
    agent = _agent(_turn(0, 100))
    with pytest.raises(ValueError):
        ContextTrimmer(32768, 0.75, 0.5).reduce_context(agent, ValueError("too long"))


def test_one_long_turn_keeps_the_opening_of_its_older_results_and_the_newest_whole() -> None:
    """A research turn filled a 16k window with its own results: nothing could be trimmed, the
    model's document was cut off at the window five times (2026-12-20)."""
    messages = _turn(0, 20_000)[:3] + _turn(1, 20_000)[1:3] + _turn(2, 20_000)[1:3]   # one turn, three reads
    agent = _agent(messages)
    ContextTrimmer(16_000, 0.75, 0.5).apply_management(agent)
    reads = [b["toolResult"]["content"][0]["text"] for m in messages for b in m["content"] if "toolResult" in b]
    assert reads[0].startswith("x" * 600 + "\n[Earlier result of read_pdf() cut to its first 600")
    assert reads[2] == "x" * 20_000
    assert reads[1].startswith("x" * 600 + "\n[Earlier result")
    ContextTrimmer(16_000, 0.75, 0.5).reduce_context(agent, ValueError("too long"))   # the openings go
    with pytest.raises(ValueError):                                   # nothing left: the overflow stands
        ContextTrimmer(16_000, 0.75, 0.5).reduce_context(agent, ValueError("too long"))



def _writing_turn(n: int) -> list[dict]:
    """This turn so far: documents written with their whole text as an argument."""
    out = [{"role": "user", "content": [{"text": "make them again"}]}]
    for i in range(n):
        out += [{"role": "assistant", "content": [{"toolUse": {"toolUseId": f"w{i}", "name": "create_file",
                                                                "input": {"path": f"r{i}.pdf", "content": "y" * 5000}}}]},
                {"role": "user", "content": [{"toolResult": {"toolUseId": f"w{i}", "status": "success",
                                                             "content": [{"text": f"Created r{i}.pdf"}]}}]}]
    return out


def test_what_a_finished_call_was_given_goes_when_results_are_not_enough() -> None:
    """Six documents re-made in one turn filled the window with their own text (2026-11-15)."""
    messages = _turn(0, 2000) + _writing_turn(6)
    messages.append({"role": "assistant", "content": [{"toolUse": {"toolUseId": "w9", "name": "create_file",
                                                                    "input": {"path": "r9.pdf", "content": "z" * 5000}}}]})
    assert trim(messages, 12_000) >= 4
    given = [b["toolUse"]["input"] for m in messages for b in m["content"]
             if "toolUse" in b and b["toolUse"]["name"] == "create_file"]
    assert given[0]["content"].startswith("[Earlier text given to create_file, 5,000 characters")
    assert given[0]["path"] == "r0.pdf"                              # what it made is still said
    assert given[-1]["content"] == "z" * 5000                        # a call without its result yet is left


def test_atlas_sending_the_turn_back_does_not_start_a_new_turn() -> None:
    messages = (_turn(0, 30_000)
                + [{"role": "user", "content": [{"text": "read it and make the report"}]},
                   {"role": "assistant", "content": [{"toolUse": {"toolUseId": "r", "name": "read_pdf", "input": {}}}]},
                   {"role": "user", "content": [{"toolResult": {"toolUseId": "r", "status": "success",
                                                                "content": [{"text": "p" * 30_000}]}}]},
                   {"role": "assistant", "content": [{"text": "Done."}]},
                   {"role": "user", "content": [{"text": "[Atlas] Not done yet: report.docx does not exist."}]}])
    assert trim(messages, 0) == 1
    assert messages[6]["content"][0]["toolResult"]["content"][0]["text"] == "p" * 30_000      # this turn's read stays


def test_the_history_is_checked_before_every_model_call() -> None:
    """Strands asks once, after the run: a long turn reached the window with nothing trimmed."""
    from strands.hooks import BeforeModelCallEvent

    manager, seen = ContextTrimmer(32768, 0.75, 0.5), []
    manager.register_hooks(SimpleNamespace(add_callback=lambda event, callback: seen.append((event, callback))))
    agent = _agent(_turn(0, 60_000) + _turn(1, 60_000) + _turn(2, 100))
    for event, callback in seen:
        if event is BeforeModelCallEvent and callback.__name__ == "<lambda>":
            callback(SimpleNamespace(agent=agent))
    assert _result(agent.messages, 0).startswith("[Earlier result")


def test_the_prompt_and_the_tools_count_towards_the_window() -> None:
    """The history was "under" its limit while the request overflowed (2026-12-22)."""
    history = _turn(0, 30_000) + _turn(1, 30_000)
    without, with_prompt = _agent(history), _agent(copy.deepcopy(history), prompt="p" * 45_000)
    for agent in (without, with_prompt):
        ContextTrimmer(32768, 0.75, 0.5).apply_management(agent)
    assert _result(without.messages, 0) == "x" * 30_000
    assert _result(with_prompt.messages, 0).startswith("[Earlier result")


def test_openings_already_cut_go_when_one_turn_is_still_over() -> None:
    messages = _turn(0, 5_000)[:3]
    for i in range(1, 30):
        messages += _turn(i, 5_000)[1:3]
    assert trim(messages, 60_000) > 0
    trim(messages, 15_000)
    reads = [b["toolResult"]["content"][0]["text"] for m in messages for b in m["content"] if "toolResult" in b]
    assert reads[0].startswith("[Earlier result of read_pdf(") and reads[-1] == "x" * 5_000
    assert trim(messages, 0) <= 30 and trim(messages, 0) == 0        # and it ends: nothing is stubbed twice


def test_the_size_the_server_counted_is_used_after_the_first_call() -> None:
    """Estimated at 3 characters a token, a 32k window was trimmed at 17k (2026-12-22)."""
    manager, agent = ContextTrimmer(32768, 0.75, 0.5), _agent(_turn(0, 40_000) + _turn(1, 40_000))
    manager.apply_management(agent)
    agent.model.prompt_tokens = 16_000
    agent.messages += _turn(2, 20_000)                       # 16,000 + 20,000 / 3: still under 24,576
    manager.apply_management(agent)
    assert _result(agent.messages, 0) == "x" * 40_000
    agent.model.prompt_tokens = 24_000
    agent.messages += _turn(3, 6_000)
    manager.apply_management(agent)
    assert _result(agent.messages, 0).startswith("[Earlier result")


def test_a_picture_does_not_count_as_its_bytes() -> None:
    picture = {"role": "user", "content": [{"image": {"format": "png", "source": {"bytes": b"\x89" * 500_000}}}]}
    agent = _agent([*_turn(0, 30_000), picture])
    ContextTrimmer(32768, 0.75, 0.5).apply_management(agent)
    assert _result(agent.messages, 0) == "x" * 30_000
