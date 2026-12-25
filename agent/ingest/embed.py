"""The model behind search by meaning: a text or a picture as a vector; close vectors mean alike.

EmbeddingGemma 2 (Apache 2.0) on onnxruntime, on the CPU: the GPU is full with the chat model.
One core, and no spinning threads: at four it was only twice as fast and heated a laptop.
Optional: without its files (`python -m agent.ingest.embed` downloads them) search is by words.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np

NAME = "embeddinggemma-2"
REPO = "https://huggingface.co/onnx-community/embeddinggemma-2-ONNX/resolve/daa72c51243991dfcaf9f9137d2c573d8f7790c0/"
FILES = ("onnx/model_q4.onnx", "onnx/model_q4.onnx_data", "onnx/vision_encoder_q4.onnx",
         "onnx/vision_encoder_q4.onnx_data", "tokenizer.json")
MAX_TOKENS = 512
#: The smallest size the model takes, 1 s a picture. Four times it took five times as long and found no more.
PICTURE_TOKENS = 70
PATCH = 16
START, END, PICTURE, PICTURE_START, PICTURE_END = 2, 1, 258880, 255999, 258882


class Embedder:
    """Loaded on first use; the picture half is let go with `rest`."""

    def __init__(self, folder: Path) -> None:
        from tokenizers import Tokenizer, Truncation

        self.folder = folder
        tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        tokenizer.truncation, tokenizer.padding = Truncation(max_length=MAX_TOKENS), None
        self.tokenizer = tokenizer.compile()
        self.model = self._load("model_q4.onnx")
        self.eyes: Any = None

    def _load(self, name: str) -> Any:
        import onnxruntime as ort

        o = ort.SessionOptions()
        o.intra_op_num_threads = 1
        o.enable_cpu_mem_arena = o.enable_mem_pattern = False   # half the memory, same speed
        o.add_session_config_entry("session.intra_op.allow_spinning", "0")
        return ort.InferenceSession(str(self.folder / name), o, providers=["CPUExecutionProvider"])

    def _vector(self, ids: list[int], picture: Any = None) -> np.ndarray:
        none = np.zeros((0, 512), np.float32)
        row = np.array([ids], np.int64)
        v = self.model.run(["sentence_embedding"], {
            "input_ids": row, "attention_mask": np.ones_like(row), "video_features": none, "audio_features": none,
            "image_features": none if picture is None else picture})[0][0]
        return v / np.linalg.norm(v)

    # The prefixes are the ones the model was trained with (its model card).
    def question(self, text: str) -> np.ndarray:
        return self._vector(self.tokenizer.encode(f"task: search result | query: {text}").ids)

    def passage(self, text: str, title: str = "") -> np.ndarray:
        return self._vector(self.tokenizer.encode(f"title: {title or 'none'} | text: {text}").ids)

    def picture(self, path: Path) -> np.ndarray:
        from PIL import Image, ImageOps

        with Image.open(path) as img:
            img.draft("RGB", (1024, 1024))   # a large JPEG is decoded small
            im = ImageOps.exif_transpose(img).convert("RGB")
        side = PATCH * 3   # the model joins 3 x 3 patches into one token
        scale = math.sqrt(PICTURE_TOKENS / (im.width * im.height)) * side
        # A long thin picture would otherwise pass the limit once its short side is raised to one token.
        w, h = (min(max(1, int(n * scale) // side), PICTURE_TOKENS) * side for n in im.size)
        a = np.asarray(im.resize((w, h), Image.Resampling.BICUBIC), np.float32) / 255
        down, across = h // PATCH, w // PATCH
        patches = a.reshape(down, PATCH, across, PATCH, 3).transpose(0, 2, 1, 3, 4).reshape(1, down * across, -1)
        places = np.stack(np.meshgrid(np.arange(across), np.arange(down)), -1).reshape(1, -1, 2).astype(np.int64)
        if self.eyes is None:
            self.eyes = self._load("vision_encoder_q4.onnx")
        seen = self.eyes.run(None, {"pixel_values": patches, "pixel_position_ids": places})[0]
        return self._vector([START, PICTURE_START, *[PICTURE] * len(seen), PICTURE_END, END], seen)

    def rest(self) -> None:
        self.eyes = None


def installed(models: Path) -> Path | None:
    """The model's folder, if every file is there."""
    folder = models / NAME
    return folder if all((folder / Path(f).name).is_file() for f in FILES) else None


def download(models: Path) -> None:
    import httpx

    folder = models / NAME
    folder.mkdir(parents=True, exist_ok=True)
    for f in FILES:
        target = folder / Path(f).name
        if target.is_file():
            continue
        print(f"downloading {target.name} ...", flush=True)
        part = target.with_name(target.name + ".part")
        with httpx.stream("GET", REPO + f, follow_redirects=True, timeout=60) as r, part.open("wb") as out:
            r.raise_for_status()
            for chunk in r.iter_bytes():
                out.write(chunk)
        part.replace(target)   # only a whole file gets the name `installed` looks for
    print(f"ready in {folder}; restart Atlas to use it")


if __name__ == "__main__":
    from agent.config import dirs
    from agent.config.settings import load_settings

    download(dirs.models_dir(load_settings(dirs.ROOT / "settings.json")))


__all__ = ["Embedder", "download", "installed"]
