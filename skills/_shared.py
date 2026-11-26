"""Shared helpers for the Atlas skill scripts (skills/AGENTS.md).

Each script is a ready-made command the model runs through `shell`: a 2B model
runs an existing script reliably and writes library code badly. Reading
documents is not here: that is Atlas's read tools (agent/tools/doc_reading.py).

Failures are one line (`fail`, `require`), never a traceback: a traceback is
noise to read past, and a missing-module one provokes `pip install`.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any


def header(**fields: Any) -> str:
    """A short, greppable header. Models read these better than prose."""
    return "\n".join(f"{k}: {v}" for k, v in fields.items() if v not in (None, ""))


def fail(message: str, *, hint: str = "") -> int:
    """Print `ERROR: message` (and an optional hint) to stderr; return exit code 2.

    A missing module is reworded, because a model "fixes" it with `pip install`,
    which lands in a different interpreter and changes nothing.
    """
    if isinstance(message, str) and "ModuleNotFoundError" in message:
        package = message.rsplit("No module named", 1)[-1].strip().strip("'\"").split("'")[0]
        return fail(
            f"a required library is missing: {package}",
            hint="this is an Atlas setup problem, not something to install. "
                 "Do NOT run pip install -- the interpreter that runs these "
                 "scripts already has the library; a bare `pip` installs "
                 "somewhere else. Report this to the user.",
        )
    body = f"ERROR: {message}"
    if hint:
        body += f"\nhint: {hint}"
    print(body, file=sys.stderr)
    return 2


def unquote(value: str) -> str:
    """Strip quoting a shell left behind.

    Under Windows `cmd.exe` an argument wrapped in `"..."` or `'...'` can reach
    argparse with the quotes attached, which then fails as `no such file`.

    Stripped repeatedly, so a doubly quoted value survives. Paired quotes only:
    an unbalanced one is more likely part of the value than bad quoting.
    """
    value = value.strip()
    while len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1].strip()
    return value


def require(*names: str) -> tuple[Any, ...]:
    """Import third-party libraries, failing with a message the model can use.

    A bare module-level import fails before `main_wrapper` can catch it, and
    the traceback provokes `pip install`, which lands in a different
    interpreter and fixes nothing. So scripts import third-party libraries here.
    """
    import importlib

    try:
        return tuple(importlib.import_module(name) for name in names)
    except ModuleNotFoundError as exc:
        missing = (exc.name or names[0]).strip("'")
        raise SystemExit(
            f"ERROR: a required library is missing: {missing}\n"
            f"hint: this is an Atlas setup problem, not something to install. "
            f"Do NOT run pip install -- the interpreter running these scripts "
            f"already has the library; a bare `pip` installs somewhere else. "
            f"Report this to the user."
        ) from None


def resolve(path: str) -> Path:
    """An input file's path. An absolute path as is. A relative one is looked
    for where the command runs (the chat's workspace), then in each allowed
    folder (`$ATLAS_FOLDERS`, the same rule as Atlas's file tools), then in
    each chat folder under ./data/chats. A bare name found nowhere is looked
    up by name in the allowed folders (`find_by_name`); else returned
    unchanged."""
    import os

    path = unquote(path)
    candidate = Path(path)
    if candidate.is_absolute() or candidate.exists():
        return candidate
    folders = [Path(f) for f in os.environ.get("ATLAS_FOLDERS", "").split(os.pathsep) if f]
    for folder in folders:
        if (folder / path).exists():
            return folder / path
    here = Path.cwd() / "data" / "chats"
    if here.is_dir():
        for chat in here.iterdir():
            target = chat / path
            if target.exists():
                return target
    if candidate.parent == Path(".") and (found := find_by_name(candidate.name, folders)) is not None:
        return found
    return candidate


#: Folders `find_by_name` never walks: tools' and programs' own trees.
_SKIP_DIRS = {"node_modules", ".venv", "venv", "__pycache__", ".git", "site-packages", "AppData"}


def find_by_name(name: str, folders: list[Path], depth: int = 4, budget: int = 20000) -> Path | None:
    """The one file called `name` within `depth` levels of the allowed folders.

    After listing `Demo/Invoices`, a small model often names a file by its bare
    name (`invoice-x.pdf`), which exists nowhere relative to anything. Only a
    *unique* match is returned, so two files of the same name are never
    guessed between; the walk is bounded, and for inputs only (never where to
    write).
    """
    import os

    matches: list[Path] = []
    seen = 0
    for root in folders:
        base = len(Path(root).parts)
        for dirpath, dirnames, filenames in os.walk(root):
            seen += len(filenames) + len(dirnames)
            if seen > budget:
                return None
            if len(Path(dirpath).parts) - base >= depth:
                dirnames[:] = []
            dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS and not d.startswith(".")]
            if name in filenames:
                matches.append(Path(dirpath) / name)
                if len(matches) > 1:
                    return None
    return matches[0] if matches else None


#: A document larger than this is refused, local or downloaded.
MAX_DOWNLOAD_BYTES = 100 * 1024 * 1024

#: The one place a document link is opened. `read_pdf` and the backend (the
#: extension's PDF import and PDF viewer) all come through here, so `file://` and `http(s)://` are checked the same way everywhere.


class LinkError(ValueError):
    """A document link that cannot be opened; the message is one line."""


def _public(link: str) -> None:
    """Refuse a link to this computer or the local network (LinkError).

    A document link is fetched from here, by the backend, which can reach what a
    website cannot: Atlas's own API on 127.0.0.1 (it trusts local requests), the
    model server, a router. Every address the name resolves to must be public.
    `ATLAS_LOCAL_LINKS` (host:port, comma-separated, set when Atlas is started)
    lets the live test suite serve its fixtures from 127.0.0.1; nothing else sets it.
    """
    import ipaddress
    import os
    import socket
    import urllib.parse

    parsed = urllib.parse.urlparse(link)
    host = parsed.hostname or ""
    if parsed.scheme not in ("http", "https") or not host:
        raise LinkError(f"cannot open a {parsed.scheme or 'plain'} link")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    if f"{host}:{port}" in [h.strip() for h in os.environ.get("ATLAS_LOCAL_LINKS", "").split(",")]:
        return
    try:
        found = {info[4][0] for info in socket.getaddrinfo(host, port)}
    except OSError:
        raise LinkError(f"could not find {host}") from None
    for address in found:
        ip = ipaddress.ip_address(str(address).split("%")[0])
        if not ip.is_global:
            raise LinkError(f"{host} is on this computer or the local network; only public links are opened")


def open_link(link: str, magic: bytes, kind: str) -> tuple[str, Path | None, bytes | None]:
    """A document link, checked: (file name, local path or None, downloaded bytes or None).

    `file://` is read where it is; `http(s)://` is downloaded. Either way the
    document must start with `magic` (`b"%PDF"`) and be at most 100 MB, so a
    link can never be used to read some other file off the disk. A link that
    returns a web page instead (a login page, an error) is refused rather than
    read as a broken document.
    """
    import re
    import urllib.parse
    import urllib.request

    parsed = urllib.parse.urlparse(link)
    if parsed.scheme == "file":
        source = Path(urllib.request.url2pathname(parsed.netloc + parsed.path))
        if not source.is_file():
            raise LinkError(f"no such file: {source}")
        if source.stat().st_size > MAX_DOWNLOAD_BYTES:
            raise LinkError(f"{source.name} is larger than {MAX_DOWNLOAD_BYTES >> 20} MB")
        with source.open("rb") as fh:
            if not fh.read(len(magic)).startswith(magic):
                raise LinkError(f"{source.name} is not a {kind}")
        return source.name, source, None
    if parsed.scheme not in ("http", "https"):
        raise LinkError(f"cannot open a {parsed.scheme or 'plain'} link")

    _public(link)

    class Checked(urllib.request.HTTPRedirectHandler):
        """Each redirect is checked like the link itself: a public address can
        answer "go to http://127.0.0.1:8000/..."."""

        def redirect_request(self, req, fp, code, msg, headers, newurl):
            _public(newurl)
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    request = urllib.request.Request(link, headers={"User-Agent": "Mozilla/5.0 (Atlas)", "Accept": "*/*"})
    try:
        with urllib.request.build_opener(Checked).open(request, timeout=60) as response:
            data = response.read(MAX_DOWNLOAD_BYTES + 1)
            final = response.geturl()
            disposition = response.headers.get("Content-Disposition", "")
    except Exception as exc:  # noqa: BLE001 - one line, not a traceback
        raise LinkError(f"could not download {link}: {exc}") from None
    if len(data) > MAX_DOWNLOAD_BYTES:
        raise LinkError(f"{link} is larger than {MAX_DOWNLOAD_BYTES >> 20} MB")
    if not data.startswith(magic):
        raise LinkError(f"{link} returned a web page, not a {kind} (it may need a login)")
    m = re.search(r"""filename\*?=(?:UTF-8'')?"?([^";]+)""", disposition)
    name = urllib.parse.unquote(m.group(1) if m else Path(urllib.parse.urlparse(final).path).name)
    return name or "download", None, data


def save_link(link: str, suffix: str, magic: bytes, kind: str, folder: Path,
              copy_local: bool = False) -> tuple[Path, str]:
    """A document link as a file: (path, what happened).

    A web document is saved in `folder` under its own name, so later steps
    (merge, convert, a second read) can name it; the same link again reuses
    the copy. A local one is used where it is, or copied into `folder` with
    `copy_local` (an attachment, which the agent's workspace should hold).
    """
    import json
    import re
    import shutil

    index = folder / ".atlas-downloads.json"
    try:
        known = json.loads(index.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        known = {}
    if (name := known.get(link)) and (folder / name).is_file():
        return folder / name, f"downloaded earlier as {name}"

    name, source, data = open_link(link, magic, kind)
    if source is not None and not copy_local:
        return source, "local file"
    stem = re.sub(r"[^\w.-]+", "-", Path(name).stem).strip("-.")[:80] or "download"
    target, n = folder / f"{stem}{suffix}", 2
    while target.exists():
        target, n = folder / f"{stem}-{n}{suffix}", n + 1
    if source is not None:
        shutil.copyfile(source, target)
        return target, f"copied to {target.name}"
    target.write_bytes(data or b"")
    known[link] = target.name
    index.write_text(json.dumps(known, indent=1), encoding="utf-8")
    return target, f"downloaded to {target.name}"


def main_wrapper(fn: Any) -> int:
    """Run a script's main(), turning any escape into a one-line ERROR."""
    try:
        return fn()
    except SystemExit:
        raise
    except FileNotFoundError as exc:
        return fail(f"file not found: {exc.filename}",
                    hint="check the path you were given in the message")
    except Exception as exc:  # noqa: BLE001
        return fail(f"{type(exc).__name__}: {exc}")


__all__ = [
    "LinkError",
    "created",
    "default_output",
    "fail",
    "header",
    "main_wrapper",
    "open_link",
    "output_path",
    "page_list",
    "require",
    "resolve",
    "save_link",
    "unquote",
]

# ------------------------------------------------------------------ pages --


def page_list(spec: str, total: int) -> list[int]:
    """`1-3,7`, `5-`, `all` -> 0-based indices, **in the order given**.

    Unlike `doc_reading.parse_pages` this keeps order and repeats, because
    merging `3,1-2` means page 3 first. Raises ValueError on anything that
    is not a page, so a typo fails instead of silently dropping pages.
    """
    spec = (spec or "all").strip().lower()
    if spec in ("all", "*", ""):
        return list(range(total))
    out: list[int] = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        a, dash, b = part.partition("-")
        start = int(a) if a.strip() else 1
        end = (int(b) if b.strip() else total) if dash else start
        if not (1 <= start <= total and 1 <= end <= total):
            raise ValueError(f"page {part!r} is outside 1-{total}")
        step = 1 if end >= start else -1
        out.extend(i - 1 for i in range(start, end + step, step))
    return out


def output_path(name: str) -> Path:
    """Where a script writes: a bare name lands in the chat workspace (cwd).

    Never an existing file: `name-2.ext` and so on instead, as create_document
    does. The tool policy checks an existing path as read (run_skill), so a
    script must not be able to replace it."""
    path = Path(unquote(name))
    path = path if path.is_absolute() else Path.cwd() / path
    path.parent.mkdir(parents=True, exist_ok=True)
    return free(path)


def output_and_inputs(output: str, inputs: list[str], default: str,
                      exists: Any) -> tuple[str, list[str]]:
    """The output comes first; the model also gives only inputs, or puts the output last.
    An existing first file is an input (an output never replaces a file); then a missing file
    with the default's suffix named last is the output ("a.xlsx b.xlsx combined.xlsx",
    2026-11-21), else `default`. `exists(arg)` says whether an argument names a file."""
    if not exists(output):
        return output, inputs
    inputs = [output, *inputs]
    last = inputs[-1]
    if len(inputs) > 2 and Path(unquote(last)).suffix.lower() == Path(default).suffix and not exists(last):
        return last, inputs[:-1]
    return default, inputs


def free(target: Path) -> Path:
    """`target`, or the first `name-2.ext`, `name-3.ext` ... that does not exist."""
    n, out = 2, target
    while out.exists():
        out, n = target.with_name(f"{target.stem}-{n}{target.suffix}"), n + 1
    return out


def default_output(src: Path, suffix: str) -> Path:
    """Where a conversion goes when no output is named: beside the input when
    that is in the workspace (where the model then looks for it), else in the
    workspace, so the user gets it as a download."""
    target = src.with_suffix(suffix)
    try:
        target.resolve().relative_to(Path.cwd().resolve())
        return free(target)
    except ValueError:
        return free(Path.cwd() / target.name)


def shown(path: Path) -> str:
    """A path as the model should repeat it: relative to the workspace when it
    is in it (`Demo/x.docx`, not a bare `x.docx` that reads as "beside the
    input"), else in full; forward slashes either way."""
    try:
        return path.resolve().relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        return path.resolve().as_posix()


def created(names: Path | str, /, **details: Any) -> str:
    """The lines every writing script ends with, so the model tells the user."""
    names = shown(names) if isinstance(names, Path) else names
    return header(created=names, **details) + "\nThe user sees it as a download in the chat."
