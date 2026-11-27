"""Writing files: create one from Markdown, change words inside a document, or change one block or cell.

`create_file` is always offered: it makes every new file, documents and text alike. The
tools that change an existing document come with its type's skill (`SKILL_TOOLS`,
registered by `runtime/skill_tools.py`) once a document of that type is attached,
named or read, so the tool list a chat starts with stays small.

The model writes **Markdown**, which a small model writes reliably, and these
converters turn it into docx, pdf or xlsx. Hand-written JSON piped through
`echo '...' |` broke on the first apostrophe and on any slip in nesting, and
the model then wrote plain text into a `.docx` -- a corrupt file.

Guarantees:

1. **Never a corrupt file.** Each document is written to a temporary file,
   reopened with its own library to prove it parses, and only then moved into
   place. A failure leaves the previous version untouched.
2. **Never a lost file.** `create_file` does not replace an existing file:
   it saves under a new name. After failed edits the model regenerated a whole
   workbook over the original, with one month's figures replaced by another's
   (decisions.md, 2026-11-03).
3. **Edits by address.** `edit_docx` and `edit_xlsx` take the block or cell the
   reader printed, and only for a version of the file this chat attached or read.
   **Words changed in place.** `replace_in_doc` changes words inside a copy of a PDF,
   Word, Excel or PowerPoint file and nothing else (`replace.py`): an existing
   document is never read and made again to change it.
4. **One precise error,** in words the model can act on, not a traceback.
5. **Binary files are only written through these tools.** The tool policy
   (`policy.py`) refuses `edit_text` and shell text writes
   on .docx/.xlsx/.pdf/.pptx.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from strands import tool

from agent.ingest.store import Store
from agent.tools.documents.base import DocumentError, _atomic
from agent.tools.documents.blocks import edit_docx_block, set_xlsx_cell
from agent.tools.documents.create import create
from agent.tools.documents.docx import _check_docx
from agent.tools.documents.references import REFERENCE, expand
from agent.tools.documents.replace import SUPPORTED, Ambiguous, Outcome, page_set, pairs, replace_in
from agent.tools.documents.xlsx import _check_xlsx

#: The tools that change an existing document of each type, in their fixed registration order.
SKILL_TOOLS: dict[str, tuple[str, ...]] = {
    "pdf": ("replace_in_doc",),
    "docx": ("edit_docx", "replace_in_doc"),
    "xlsx": ("edit_xlsx", "replace_in_doc"),
}
#: Files one replace_in_doc call may change.
MAX_REPLACE_FILES = 60
#: Where a turn's changed copies go: one folder in the workspace, each copy under its own name.
#: Not a file beside each original: asked for six PDFs twice, the chat had 17 (2026-11-15).
BATCH_FOLDER = "edited"
#: Gemma's tool-call format marks a string with these; llama.cpp left them in an argument
#: (every key of a dictionary argument, 2026-11-16), and the text was then never found.
_MARKS = re.compile(r'<\|"\|>')


def _plain(text: Any) -> str:
    return _MARKS.sub("", str(text)).strip()


def skill_of(tool_name: str) -> str | None:
    """The first skill that brings `tool_name`: a call to it before then registers it."""
    return next((s for s, names in SKILL_TOOLS.items() if tool_name in names), None)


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


#: Words in a row that, copied from a document the chat read, make a new document a retyped one.
RETYPED_RUN = 12
#: ... or this share of a longer document's five-word phrases.
RETYPED_SHARE = 0.5
_CONVERT = re.compile(r"\b(?:convert|export|save (?:it |this |them )?as|turn (?:it|this|them) into)\b", re.I)
_IMAGE_LINE = re.compile(r"!\[[^\]]*\]\([^)]*\)")


def _grams(words: list[str], n: int) -> set[tuple[str, ...]]:
    return {tuple(words[i:i + n]) for i in range(len(words) - n + 1)}


def retyped(content: str, documents: list[tuple[str, str]]) -> str | None:
    """The document `content` retypes, or None. Asked to change two cells of a PDF, the model
    typed the page out again as a new PDF, its pictures and layout gone (2026-11-16)."""
    mine = re.findall(r"\w+", _IMAGE_LINE.sub(" ", REFERENCE.sub(" ", content)).lower())
    if len(mine) < RETYPED_RUN:
        return None
    runs, fives = _grams(mine, RETYPED_RUN), _grams(mine, 5)
    for name, text in documents:
        theirs = re.findall(r"\w+", text.lower())
        if runs & _grams(theirs, RETYPED_RUN):
            return name
        if len(mine) >= 40 and len(fives & _grams(theirs, 5)) >= RETYPED_SHARE * len(fives):
            return name
    return None


def _own_words(value: str, said: str) -> bool:
    """Whether `value` is in what the user wrote, compared loosely (case, spacing, punctuation)."""
    def squash(text: str) -> str:
        return re.sub(r"[^0-9a-z]", "", text.lower())

    return not squash(value) or squash(value) in squash(said)


def _as_the_user_said(old: str, said: str) -> list[str]:
    """`old` with the word or two the user wrote before it ("33" -> "roll no 33", "no 33"), longest first.
    Asked to change "roll no 33", the model passed "33", which a report also has as a room number."""
    words = [w.strip(".,;:!?()\"'") for w in said.split()]
    found: list[str] = []
    for i, w in enumerate(words):
        if w.lower() == old.lower():
            found += [" ".join(words[max(0, i - n):i + 1]) for n in (2, 1) if i - n >= 0]
    return list(dict.fromkeys(f for f in found if len(f.split()) > 1))


def document_tools(workspace: Path, shown: Callable[[Path], str], resolve: Callable[[str], Path],
                   store: Store, chat: str, drafts: set[Path] | None = None, place_new: Callable[[str], Path] | None = None,
                   said: Callable[[], str] | None = None) -> dict[str, Any]:
    """The writing tools for one chat, by name. `resolve` places a path as every
    file tool does (`placement.locate`). `said` gives the user's own words in the chat:
    what `replace_in_doc` may write (None: not checked)."""
    #: What replace_in_doc made this turn, by source: its copy, and the replacements and pages that
    #: made it. Called again for a file, it makes that copy again from the original with these and
    #: the new ones together: a second call adds to the first, or corrects it, and never leaves
    #: two half-changed copies. One folder holds the turn's copies, whether the files came in one
    #: call or one call each.
    replaced: dict[Path, tuple[Path, dict[str, str], set[int] | None, dict[str, str]]] = {}
    batch: list[Path] = []

    def _current(target: Path) -> str | None:
        """Why the file cannot be edited by address, or None. It must be a version
        this chat attached or read: block and cell ids belong to that version."""
        if not target.is_file():
            names = sorted(p.name for p in workspace.glob("*") if p.is_file() and not p.name.startswith("."))
            return f"no file {target.name}. Files in your workspace: {', '.join(names) or 'none'}."
        sha = store.identify(target)
        if store.owner_of(chat, sha[:12]) != sha:
            return f"{target.name} has not been read in this chat, or it changed since. Read it first."
        return None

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
        Never retype a table or numbers from another file: put a reference on its own
        line and the data is copied in exactly: {{report.docx#t1}} (a Word table),
        {{sales.xlsx!North!A1:C41}} (cells), {{sales.xlsx sql: SELECT ...}} or
        {{orders.csv sql: SELECT region, SUM(total) FROM orders GROUP BY region}}.
        An existing file is never replaced: the new one gets a new name. To change words
        in a document that exists, use replace_in_doc: never read a document and create it again
        to change it. For one paragraph or cell, edit_docx or edit_xlsx.

        Args:
            path: File name (saved in your workspace) or a full path, ending in .docx, .pdf, .xlsx,
                .md, .txt, .csv, .json or .html.
            content: The document, as Markdown (a text file: its exact text).
            title: Optional document title.
        """
        asked = (place_new or resolve)(path)   # a new file: a bare name is the workspace's
        target = _free(asked, drafts)
        if not (said is not None and _CONVERT.search(said())) and (copied := retyped(content, store.texts(chat))):
            return _failed(f"this retypes {copied}, and a document made again by hand loses its layout and "
                           "pictures. To change words in it, use replace_in_doc: it keeps everything else. To make "
                           "it another format, use its skill's conversion script. To reuse a table from it in a "
                           "new document, put a reference on its own line. A new document may quote a few words "
                           "of it, not copy it.")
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

    @tool(name="edit_docx")
    def edit_docx(path: str, block: str, text: str) -> Any:
        """Change one paragraph or one table cell of a Word document, keeping everything else.

        For a name or a word to change wherever it appears, use replace_in_doc instead: one call
        changes every place, headers included, and keeps the formatting inside each paragraph.

        `block` is an id read_file printed: a paragraph like b12, or a table cell like t1.r3.c2
        (table 1, row 3, column 2). `text` is the block's whole new text,
        e.g. block="t1.r3.c3", text="18 days".

        Args:
            path: The .docx file name in your workspace, or its full path.
            block: The paragraph or cell id from read_file.
            text: The new text for that paragraph or cell.
        """
        target = resolve(path)
        if target.suffix.lower() != ".docx":
            hint = " Use edit_xlsx for a workbook." if target.suffix.lower() in (".xlsx", ".xlsm") else ""
            return _failed(f"{target.name} is not a .docx.{hint}")
        if (why := _current(target)) is not None:
            return _failed(why)
        try:
            old = _atomic(target, lambda p: {"old": edit_docx_block(target, p, block, text)}, _check_docx)["old"]
        except DocumentError as exc:
            return _failed(str(exc))
        except Exception as exc:  # noqa: BLE001
            return _failed(f"could not edit {target.name}: {type(exc).__name__}: {exc}")
        store.submit(target, chat)
        return f'Edited {shown(target)}, {block.strip()}: "{old[:200]}" is now "{text[:200]}".'

    @tool(name="edit_xlsx")
    def edit_xlsx(path: str, cell: str, value: str) -> Any:
        """Set exactly one cell of an Excel workbook, keeping everything else.

        Not for a name or a word that may appear in several cells: use replace_in_doc, which
        changes every cell that has it in one call. "Change X to Y" is replace_in_doc.

        `cell` is like B2, or Mar!B2 for a sheet other than the first; read_file shows the
        row numbers and column letters. Numbers are stored as numbers,
        e.g. cell="Mar!B2", value="5000".

        Args:
            path: The .xlsx file name in your workspace, or its full path.
            cell: The cell, e.g. "Mar!B2".
            value: The new value.
        """
        target = resolve(path)
        if target.suffix.lower() not in (".xlsx", ".xlsm"):
            hint = " Use edit_docx for a Word document." if target.suffix.lower() == ".docx" else ""
            return _failed(f"{target.name} is not an Excel workbook.{hint}")
        if (why := _current(target)) is not None:
            return _failed(why)
        try:
            sheet, ref, old = _atomic(
                target, lambda p: {"r": set_xlsx_cell(target, p, cell, value)}, _check_xlsx)["r"]
        except DocumentError as exc:
            return _failed(str(exc))
        except Exception as exc:  # noqa: BLE001
            return _failed(f"could not edit {target.name}: {type(exc).__name__}: {exc}")
        store.submit(target, chat)
        return f"Set {shown(target)}, {sheet}!{ref}: {old!r} is now {value!r}."

    @tool(name="replace_in_doc")
    def replace_in_doc(files: list[str], old: list[str], new: list[str], pages: str | list[str] = "") -> Any:
        """Change words inside existing PDF, Word, Excel or PowerPoint files; everything else stays exactly as it is.

        Use it whenever the user wants the same document with some text changed or added: a name,
        a number, a date, a line, in one file or many. The layout, fonts, pictures and tables are
        kept, each file gets a changed copy and the originals are left alone. Never re-create a
        document to change it. Give every file and every change in one call.

        To add text, give the words it goes after as old, and the same words followed by the new
        text as new: old=["Batch / Division"], new=["Batch / Division D20C"] fills the empty table
        cell beside "Batch / Division"; old=["Sign"], new=["Sign\nSubmitted on 10 Nov 2026"] adds
        a line below "Sign".

        Args:
            files: Every file to change, by name, or a folder to change every document in it.
            old: The texts to find, e.g. ["Acme Ltd", "Invoice no 104"]. For a short value include
                the word before it ("Invoice no 104", not "104"), so only that one is changed.
            new: What each becomes, in the same order, e.g. ["Apex Ltd", "Invoice no 105"].
                It must be the user's own words.
            pages: Optional, PDFs only: the pages to change, e.g. "1" or "1-2". Empty is every page.
        """
        old, new = [_plain(t) for t in old], [_plain(t) for t in new]
        if len(old) != len(new):
            return _failed(f"old has {len(old)} texts and new has {len(new)}: give one new text for each old one, "
                           "in the same order")
        replacements = dict(zip(old, new, strict=True))
        if isinstance(pages, list):   # pages=["1"]: every call of a 6-PDF edit failed validation (2026-11-26)
            pages = ",".join(_plain(p) for p in pages)
        try:
            pairs(replacements)
            only = page_set(pages)
        except DocumentError as exc:
            return _failed(str(exc))
        targets: list[Path] = []
        for name in files:
            p = resolve(str(name))
            targets += (sorted(f for f in p.iterdir() if f.is_file() and f.suffix.lower() in SUPPORTED
                               and not f.name.startswith((".", "~$"))) if p.is_dir() else [p])
        targets = list(dict.fromkeys(targets))
        if not targets:
            return _failed("no PDF, Word, Excel or PowerPoint file was given")
        if len(targets) > MAX_REPLACE_FILES:
            return _failed(f"{len(targets)} files; at most {MAX_REPLACE_FILES} at once")
        if (absent := [t.name for t in targets if not t.is_file()]):
            names = sorted(p.name for p in workspace.glob("*") if p.is_file() and not p.name.startswith("."))
            return _failed(f"no file {', '.join(absent)}. Files in your workspace: {', '.join(names) or 'none'}.")
        words = said() if said is not None else ""
        if said is not None:
            if (invented := [p.becomes for p in pairs(replacements) if not _own_words(p.becomes, words)]):
                return _failed(f'the new text "{invented[0]}" is not in anything the user wrote. Ask the user '
                               "to confirm the exact new text, then call again.")
        if not batch:
            batch.append(_free(workspace / BATCH_FOLDER))
        done: list[tuple[Path, Path, Outcome]] = []
        failed: list[str] = []
        for src in targets:
            target, earlier, earlier_pages, meant = replaced.get(src) or (None, {}, only, {})
            if target is None:
                target = _free(batch[0] / src.name)
            # With this turn's earlier replacements in this file (the same old text: the new one wins).
            together = {**{o: n for o, n in earlier.items() if o not in replacements}, **replacements}
            scope = None if only is None or earlier_pages is None else only | earlier_pages

            def change(meant: dict[str, str], src: Path = src, target: Path = target,
                       together: dict[str, str] = together, scope: set[int] | None = scope) -> Outcome:
                # A short value goes in as the user wrote it: "33" as "roll no 33" -> "roll no 43".
                wanted = pairs({meant.get(o, o): (f"{meant[o].rsplit(None, 1)[0]} {n}" if o in meant else n)
                                for o, n in together.items()})
                return _atomic(target, lambda tmp: {"made": replace_in(src, tmp, wanted, scope)},
                               lambda _tmp: None)["made"]

            def unclear_in(made: Outcome) -> Ambiguous | None:
                return next((e for _o, e in made.skipped if isinstance(e, Ambiguous)), None)

            try:
                made: Outcome | None
                try:
                    made = change(meant)
                    unclear = unclear_in(made)
                except Ambiguous as exc:
                    made, unclear = None, exc
                if unclear is not None:
                    # The user's own words say which one: "33" was "roll no 33" in their message.
                    given = next(o for o in together if o.strip() == unclear.old)
                    for said_as in (_as_the_user_said(unclear.old, words) if said is not None else []):
                        try:
                            trial = change({**meant, given: said_as})
                        except DocumentError:
                            continue
                        if all(o != said_as for o, _e in trial.skipped):
                            made, meant = trial, {**meant, given: said_as}
                            break
                    else:
                        if made is None:
                            raise unclear
                        made = change(meant)          # the copy on disk is the one reported, not a trial
                assert made is not None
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
                said_plainly = (exc.strerror if isinstance(exc, OSError) and exc.strerror
                                else re.sub(r"[A-Za-z]:[\\/](?:[^\\/'\"\n]+[\\/])*", "", str(exc)))[:160]
                failed.append(f"{src.name}: could not be changed ({type(exc).__name__}: {said_plainly})")
                continue
            replaced[src] = (target, together, scope, meant)
            if drafts is not None:
                drafts.add(target)
            store.submit(target, chat)
            done.append((src, target, made))
        if batch and batch[0].is_dir() and not any(batch[0].iterdir()):
            batch.pop().rmdir()                              # nothing was changed: no empty folder left
        if not done:
            return _failed("no file was changed.\n" + "\n".join(f"- {f}" for f in failed))
        where = (f"the copies are in {shown(batch[0])}/" if len(targets) > 1 else f"the copy is {shown(done[0][1])}")
        lines = [f"Changed {len(done)} of {len(targets)} file{'s' if len(targets) > 1 else ''}; {where}. "
                 "The originals are untouched."]
        same = len({made.line() for _s, _t, made in done}) == 1
        if same and len(done) > 1:
            lines.append(f"In each: {done[0][2].line()}.")
        else:
            lines += [f"- {src.name}: {made.line()}" for src, _t, made in done]
        if any(made.done for _s, _t, made in done):
            lines.append("Checked by code: each copy opens, and nothing but the replaced words changed "
                         "(the same pages, pictures and layout).")
        if (notes := list(dict.fromkeys(n for _s, _t, made in done for n in made.notes))):
            lines += ["Tell the user:", *(f"- {n}" for n in notes)]
        if (left := [f"{src.name}: {e}" for src, _t, made in done for _o, e in made.skipped]):
            lines += ["Left out of these copies (tell the user; call again with words the document has, and the "
                      "changes above are kept):", *(f"- {f}" for f in left)]
        if failed:
            lines += ["NOT changed (tell the user which and why; call again for these if the words can be fixed):",
                      *(f"- {f}" for f in failed)]
        lines.append("The user sees the copies as a download in the chat.")
        return "\n".join(lines)

    return {"create_file": create_file, "edit_docx": edit_docx, "edit_xlsx": edit_xlsx,
            "replace_in_doc": replace_in_doc}


__all__ = ["SKILL_TOOLS", "Drafts", "document_tools", "skill_of"]
