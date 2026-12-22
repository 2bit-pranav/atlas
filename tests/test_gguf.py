"""What a model can do, from its GGUF headers (agent/model/gguf.py)."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from agent.model.gguf import GGUFError, capabilities, header


def _s(text: str) -> bytes:
    data = text.encode()
    return struct.pack("<Q", len(data)) + data


def _gguf(path: Path, kv: dict[str, object]) -> Path:
    body = b""
    for key, value in kv.items():
        body += _s(key)
        if isinstance(value, bool):
            body += struct.pack("<I?", 7, value)
        elif isinstance(value, int):
            body += struct.pack("<IQ", 10, value)
        elif isinstance(value, list):                 # a string array, like a vocabulary
            body += struct.pack("<IIQ", 9, 8, len(value)) + b"".join(_s(v) for v in value)
        else:
            body += struct.pack("<I", 8) + _s(str(value))
    path.write_bytes(b"GGUF" + struct.pack("<IQQ", 3, 0, len(kv)) + body)
    return path


def test_reads_what_the_model_and_its_projector_can_do(tmp_path: Path) -> None:
    model = _gguf(tmp_path / "m.gguf", {"general.architecture": "gemma4", "gemma4.context_length": 131072,
                                        "tokenizer.ggml.tokens": ["a", "b"],
                                        "tokenizer.chat_template": "{% if enable_thinking %}...{% endif %}"})
    proj = _gguf(tmp_path / "mmproj.gguf", {"clip.has_vision_encoder": True, "clip.has_audio_encoder": False})
    assert capabilities(model, proj) == {"vision": True, "audio": False, "thinking": True, "context": 131072}
    assert capabilities(model, None)["vision"] is False


def test_no_template_is_unknown_and_a_plain_one_is_no(tmp_path: Path) -> None:
    assert capabilities(_gguf(tmp_path / "a.gguf", {"general.architecture": "x"}), None)["thinking"] is None
    plain = _gguf(tmp_path / "b.gguf", {"tokenizer.chat_template": "{{ messages }}"})
    assert capabilities(plain, None)["thinking"] is False


def test_a_hostile_header_is_refused_not_read(tmp_path: Path) -> None:
    bad = tmp_path / "bad.gguf"
    bad.write_bytes(b"GGUF" + struct.pack("<IQQ", 3, 0, 1) + struct.pack("<Q", 1 << 40))  # a 1 TB key
    with pytest.raises(GGUFError):
        header(bad)
    assert capabilities(bad, None) == {"vision": None, "audio": None, "thinking": None, "context": None}
    (tmp_path / "not.gguf").write_bytes(b"PK\x03\x04")
    with pytest.raises(GGUFError):
        header(tmp_path / "not.gguf")


def test_the_context_is_capped_at_the_setting_and_left_to_llama_cpp_to_fit(tmp_path: Path) -> None:
    from agent.cli.launcher.services import context_args

    model = _gguf(tmp_path / "q.gguf", {"general.architecture": "qwen35", "qwen35.context_length": 262144})
    args = context_args(model, 32768)
    assert "-c" not in args            # given -c, llama.cpp never shrinks it and the rest spills to shared memory
    assert args[args.index("--override-kv") + 1] == "qwen35.context_length=int:32768"
    assert args[args.index("--yarn-orig-ctx") + 1] == "262144"
    # More than the model was trained on, or no header: exactly as asked.
    assert context_args(_gguf(tmp_path / "s.gguf", {"general.architecture": "x", "x.context_length": 4096}),
                        32768) == ["-c", "32768"]
    assert context_args(tmp_path / "missing.gguf", 16384) == ["-c", "16384"]


def test_images_go_to_the_cpu_when_the_projector_does_not_fit(tmp_path: Path) -> None:
    from agent.cli.launcher.services import build_llamacpp_args, out_of_gpu_memory
    from agent.config.settings import Settings

    folder = tmp_path / "qwen"
    folder.mkdir()
    _gguf(folder / "Qwen.gguf", {"general.architecture": "qwen35", "qwen35.context_length": 262144})
    _gguf(folder / "mmproj-F16.gguf", {"clip.has_vision_encoder": True})
    s = Settings.model_validate({"model": {"dir": str(tmp_path), "name": "qwen"}})
    on_gpu, on_cpu = build_llamacpp_args(s), build_llamacpp_args(s, projector_on_gpu=False)
    assert "--mmproj" in on_gpu and "--no-mmproj-offload" not in on_gpu
    assert "--no-mmproj-offload" in on_cpu
    assert on_gpu[on_gpu.index("-ctk") + 1] == on_gpu[on_gpu.index("-ctv") + 1] == "q8_0"
    s.model.flash_attention = False
    assert "-ctv" not in build_llamacpp_args(s)       # llama.cpp refuses 8-bit values without it
    # What llama.cpp b13360 printed when Qwen3.5-4B's projector did not fit (2026-12-18).
    assert out_of_gpu_memory(["ggml_vulkan: Device memory allocation of size 672405504 failed.",
                              "ggml_vulkan: vk::Device::allocateMemory: ErrorOutOfDeviceMemory"])
    assert not out_of_gpu_memory(["load_model: loading model 'q.gguf'", "error: invalid argument: -fitt"])
