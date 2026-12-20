"""Runs (server/run/run.py): one active run, approvals, client
calls, cancel, and replaying the event stream from a sequence number.

The backend's run lifecycle (server/app.py `Atlas`):
however a run ends, its slot is freed and its turn is recorded.
"""

from __future__ import annotations

import asyncio

import pytest
from helpers import settings_file

from server.backend import Backend
from server.run.run import RunConflict, RunManager


def test_only_one_run_at_a_time() -> None:
    runs = RunManager()
    first = runs.start("chat", "t1")
    with pytest.raises(RunConflict):
        runs.start("chat", "t2")
    with pytest.raises(RunConflict):
        runs.ensure_available()
    first.finish("completed")
    runs.release(first)
    runs.start("chat", "t3")                            # the slot is free again


def test_approval_is_answered() -> None:
    async def scenario() -> tuple[str, str]:
        run = RunManager().start("chat", "t")
        allowed = asyncio.create_task(run.request_approval("access", {"command": "read x"}, timeout=5))
        await asyncio.sleep(0)
        request = next(e for e in run.events if e["type"] == "approval_request")
        assert run.answer_approval(request["id"], True)
        assert not run.answer_approval(request["id"], False)     # answered once only
        denied = asyncio.create_task(run.request_approval("install", {"command": "pip x"}, timeout=5))
        await asyncio.sleep(0)
        second = [e for e in run.events if e["type"] == "approval_request"][-1]
        run.answer_approval(second["id"], False)
        return await allowed, await denied

    assert asyncio.run(scenario()) == ("allowed", "denied")


def test_allow_for_this_chat_only_where_the_card_offered_it() -> None:
    async def scenario() -> list[str]:
        run = RunManager().start("chat", "t")
        out = []
        for offered in (True, False):
            task = asyncio.create_task(run.request_approval("tool", {"command": "x", "chat": offered}, timeout=5))
            await asyncio.sleep(0)
            request = [e for e in run.events if e["type"] == "approval_request"][-1]
            run.answer_approval(request["id"], True, "chat")
            out.append(await task)
        return out

    assert asyncio.run(scenario()) == ["allowed_chat", "allowed"]


def test_unanswered_approval_expires_as_no() -> None:
    async def scenario() -> tuple[str, list[str]]:
        run = RunManager().start("chat", "t")
        decision = await run.request_approval("access", {"command": "read x"}, timeout=0.05)
        return decision, [e["type"] for e in run.events]

    decision, events = asyncio.run(scenario())
    assert decision == "expired"
    assert events == ["approval_request", "approval_result"]


def test_cancel_denies_what_is_pending() -> None:
    async def scenario() -> tuple[str, dict]:
        runs = RunManager()
        run = runs.start("chat", "t")
        approval = asyncio.create_task(run.request_approval("access", {}, timeout=30))
        call = asyncio.create_task(run.page_call("read", {}, timeout=30))
        await asyncio.sleep(0)
        runs.cancel(run.id)
        assert run.cancel.is_set()
        return await approval, await call

    decision, result = asyncio.run(scenario())
    assert decision == "denied"
    assert "cancelled" in result["error"]


def test_client_call_round_trip_and_timeout() -> None:
    async def scenario() -> tuple[dict, dict]:
        run = RunManager().start("chat", "t")
        task = asyncio.create_task(run.page_call("read", {"view": "text"}, timeout=5))
        await asyncio.sleep(0)
        call = next(e for e in run.events if e["type"] == "client_call")
        assert call["op"] == "read" and call["args"] == {"view": "text"}
        assert run.resolve_call(call["id"], {"content": "page text"})
        late = await run.page_call("read", {}, timeout=0.05)
        return await task, late

    answered, late = asyncio.run(scenario())
    assert answered == {"content": "page text"}
    assert "did not answer" in late["error"]


def test_stream_replays_from_a_sequence_number() -> None:
    async def scenario() -> list[int]:
        runs = RunManager()
        run = runs.start("chat", "t")
        for i in range(3):
            run.emit({"type": "text_delta", "text": str(i)})
        run.finish("completed")
        return [e["seq"] async for e in runs.stream(run, after=2)]

    seqs = asyncio.run(scenario())
    assert seqs[0] == 2 and seqs == list(range(2, 2 + len(seqs)))


def test_finish_is_final() -> None:
    run = RunManager().start("chat", "t")
    run.finish("cancelled")
    run.finish("completed")
    assert run.status == "cancelled" and run.events[-1]["type"] == "done"


def test_a_tool_call_records_how_long_it_took() -> None:
    run = RunManager().start("chat", "t1")
    run.emit({"type": "tool_start", "id": "a", "name": "read_text", "args": {}})
    run.emit({"type": "tool_end", "id": "a", "name": "read_text", "status": "success", "text": "x"})
    part = run.transcript.parts[0]
    assert run.events[0]["at"] == part["started"] and part["ms"] >= 0


@pytest.fixture
def atlas(tmp_path):
    path = settings_file(tmp_path)
    state = Backend(path)
    yield state
    state.close()


def test_a_run_that_fails_before_the_model_frees_its_slot(atlas) -> None:
    """Preparing the prompt ran before the `try`, so an exception there left
    the run active forever: every later message got 409 until a restart."""
    chat = atlas.store.create_chat()["id"]
    turn = atlas.store.insert_turn(chat, "hello", parent_turn_id=None, before_snap=None)
    turn = {**turn, "files_json": "{not json"}            # anything that throws while preparing

    async def scenario() -> None:
        run = atlas.runs.start(chat, turn["id"])
        await atlas.execute(run, turn, thinking=False, retry=None)

    asyncio.run(scenario())
    assert atlas.runs.active() is None                    # the next message can start
    assert atlas.store.get_turn(turn["id"])["status"] == "failed"
