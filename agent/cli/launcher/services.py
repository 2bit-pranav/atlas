"""The command lines of the processes Atlas starts, built from settings."""


from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

from agent.config.settings import Settings
from agent.model import local as llama
from agent.model.gguf import GGUFError, header

#: VRAM llama.cpp leaves free when it shrinks the context to fit the GPU. Its default, 1024 MiB,
#: would halve a 4B model's context on a 4 GB card; 128 gave it 28.9k, 64 gives 32.5k (2026-12-22).
FIT_MARGIN_MIB = 64
#: The smallest context the fit may choose; below it, layers spill instead.
FIT_MIN_CONTEXT = 8192
#: The context stored at 8 bits, not 16: half the memory, so 32k fits where 16k did (docs/decisions.md, 2026-12-22).
CACHE_TYPE = "q8_0"
#: How llama.cpp says the GPU is full (Vulkan, CUDA).
_OUT_OF_GPU = ("ErrorOutOfDeviceMemory", "out of memory", "failed to allocate")


def out_of_gpu_memory(lines: list[str]) -> bool:
    """Whether llama-server's last lines say it ran out of GPU memory."""
    return any(mark.lower() in line.lower() for line in lines for mark in _OUT_OF_GPU)


def context_args(gguf: Path, context_size: int) -> list[str]:
    """At most `context_size` tokens of context, fewer if the model and that context do not fit the GPU.

    Given `-c`, llama.cpp never shrinks it, and what does not fit spills to shared memory: Qwen3.5-4B
    at 32k on a 4 GB card generated 25 tokens/s, fitted at 16k 45 (2026-12-17). So `-c` is left unset,
    the model's trained length (where an unset context starts) is lowered to `context_size`, and
    llama.cpp's fit brings it down from there. The YaRN base stays the model's own. The context
    actually given is in /props (`server/backend.py`)."""
    try:
        meta = header(gguf)
    except (OSError, GGUFError, ValueError):
        meta = {}
    arch = meta.get("general.architecture")
    trained = meta.get(f"{arch}.context_length")
    if not isinstance(trained, int) or trained < context_size:
        return ["-c", str(context_size)]   # unknown, or more than it was trained on: as asked
    return ["--override-kv", f"{arch}.context_length=int:{context_size}", "--yarn-orig-ctx", str(trained),
            "-fitt", str(FIT_MARGIN_MIB), "-fitc", str(min(FIT_MIN_CONTEXT, context_size))]


def build_llamacpp_args(settings: Settings, api_key: str | None = None, projector_on_gpu: bool = True) -> list[str]:
    """llama-server with the model chosen in Settings. Raises llama.ModelError.

    `projector_on_gpu=False` reads images on the CPU. llama.cpp's fit sizes the context without the
    image projector, so a model whose context was fitted to the GPU has no room left for it: Qwen3.5-4B
    crashed loading its 672 MB projector. On the CPU its context is not cut and text runs as fast
    (40 tok/s either way); a page image takes 18 s instead of 6 (2026-12-18)."""
    model = settings.model
    args: list[str] = [settings.llamacpp.binary]
    if settings.llamacpp.subcommand:  # `llama serve` rather than `llama-server`
        args.append(settings.llamacpp.subcommand)

    chosen = llama.current(settings)
    args += ["-m", str(chosen.gguf), "--alias", chosen.name]
    if chosen.mmproj is not None:
        args += ["--mmproj", str(chosen.mmproj)]
        if not projector_on_gpu:
            args.append("--no-mmproj-offload")

    gpu_layers = model.gpu_layers
    args += [
        "--no-ui",
        *context_args(chosen.gguf, model.context_size),
        "-ngl", str(gpu_layers),
        "-b", str(model.batch_size), "-ub", str(model.ubatch_size),
    ]
    if model.threads:
        args += ["-t", str(model.threads)]
    # Always pass the port: llama.cpp's own default is due to change.
    args += ["--host", "127.0.0.1", "--port", str(settings.ports.llama)]
    args += ["-np", str(model.parallel_slots), "-fa", "on" if model.flash_attention else "off"]
    if model.flash_attention:   # llama.cpp quantises the values only with it
        args += ["-ctk", CACHE_TYPE, "-ctv", CACHE_TYPE]
    if model.jinja:
        args.append("--jinja")
    args += ["--reasoning", model.reasoning]
    if api_key:
        args += ["--api-key", api_key]
    args += list(settings.llamacpp.extra_args)
    return args


def build_backend_args(settings: Settings) -> list[str]:
    """The FastAPI backend. Never `--reload` (see server/main.py)."""
    return [sys.executable, "-m", "uvicorn", "server.main:app",
            "--host", "127.0.0.1", "--port", str(settings.ports.backend)]


def npm() -> str | None:
    return shutil.which("npm.cmd" if os.name == "nt" else "npm")


def build_vite_args(settings: Settings) -> list[str]:
    """The Vite dev server with hot reload, for `atlas start --dev`."""
    exe = npm()
    if not exe:
        raise FileNotFoundError("npm is not on PATH; `--dev` needs Node.js")
    return [exe, "run", "dev", "--", "--host", "127.0.0.1", "--port", str(settings.ports.client)]


def describe_args(args: list[str]) -> str:
    shown = ["***" if i and args[i - 1] == "--api-key" else a for i, a in enumerate(args)]
    return " ".join(f'"{a}"' if " " in a else a for a in shown)


__all__ = ["build_backend_args", "build_llamacpp_args", "build_vite_args", "describe_args", "npm"]
