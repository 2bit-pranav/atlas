"""Writing files: `create_file` makes a new one, `edit_file` changes one that exists.

Both are always offered, for every format, the way production editors expose one
create and one edit operation (decisions.md, 2026-12-17). Four edit tools, each
unlocked by a document type, and guards that refused text the model wrote,
were tuned on one 2B model's mistakes; a stronger model spent most of its failed
calls on those guards.

The model writes **Markdown** for a new document, which a small model writes
reliably, and the converters turn it into docx, pdf or xlsx. An edit names the
exact text to change (or a block or cell the reader printed) and what it becomes.

Guarantees:

1. **Never a corrupt file.** Each document is written to a temporary file,
   reopened with its own library to prove it parses, and only then moved into
   place. A failure leaves the file as it was.
2. **Every edit can be undone.** `edit_file` changes the file itself and keeps
   the version before (`versions.py`); the user's Undo puts it back. Not the
   model's: an `undo` flag on the edit tool was set beside 6 of Gemma's 13 edits,
   which then did nothing (2026-12-17).
3. **`create_file` never replaces a file**: a taken name gets a new one. After
   failed edits the model once regenerated a whole workbook over the original
   (decisions.md, 2026-11-03). Its own drafts of the turn it may make again.
4. **One precise error,** in words the model can act on, not a traceback.
5. **Binary files are only written through these tools.** The tool policy
   (`policy.py`) refuses shell text writes on .docx/.xlsx/.pdf/.pptx.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from strands import tool

from agent.ingest.store import Store
from agent.tools.documents.base import GUARDED, DocumentError, _atomic
from agent.tools.documents.blocks import DOCX_ADDRESS, XLSX_CELL, edit_docx_blocks, set_xlsx_cells
from agent.tools.documents.create import create
from agent.tools.documents.docx import _check_docx
from agent.tools.documents.references import expand
from agent.tools.documents.replace import SUPPORTED, Outcome, page_set, pairs, replace_in
from agent.tools.documents.versions import Versions
from agent.tools.documents.xlsx import _check_xlsx

#: Files one edit_file call may change.
MAX_EDIT_FILES = 60
#: A text file larger than this is not edited by the tool (a log, a dump).
MAX_TEXT_BYTES = 4_000_000
#: An old text this short found more than once: which one is meant?
SHORT = 4
#: Gemma's tool-call format marks a string with these; llama.cpp left them in an argument
#: (every key of a dictionary argument, 2026-11-16), and the text was then never found.
_MARKS = re.compile(r'<\|"\|>')
#: What the readers print around a document's text, copied into an edit with it: "[b7] ",
#: "# Expenses [b6, section 3]", a table row's "r3: ". Never the document's own words.
_READER_MARK = re.compile(r"\s*\[(?:b\d+(?:\.img\d+)?|t\d+)(?:, section [\d.]+)?\]")
_LINE_MARK = re.compile(r"^(?:#{1,6}\s+|r\d+:\s+)", re.M)
_WORD = {".docx", ".docm"}
_EXCEL = {".xlsx", ".xlsm"}


def _plain(text: Any) -> str:
    return _MARKS.sub("", str(text))


def _unmarked(text: str) -> str:
    """A document's text without the reader's marks, as it is in the document."""
    return _LINE_MARK.sub("", _READER_MARK.sub("", text)).strip()


def skill_of_suffix(path: Path) -> str:
    """The skill whose requirements a file of this kind needs."""
    return {".pdf": "pdf", ".xlsx": "xlsx", ".xlsm": "xlsx"}.get(path.suffix.lower(), "docx")


def _failed(message: str) -> dict[str, Any]:
    """An error result, so the failure counts as one (agent/recovery/ nudges on it)."""
    return {"status": "error", "content": [{"text": f"Error: {message}"}]}


class Drafts(set[Path]):
    """The files the writing tools made this turn, and the name each was asked for."""

    def __init__(self) -> None:
        super().__init__()
        #: The name asked for -> the free name it was saved under.
        self.asked: dict[Path, Path] = {}


def _free(target: Path, drafts: set[Path] | None = None) -> Path:
    """`target`, or the first `name-2.ext`, `name-3.ext` ... that does not exist.

    A file this same turn created (`drafts`) is the turn's own draft and may be
    made again: sent back by the done check, the model wrote its full summary as
    `summary-2.docx` beside its one-bullet `summary.docx` (2026-11-14). So is the
    draft saved under another name because the name asked for was taken: told to
    make six documents again "under the same name", the model gave the names of
    the six originals and got six more files (2026-11-15)."""
    if drafts is not None and target in drafts:
        return target
    asked = drafts.asked if isinstance(drafts, Drafts) else {}
    if asked.get(target) in (drafts or ()):
        return asked[target]
    n, out = 2, target
    while out.exists():
        out, n = target.with_name(f"{target.stem}-{n}{target.suffix}"), n + 1
    if out != target:
        asked[target] = out
    return out


def _is_address(suffix: str, old: str) -> bool:
    if suffix in _WORD:
        return bool(DOCX_ADDRESS.fullmatch(old.strip()))
    return suffix in _EXCEL and bool(XLSX_CELL.fullmatch(old.strip()))


def _edit_text_file(path: Path, edits: list[tuple[str, str]]) -> tuple[str, list[str], list[str]]:
    """A text or code file with each exact `old` replaced (every place it is). Returns
    (new text, what changed, what was left out and why)."""
    raw = path.read_bytes()
    if len(raw) > MAX_TEXT_BYTES:
        raise DocumentError(f"{path.name} is {len(raw):,} bytes; at most {MAX_TEXT_BYTES:,} can be edited")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise DocumentError(f"{path.name} is not UTF-8 text, so it cannot be edited as text") from None
    crlf = "\r\n" in text
    done, left = [], []
    for old, new in edits:
        if not old:
            left.append("an empty old text: give the exact text to change")
            continue
        o, n = (old.replace("\r\n", "\n").replace("\n", "\r\n"), new.replace("\r\n", "\n").replace("\n", "\r\n")) \
            if crlf else (old, new)
        count = text.count(o)
        if count == 0:
            near = next((ln.strip() for ln in text.splitlines() if old.strip().split()[0:1]
                         and old.strip().split()[0] in ln), "")
            left.append(f'"{old[:80]}" was not found' + (f'; a line that has its first word: "{near[:100]}"' if near else
                                                         "; copy it exactly from read_file"))
        elif count > 1 and len(old.strip()) < SHORT:
            left.append(f'"{old}" is at {count} places; include the words around the one you mean')
        else:
            text = text.replace(o, n)
            done.append(f'"{old[:80]}" -> "{new[:80]}"' + (f" x{count}" if count > 1 else ""))
    bom = "﻿" if raw.startswith(b"\xef\xbb\xbf") else ""
    return bom + text, done, left


def document_tools(workspace: Path, shown: Callable[[Path], str], resolve: Callable[[str], Path],
                   store: Store, chat: str, drafts: set[Path] | None = None,
                   place_new: Callable[[str], Path] | None = None,
                   versions: Versions | None = None) -> dict[str, Any]:
    """The writing tools for one chat, by name. `resolve` places a path as every
    file tool does (`placement.locate`); `versions` keeps what each edit replaced."""
    kept = versions or Versions(workspace)

    def _current(target: Path) -> str | None:
        """Why the file cannot be edited by block or cell id, or None. The ids belong to the
        version this chat read."""
        sha = store.identify(target)
        if store.owner_of(chat, sha[:12]) != sha:
            return f"{target.name} has not been read in this chat, or it changed since. Read it first: its ids are new."
        return None

    def _workspace_names() -> str:
        names = sorted(p.name for p in workspace.glob("*") if p.is_file() and not p.name.startswith("."))
        return ", ".join(names) or "none"

    @tool(name="create_file")
    def create_file(path: str, content: str, title: str = "") -> Any:
        """Create a new file: Word (.docx), PDF (.pdf) or Excel (.xlsx) from Markdown, or a text file
        (.md, .txt, .csv, .json, .html) saved exactly as written.

        Write the whole document as Markdown in `content`: # headings, paragraphs,
        **bold**, *italic*, - bullets, 1. numbered lists, tables
        (| Name | Total |, then |---|---|, then one row per line), and images
        as ![caption](path) on their own line -- to keep a source document's
        images, copy the ![...](asset:...) lines its reader printed, exactly. For .xlsx,
        every Markdown table becomes a sheet named after the heading above it.
        To copy a table or numbers from another file exactly, put a reference on its own
        line: {{report.docx#t1}} (a Word table), {{sales.xlsx!North!A1:C41}} (cells),
        {{sales.xlsx sql: SELECT ...}} or
        {{orders.csv sql: SELECT region, SUM(total) FROM orders GROUP BY region}}.
        An existing file is never replaced: the new one gets a new name. To change a file
        that exists, use edit_file; for a changed version under a new name, copy_file it,
        then edit the copy.

        Args:
            path: File name (saved in your workspace) or a full path, ending in .docx, .pdf, .xlsx,
                .md, .txt, .csv, .json or .html.
            content: The document, as Markdown (a text file: its exact text).
            title: Optional document title.
        """
        asked = (place_new or resolve)(path)   # a new file: a bare name is the workspace's
        target = _free(asked, drafts)
        try:
            content = expand(content, resolve)
            info = create(target, content, title or None, base=workspace,
                          asset=lambda ref: store.asset(chat, ref))
        except DocumentError as exc:
            return _failed(str(exc))
        except Exception as exc:  # noqa: BLE001 - the model needs words, not a traceback
            return _failed(f"could not create {target.name}: {type(exc).__name__}: {exc}")
        if drafts is not None:
            drafts.add(target)
        missing = info.pop("missing_images", [])
        detail = ", ".join(f"{v} {k.replace('_', ' ')}" for k, v in info.items() if v)
        size = target.stat().st_size
        renamed = (f" {asked.name} already exists and was left unchanged, so this is saved as "
                   f"{target.name}." if target != asked else "")
        note = (f" These images were not found and were left out: {', '.join(missing)}. "
                "Use the exact image lines the reader printed." if missing else "")
        return (f"Created {shown(target)} ({size:,} bytes{'; ' + detail if detail else ''}).{renamed}{note} "
                "The user sees it as a download in the chat; tell them it is ready.")

    def _edit_one(src: Path, edits: list[tuple[str, str]], only: set[int] | None, move: str, before: str) -> str:
        """One file edited in place; raises DocumentError (or another error) when nothing changed."""
        suffix = src.suffix.lower()
        if suffix not in SUPPORTED:
            if suffix in GUARDED:
                old = {".doc": ".docx", ".xls": ".xlsx", ".ppt": ".pptx"}.get(suffix, "")
                raise DocumentError(f"{suffix} is the old Office format; save it as {old} first")
            if move:
                raise DocumentError("move is for Word documents")
            text, done, left = _edit_text_file(src, edits)
            if not done:
                raise DocumentError("; ".join(left))
            kept.save(src)
            _atomic(src, lambda tmp: {"n": tmp.write_bytes(text.encode("utf-8"))}, lambda _p: None)
            return "; ".join(done) + "".join(f"\n- NOT changed: {why}" for why in left)
        edits = [(_unmarked(o), _unmarked(n)) for o, n in edits]
        at = [(o, n) for o, n in edits if _is_address(suffix, o)]
        words = [(o, n) for o, n in edits if not _is_address(suffix, o)]
        if move and suffix not in _WORD:
            raise DocumentError("move is for Word documents; in other files give the text to change")
        if (at or move) and (why := _current(src)) is not None:
            raise DocumentError(why)
        wanted = pairs(dict(words)) if words else []
        check = _check_docx if suffix in _WORD else _check_xlsx if suffix in _EXCEL else (lambda _p: None)

        def build(tmp: Path) -> dict[str, Any]:
            stage, lines, made = src, [], None
            step = tmp.with_name(f"{tmp.stem}-step{suffix}")
            try:
                if at or move:
                    lines = (edit_docx_blocks(stage, step, at, move, before) if suffix in _WORD
                             else set_xlsx_cells(stage, step, at))
                    stage = step
                if wanted:
                    made = replace_in(stage, tmp, wanted, only)
                    if not made.done and not lines:   # nothing written to tmp: it must never replace the file
                        raise DocumentError("; ".join(f"{o}: {e}" for o, e in made.skipped) or "nothing was found to change")
                else:
                    os.replace(stage, tmp)
            finally:
                step.unlink(missing_ok=True)
            kept.save(src)                      # only once the change is made: a failure keeps no version
            return {"lines": lines, "made": made}

        result = _atomic(src, build, check)
        made: Outcome | None = result["made"]
        out = "; ".join([*(made.line().split("; ") if made and made.done else []), *result["lines"]])
        if made is not None and made.done:
            out += ". Checked by code: it opens, and nothing but these words changed"
        if result["lines"]:
            out += ". Its block ids may have changed: read it again before editing by id"
        for note in (made.notes if made else []):
            out += f"\n- Tell the user: {note}"
        for old, exc in (made.skipped if made else []):
            out += f"\n- NOT changed: {old}: {exc}"
        return out

    @tool(name="edit_file")
    def edit_file(path: str | list[str], old: list[str], new: list[str],
                  pages: str | list[str] = "", move: str = "", before: str = "") -> Any:
        """Change a file that exists, in place: a Word, Excel, PowerPoint or PDF document, or a text or
        code file. Only what you name changes; the layout, fonts, pictures and tables stay as they are.
        The version before is kept, so the user can undo it. For a changed version under another
        name ("make report_v2.docx from this"), copy_file it first and edit the copy.

        old and new are lists in the same order: each exact text in old becomes the text at the same
        place in new, everywhere it appears. Copy old from read_file. new="" deletes it.
        - To add text, give the words it goes after, and the same words with the new text:
          old=["Batch / Division"], new=["Batch / Division D20C"]; old=["Sign"], new=["Sign\\nSubmitted on 10 Nov"]
          adds a line below.
        - Word: old may be an id read_file printed. A paragraph (b12) or a table cell (t1.r3.c2) gets the
          new text; several lines make several paragraphs. A range (b6-b9) or a table (t1) with new=""
          is deleted.
        - Excel: old may be a cell (B4, or Mar!B4) and new its value.
        - Word: move="section 3" (or "b6-b9") with before="section 2" (or "b4", or "end") moves blocks,
          formatting and all; old and new are then [].

        Args:
            path: The file, by name or full path. Several files (a list, or a folder) get the same edits.
            old: The exact texts to change, e.g. ["Acme Ltd", "Invoice no 104"]. For a short value include
                the word before it ("Invoice no 104", not "104").
            new: What each becomes, in the same order, e.g. ["Apex Ltd", "Invoice no 105"]. Required: an
                optional new was left out by a 2B model on 9 of 26 edits (2026-12-17).
            pages: PDFs only, optional: the pages to change, e.g. "1" or "1-2". Empty is every page.
            move: Word only: the section ("section 3") or blocks ("b6-b9") to move.
            before: Where the moved blocks go: in front of this section or block, or "end".
        """
        names = [path] if isinstance(path, str) else list(path or [])
        targets: list[Path] = []
        for name in names:
            p = resolve(_plain(name).strip())
            targets += (sorted(f for f in p.iterdir() if f.is_file() and f.suffix.lower() in SUPPORTED
                               and not f.name.startswith((".", "~$"))) if p.is_dir() else [p])
        targets = list(dict.fromkeys(targets))
        if not targets:
            return _failed("give the file to change in path")
        if len(targets) > MAX_EDIT_FILES:
            return _failed(f"{len(targets)} files; at most {MAX_EDIT_FILES} at once")
        if absent := [t.name for t in targets if not t.is_file()]:
            return _failed(f"no file {', '.join(absent)}. Files in your workspace: {_workspace_names()}.")
        olds = [_plain(t) for t in ([old] if isinstance(old, str) else old or [])]
        news = [_plain(t) for t in ([new] if isinstance(new, str) else new or [])]
        if move.strip() and olds and not before.strip():
            # move="section 3", old=["section 2"]: the place went where the text to change goes (2026-12-17).
            return _failed(f'the place to move it to goes in before, not old: move="{move}", before="{olds[0]}"')
        if len(olds) != len(news):
            return _failed(f"old has {len(olds)} texts and new has {len(news)}: give one new text for each old one, "
                           "in the same order (\"\" to delete)")
        twice = {o for o, n in zip(olds, news, strict=True) if any(o == o2 and n != n2 for o2, n2 in zip(olds, news, strict=True))}
        if twice:
            # old=["Maya Iyer", "Maya Iyer"], new=["Arjun Rao", "Prepared by Arjun Rao"]: one won everywhere (2026-12-17).
            o = next(iter(twice))
            return _failed(f'"{o}" is in old twice with different new texts, and each old text is changed everywhere '
                           f'it appears: give it once, or give each with the words around it ("Prepared by {o}")')
        if not olds and not move.strip():
            return _failed("give the texts to change in old and new, or a move")
        if isinstance(pages, list):   # pages=["1"]: every call of a 6-PDF edit failed validation (2026-11-26)
            pages = ",".join(_plain(p) for p in pages)
        try:
            only = page_set(pages)
        except DocumentError as exc:
            return _failed(str(exc))
        done: list[str] = []
        failed: list[str] = []
        for src in targets:
            try:
                done.append(f"{shown(src)}: {_edit_one(src, list(zip(olds, news, strict=True)), only, move, before)}")
            except DocumentError as exc:
                failed.append(f"{src.name}: {exc}")
                continue
            except ImportError as exc:
                failed.append(f"{src.name}: the {skill_of_suffix(src)} skill's requirements are not installed "
                              f"({exc.name}); the user can install them on the Skills page")
                continue
            except Exception as exc:  # noqa: BLE001 - the model needs words, not a traceback
                # No path in it: the model is never shown where the workspace is. An OSError's text
                # has the paths, in Python's quoting, so only its reason is given (2026-11-17).
                said = (exc.strerror if isinstance(exc, OSError) and exc.strerror
                        else re.sub(r"[A-Za-z]:[\\/](?:[^\\/'\"\n]+[\\/])*", "", str(exc)))[:160]
                failed.append(f"{src.name}: could not be changed ({type(exc).__name__}: {said})")
                continue
            store.submit(src, chat)
        if not done:
            return _failed("no file was changed.\n" + "\n".join(f"- {f}" for f in failed))
        lines = [f"Edited {len(done)} of {len(targets)} file{'s' if len(targets) > 1 else ''}:", *done]
        if failed:
            lines += ["NOT changed (tell the user which and why; call again for these if it can be fixed):",
                      *(f"- {f}" for f in failed)]
        lines.append("The version before is kept: the user can undo this from the chat.")
        return "\n".join(lines)

    return {"create_file": create_file, "edit_file": edit_file}


__all__ = ["Drafts", "document_tools"]
