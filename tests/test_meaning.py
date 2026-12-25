"""Search by meaning (agent/ingest/meaning.py, embed.py) with a stand-in model; the real one when it is installed."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from helpers import text_of, tool_context

from agent.config import dirs
from agent.ingest.embed import NAME, Embedder, installed
from agent.ingest.folders import OWNER, FolderIndex
from agent.ingest.meaning import MOST, fuse
from agent.ingest.store import IngestStore
from agent.tools.find import finding_tools
from agent.tools.reading import word

#: Words that mean the same to the stand-in, one direction each.
ALIKE = [{"refund", "deposit", "returned"}, {"dog", "corgi", "puppy"}, {"cancel", "notice", "terminate"},
         {"wages", "salary"}, {"garden", "lawn"}]


class StandIn:
    def __init__(self) -> None:
        self.tried: list[str] = []

    def _v(self, text: str, other: tuple[float, float] = (0.3, 0)) -> np.ndarray:
        words = set(text.lower().replace(".", "").split())
        v = np.array([*(float(bool(words & group)) for group in ALIKE), *other], np.float32)
        return v / np.linalg.norm(v)

    def question(self, text: str) -> np.ndarray:
        return self._v(text, (0, 0.3))   # like nothing, when it names nothing known

    def passage(self, text: str, title: str = "") -> np.ndarray:
        self.tried.append(text)
        return self._v(text)

    def picture(self, path: Path) -> np.ndarray:
        self.tried.append(path.name)
        return self._v(path.read_text(encoding="utf-8"))   # the test's "picture" says what it shows

    def rest(self) -> None: ...


@pytest.fixture
def home(tmp_path) -> Path:
    (tmp_path / "Docs").mkdir()
    return tmp_path / "Docs"


@pytest.fixture
def store(tmp_path) -> IngestStore:
    s = IngestStore(tmp_path / "parsed")
    s.meaning.embedder = StandIn()   # no thread: the tests make the vectors with `_all`
    return s


def _all(store: IngestStore) -> None:
    while store.meaning.step():
        pass


def _docx(store: IngestStore, path: Path, paragraphs: list[str], chat: str = "c1") -> str:
    from docx import Document

    d = Document()
    for p in paragraphs:
        d.add_paragraph(p)
    d.save(str(path))
    sha = store.submit(path, chat)
    assert sha and store.wait(sha, lambda e: e["status"] == "ready", 30)
    return sha


LEASE = ["Rent is due on the first.", "The deposit is returned within 14 days.", "Pets need written permission.",
         "The tenant pays for water.", "Either side gives notice of 60 days."]


def test_a_reworded_question_finds_the_passage_and_says_how(store, home) -> None:
    sha = _docx(store, home / "lease.docx", LEASE)
    assert store.search(sha, "how do I get my refund") == []          # no vectors yet: words only
    _all(store)
    hits = store.search(sha, "how do I get my refund")
    assert hits[0]["text"] == LEASE[1] and hits[0]["near"]
    out = text_of(word.read(tool_context(home, store=store), "lease.docx", search="refund"))
    assert 'the words "refund" are not in it' in out and "may not answer it" in out and LEASE[1] in out
    assert store.search(sha, "swimming pool") == []                   # nothing close: nothing made up


def test_exact_words_still_come_first_and_filler_words_do_not_match(store, home) -> None:
    sha = _docx(store, home / "n.docx", [f"Order PX-{i} is for the garden." for i in range(30)])
    _all(store)
    hits = store.search(sha, "the lawn order PX-17")
    assert "PX-17" in hits[0]["text"]
    assert store.search(sha, "is the") != []                          # only filler: all of it counts


def test_vectors_go_with_their_blocks(store, home) -> None:
    sha = _docx(store, home / "lease.docx", LEASE)
    _all(store)
    count = "SELECT COUNT(*) FROM vectors"
    assert store.db.execute(count).fetchone()[0] == len(LEASE)
    store.forget_chat("c1")
    assert store.entry(sha) is None and store.db.execute(count).fetchone()[0] == 0


def test_a_chats_own_file_goes_before_the_folders(store, home) -> None:
    _docx(store, home / "a.docx", ["From the folder."], OWNER)
    _docx(store, home / "z.docx", ["From the chat."])
    assert store.meaning.step() == "chat" and store.meaning.embedder.tried == ["From the chat.", "From the folder."]
    assert store.meaning.step() == ""


def test_find_files_finds_pictures_and_notes_by_what_they_hold(store, home, tmp_path) -> None:
    (home / "IMG_2034.jpg").write_text("a corgi on the grass", encoding="utf-8")
    (home / "IMG_2035.jpg").write_bytes(b"\xff\xfe not a picture")
    (home / "work.md").write_text("Salary goes up in May.", encoding="utf-8")
    (tmp_path / "private.jpg").write_text("a corgi", encoding="utf-8")
    index = FolderIndex(store, folders=lambda: [home], enabled=lambda: True)
    index.scan()
    store.meaning.loose.append(tmp_path / "private.jpg")              # e.g. a folder since taken out
    _all(store)
    find = finding_tools(tool_context(home, store=store))[0]
    out = text_of(find(query="photo of my dog"))
    assert "IMG_2034.jpg" in out and "close in meaning" in out and "private.jpg" not in out
    assert "work.md" in text_of(find(query="my wages"))
    assert "work.md" not in text_of(find(query="my wages", kind="image"))
    tried = len(store.meaning.embedder.tried)
    index.scan()
    _all(store)
    assert len(store.meaning.embedder.tried) == tried                 # unchanged files, the broken one too


def test_a_file_named_as_asked_stays_first(store, home) -> None:
    (home / "dog.txt").write_text("vaccination dates", encoding="utf-8")
    (home / "IMG_1.jpg").write_text("a puppy", encoding="utf-8")
    FolderIndex(store, folders=lambda: [home], enabled=lambda: True).scan()
    _all(store)
    lines = text_of(finding_tools(tool_context(home, store=store))[0](query="dog")).splitlines()
    assert "dog.txt" in lines[1] and "IMG_1.jpg" in lines[2]


def test_a_failing_model_leaves_search_by_words(store, home, monkeypatch) -> None:
    sha = _docx(store, home / "lease.docx", LEASE)
    _all(store)

    def broken(text: str) -> None:
        raise RuntimeError("no memory")

    monkeypatch.setattr(store.meaning.embedder, "question", broken)
    assert [b["text"] for b in store.search(sha, "deposit")] == [LEASE[1]]


def test_fuse_adds_only_a_few_close_ones() -> None:
    near = {i: 0.9 - i / 100 for i in range(20)} | {"far": 0.3}
    both = fuse(near, {"word": 2.0, "far": 0.1})
    assert set(both) == {*range(MOST), "word", "far"} and both[-1] == "far"
    assert fuse({}, {"b": 1.0, "a": 2.0}) == ["a", "b"] and fuse({"x": 0.5}, {}) == []


def test_no_model_no_search_by_meaning(tmp_path) -> None:
    (tmp_path / NAME).mkdir()                                          # a download that did not finish
    assert installed(tmp_path) is None


@pytest.mark.skipif(installed(dirs.ROOT / "llm") is None, reason="the model is not downloaded")
def test_the_real_model(tmp_path) -> None:
    from PIL import Image, ImageDraw

    e = Embedder(dirs.ROOT / "llm" / NAME)
    q = e.question("when do I get my money back after moving out")
    scores = [float(q @ e.passage(t)) for t in LEASE]
    assert scores.index(max(scores)) == 1
    pictures = []
    for name, colour, size in (("red", "red", (640, 480)), ("blue", "blue", (3000, 20))):
        im = Image.new("RGB", size, "white")
        ImageDraw.Draw(im).ellipse((size[0] // 4, 0, size[0] // 2, size[1]), fill=colour)
        im.save(tmp_path / f"{name}.png")
        pictures.append(e.picture(tmp_path / f"{name}.png"))
    q = e.question("a red circle")
    assert q @ pictures[0] > q @ pictures[1]
