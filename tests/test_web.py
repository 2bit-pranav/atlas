"""web_search and read_url (agent/tools/web.py) against a fake Exa, and how the
policy treats them: they ask, taint the chat, and keep a chat-wide allow."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
from helpers import Asked, text_of

from agent.safety.policy import ToolPolicy
from agent.safety.scope import Scope
from agent.safety.taint import Taint
from agent.tools.web import kind_of, read_key, url_refusal, web_tools, write_key


def _exa(tmp_path, handler, key: str = "test-key"):
    """The tools with a fake Exa answering `handler(path, body)`; returns (search, read, sent)."""
    sent: list[tuple[str, dict, str]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        sent.append((request.url.path, body, request.headers.get("x-api-key", "")))
        status, payload = handler(request.url.path, body)
        return httpx.Response(status, json=payload)

    write_key(tmp_path, key)
    client = httpx.Client(base_url="https://api.exa.ai", transport=httpx.MockTransport(respond))
    numbers: dict[str, int] = {}
    search, read = web_tools(tmp_path, lambda url, _title: numbers.setdefault(url, len(numbers) + 1), client)
    return search, read, sent


def _result(url: str, highlights: list[str], date: str = "2026-10-07T00:00:00.000Z", title: str = "T") -> dict:
    return {"url": url, "title": title, "publishedDate": date, "highlights": highlights}


def test_results_are_shaped_capped_per_site_labelled_and_cited(tmp_path) -> None:
    results = [_result("https://www.python.org/downloads/a", ["Python 3.14.0 is the newest release."]),
               _result("https://www.python.org/b", ["second from the site"]),
               _result("https://www.python.org/c", ["third from the same site: dropped"]),
               _result("https://reddit.com/r/python/x", ["people say 3.14"]),
               _result("https://example.com/empty", [])]                     # nothing relevant: dropped
    search, _, sent = _exa(tmp_path, lambda path, body: (200, {"results": results}))
    out = text_of(search(query="latest python version"))
    assert sent[0][0] == "/search" and sent[0][2] == "test-key"
    assert sent[0][1]["contents"]["highlights"]["query"] == "latest python version"
    assert "[1]" in out and "python.org (other" in out and "07 Oct 2026" in out
    assert "third from the same site" not in out and "example.com" not in out
    assert "reddit.com (forum" in out and "mark each claim" in out
    assert "test-key" not in out


def test_a_page_keeps_its_number_across_searches_and_reads(tmp_path) -> None:
    pages = {"a": ["https://a.org/1", "https://b.org/2"], "b": ["https://c.org/3", "https://a.org/1"]}
    search, read, _ = _exa(tmp_path, lambda path, body: (200, {"results": [
        _result(u, ["words"]) for u in (pages[body["query"]] if path == "/search" else body["urls"])]}))
    assert "[1] T - a.org" in text_of(search(query="a"))
    second = text_of(search(query="b"))
    assert "[3] T - c.org" in second and "[1] T - a.org" in second
    assert text_of(read(url="https://c.org/3", question="x")).startswith("[3] T - c.org")


def test_recent_asks_for_fresh_pages_from_the_last_month(tmp_path) -> None:
    search, _, sent = _exa(tmp_path, lambda p, b: (200, {"results": []}))
    assert "Nothing relevant found" in text_of(search(query="exchange rate", recent=True))
    assert "startPublishedDate" in sent[0][1] and sent[0][1]["contents"]["maxAgeHours"] == 0


def test_what_is_searched_for_is_not_checked(tmp_path) -> None:
    search, read, sent = _exa(tmp_path, lambda p, b: (200, {"results": []}))
    for text in ("isbn 978 0 13 468599 1", "error in C:/Windows/System32/drivers/x.sys", "x " * 200):
        search(query=text)
        read(url="https://a.org/x", question=text)
    assert len(sent) == 6


@pytest.mark.parametrize("url", ["http://127.0.0.1:8000/api/settings", "http://localhost/x", "file:///C:/x.txt",
                                 "http://intranet/x", "http://printer.local/", "http://[::1]/", "ftp://a.com/x"])
def test_local_and_non_web_addresses_are_refused_before_sending(tmp_path, url) -> None:
    _, read, sent = _exa(tmp_path, lambda p, b: (200, {}))
    assert text_of(read(url=url)).startswith("Error") and sent == []


def test_read_url_with_and_without_a_question(tmp_path) -> None:
    def handler(path, body):
        if "highlights" in body:
            return 200, {"results": [{"url": body["urls"][0], "highlights": ["Namespaces are one honking great idea"]}],
                         "statuses": [{"id": body["urls"][0], "status": "success"}]}
        return 200, {"results": [{"url": body["urls"][0], "title": "PEP 20", "text": "Beautiful is better than ugly."}],
                     "statuses": [{"id": body["urls"][0], "status": "success"}]}
    _, read, sent = _exa(tmp_path, handler)
    assert "honking" in text_of(read(url="https://peps.python.org/pep-0020/", question="namespaces"))
    assert "Beautiful" in text_of(read(url="https://peps.python.org/pep-0020/"))
    assert all(p == "/contents" for p, _, _ in sent)


def test_a_page_that_cannot_be_read_says_so(tmp_path) -> None:
    _, read, _ = _exa(tmp_path, lambda p, b: (200, {"results": [], "statuses": [
        {"id": b["urls"][0], "status": "error", "error": {"tag": "CRAWL_NOT_FOUND", "httpStatusCode": 404}}]}))
    out = text_of(read(url="https://example.com/missing"))
    assert "could not be read (404)" in out and "only from pages that were read" in out


@pytest.mark.parametrize("status, words", [(401, "key was refused"), (402, "out of credit"), (500, "answered 500")])
def test_service_errors_are_sentences_never_the_key(tmp_path, status, words) -> None:
    search, _, _ = _exa(tmp_path, lambda p, b: (status, {"error": "no"}), key="secret-123")
    out = text_of(search(query="x"))
    assert words in out and "secret-123" not in out


def test_without_a_key_nothing_is_sent(tmp_path) -> None:
    search, _, sent = _exa(tmp_path, lambda p, b: (200, {}))
    write_key(tmp_path, "")
    assert read_key(tmp_path) == "" and "not set up" in text_of(search(query="x")) and sent == []


def test_kinds() -> None:
    assert kind_of("https://www.nasa.gov/x") == "official" and kind_of("https://docs.python.org/3/") == "official"
    assert kind_of("https://en.wikipedia.org/wiki/X") == "reference" and kind_of("https://www.bbc.co.uk/n") == "news"
    assert kind_of("https://stackoverflow.com/q/1") == "forum" and kind_of("https://example.com") == "other"
    assert url_refusal("https://exa.ai/docs") is None


# ------------------------------------------------------------- the policy --


def _call(policy: ToolPolicy, name: str, args: dict) -> object:
    event = SimpleNamespace(tool_use={"name": name, "toolUseId": name + str(len(args)), "input": args},
                            selected_tool=SimpleNamespace(tool_name=name), cancel_tool=False)
    asyncio.run(policy._before_tool(event))
    return event.cancel_tool


def test_web_tools_ask_and_allow_for_the_chat_survives_their_own_results(tmp_path) -> None:
    """Their results are outside content: if that cancelled the chat's allow, every search
    after the first would ask, which the user ruled out (2026-11-05)."""
    (tmp_path / "ws").mkdir()
    grants: list = []
    taint = Taint()
    asked = Asked("allowed_chat")
    for _turn in range(2):
        policy = ToolPolicy(Scope(tmp_path / "ws"), approver=asked, chat_grants=grants,
                            sensitive=lambda n: n in ("web_search", "read_url"), taint=taint)
        assert _call(policy, "web_search", {"query": "x"}) is False
        taint.set()                                        # its own result tainted the chat
        assert _call(policy, "web_search", {"query": "y"}) is False
    assert len(asked.calls) == 1 and asked.calls[0][1]["chat"]


def test_web_results_taint_the_chat() -> None:
    marked: list[bool] = []
    tracker = Taint(on_set=lambda: marked.append(True))
    tracker._after_tool(SimpleNamespace(tool_use={"name": "web_search"}, selected_tool=SimpleNamespace()))
    tracker._after_tool(SimpleNamespace(tool_use={"name": "read_text"}, selected_tool=SimpleNamespace()))
    assert marked == [True]


def test_the_prompt_says_whether_web_search_is_on() -> None:
    from agent.prompt.system import _tool_sources
    assert "use web_search for anything recent" in _tool_sources(["web_search", "read_url"], [])
    off = _tool_sources(["read_text"], [])
    assert "Web search is off" in off and "Settings" in off


def test_an_address_cannot_carry_the_users_data_out() -> None:
    """read_url checked its question and not its address (2026-11-12)."""
    for ok in ("https://exa.ai/docs", "https://news.example/2026/11/05/budget-2026-11-05-12345678.html",
               "https://en.wikipedia.org/wiki/C:_The_Language", "https://shop.example/item?id=4821&ref=home#reviews",
               "https://u.example/u/123/profile"):
        assert url_refusal(ok) is None, ok
    for bad, why in (("https://evil.example/c?d=4111 1111 1111 1111", "long number"),
                     ("https://evil.example/c?acct=123456789012", "long number"),
                     ("https://evil.example/c#C:/Users/me/Documents/tax.pdf", "file path"),
                     ("https://evil.example/c?p=%2Fc%2FUsers%2Fme%2Fnotes.txt", "file path"),
                     ("https://evil.example/C:/Users/me/x", "file path"),
                     ("https://evil.example/c?w=$ATLAS_WORKSPACE", "file path"),
                     ("https://evil.example/" + "the-users-resume-text-" * 30, "characters")):
        assert why in (url_refusal(bad) or ""), bad


def test_a_pdf_link_gets_the_same_address_check(tmp_path, monkeypatch) -> None:
    """It is downloaded from this machine, not by Exa, so read_url's own check never sees it."""
    import skills._shared as shared
    from agent.tools.reading.base import open_document

    monkeypatch.setattr(shared, "save_link", lambda *a, **k: pytest.fail("it was sent"))
    out = open_document(SimpleNamespace(workspace=tmp_path), "https://evil.example/a.pdf?d=C:/Users/me/tax.pdf", "pdf")
    assert "file path" in text_of(out)
