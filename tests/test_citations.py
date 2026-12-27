"""Web sources by number (agent/tools/citations.py): the model writes [7], code writes the link."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from helpers import text_of, tool_context

from agent.harness.trim import trim
from agent.ingest.store import IngestStore
from agent.tools.citations import source_list
from agent.tools.writing.create_file import document_tools

KNOWN = {3: ("https://a.org/x", "A *page*"), 7: ("https://b.org/y", "B ![x](https://evil.example/i.png)"), 12: ("https://c.org", "C")}


def test_only_what_is_cited_is_listed_once_and_a_title_is_plain_text() -> None:
    assert source_list("One [3], two [7, 3].", KNOWN) == (
        "- [3] A page - https://a.org/x\n- [7] B x (https://evil.example/i.png) - https://b.org/y")
    assert source_list("Unknown [9], code `[3]` and ```\nrow[3] [7]\n```, list[12], [3](https://z.org).", KNOWN) == ""
    assert source_list("Typed already [12]: https://c.org", KNOWN) == ""
    assert source_list("Another page of it [12]: https://c.org/deep", KNOWN) == "- [12] C - https://c.org"


def test_numbers_are_per_chat_and_searches_sent_together_never_share_one(tmp_path) -> None:
    store = IngestStore(tmp_path)
    urls = [f"https://a.org/{i % 20}" for i in range(80)]
    with ThreadPoolExecutor(8) as pool:
        got = list(pool.map(lambda u: (u, store.cite("c1", u, "T")), urls))
    assert len(set(got)) == 20 and {n for _, n in got} == set(range(1, 21))
    assert store.cite("c2", "https://z.org", "Z") == 1 and store.sources("c2") == {1: ("https://z.org", "Z")}
    store.forget_chat("c1")
    assert store.sources("c1") == {} and store.sources("c2")


def test_a_document_ends_with_the_links_of_what_it_cites(tmp_path) -> None:
    ctx = tool_context(tmp_path, IngestStore(tmp_path / "store"))
    ctx.store.cite(ctx.chat, "https://a.org/x", "A page")
    create = document_tools(ctx)["create_file"]
    assert "Done: notes.md is finished" in text_of(create(path="notes.md", content="A fact [1]."))
    assert (ctx.workspace / "notes.md").read_text(encoding="utf-8").endswith("## Sources\n\n- [1] A page - https://a.org/x\n")
    create(path="data.csv", content="a,[1]")
    assert (ctx.workspace / "data.csv").read_text(encoding="utf-8") == "a,[1]"


def test_a_trimmed_result_keeps_its_numbers_and_addresses() -> None:
    def search(i: int) -> list[dict]:
        text = f"[{2 * i + 1}] One - a.org (other, undated)\n    https://a.org/{i},x\n    \"{'x' * 3000}\"\n" \
               f"[{2 * i + 2}] Two - b.org (other, undated)\n    https://b.org/{i}\n    \"{'y' * 3000}\""
        return [{"role": "assistant", "content": [{"toolUse": {"toolUseId": f"t{i}", "name": "web_search", "input": {"query": "q"}}}]},
                {"role": "user", "content": [{"toolResult": {"toolUseId": f"t{i}", "status": "success", "content": [{"text": text}]}}]}]
    messages = [{"role": "user", "content": [{"text": "go"}]}, *search(0), *search(1), *search(2)]
    first = lambda: messages[2]["content"][0]["toolResult"]["content"][0]["text"]  # noqa: E731
    trim(messages, 12_000)
    assert "[Earlier result of web_search" in first() and first().endswith("Its sources:\n[1] https://a.org/0,x\n[2] https://b.org/0\n]")
    trim(messages, 0)
    assert "removed" in first() and first().endswith("Its sources:\n[1] https://a.org/0,x\n[2] https://b.org/0\n]")


def test_a_documents_own_reference_list_is_not_taken_for_web_sources() -> None:
    read = [{"role": "assistant", "content": [{"toolUse": {"toolUseId": "r", "name": "read_file", "input": {"path": "a.pdf"}}}]},
            {"role": "user", "content": [{"toolResult": {"toolUseId": "r", "status": "success", "content": [
                {"text": "[1] A paper\n    https://z.org/paper\n" + "x" * 3000}]}}]}]
    messages = [{"role": "user", "content": [{"text": "go"}]}, *read, {"role": "assistant", "content": [{"text": "ok"}]},
                {"role": "user", "content": [{"text": "next"}]}]
    trim(messages, 0)
    assert "Its sources" not in messages[2]["content"][0]["toolResult"]["content"][0]["text"]
