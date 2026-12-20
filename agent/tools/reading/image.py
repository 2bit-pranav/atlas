"""Images: shown to a model with vision, and the map."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agent.tools.reading.base import MAP_MARK, Reader, size_text
from agent.tools.result import error

IMAGES = {".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg", ".gif": "gif", ".webp": "webp"}
MAX_IMAGE = 10 * 1024 * 1024


def read(r: Reader, target: Path) -> Any:
    if not r.vision:
        return error("this model cannot see images.")
    if not target.is_file():
        # A guessed name: say which images there are, so the next call is right.
        there = sorted(p.name for p in r.workspace.iterdir() if p.suffix.lower() in IMAGES) if r.workspace.is_dir() else []
        if there:
            return error(f"no image {target.name}. Images in your workspace: "
                         + ", ".join(f'"{n}"' for n in there[:10]) + ".")
        return r.missing(target)
    if target.stat().st_size > MAX_IMAGE:
        return error(f"{target.name} is larger than {MAX_IMAGE // 1024 // 1024} MB.")
    fmt = IMAGES[target.suffix.lower()]
    return {"status": "success", "content": [{"image": {"format": fmt, "source": {"bytes": target.read_bytes()}}}]}


def outline(target: Path) -> str:
    try:
        from PIL import Image

        with Image.open(target) as img:
            return f"{MAP_MARK}{target.name}: image, {img.width}x{img.height} {img.format}, {size_text(target.stat().st_size)}."
    except Exception:  # noqa: BLE001 - the reader says what is wrong with it
        return ""


__all__ = ["IMAGES", "outline", "read"]
