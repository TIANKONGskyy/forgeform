# -*- coding: utf-8 -*-
"""ff-llm 服务层与 provider 适配的回归测试（2026-12-09）。

不起真模型（那要几秒 + 几百 MB），只锁"服务层的契约"：
  · 模型仓库 = models/llm/*.gguf，加/删模型只靠文件
  · 请求体默认关 thinking（否则 Qwen3.5 的 reasoning 会吃掉 agent 的 JSON）
  · provider=openai 在 agent 里等价于 strata（同一套 OpenAI 兼容链路）
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load_ff_llm():
    spec = importlib.util.spec_from_file_location("ff_llm", ROOT / "tools" / "ff_llm.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_models_are_scanned_from_directory(tmp_path, monkeypatch):
    mod = _load_ff_llm()
    (tmp_path / "a.gguf").write_bytes(b"x" * 16)
    (tmp_path / "b.gguf").write_bytes(b"y" * 16)
    (tmp_path / "ignore.bin").write_bytes(b"z")
    monkeypatch.setattr(mod, "MODELS_DIR", tmp_path)
    ids = [m["id"] for m in mod.models()]
    assert ids == ["a", "b"], ids


def test_unknown_model_is_rejected(tmp_path, monkeypatch):
    """显式指定不存在的模型必须报错，不能偷偷加载第一个（实测 /load 返回 200 的 bug）。"""
    mod = _load_ff_llm()
    (tmp_path / "only.gguf").write_bytes(b"x")
    monkeypatch.setattr(mod, "MODELS_DIR", tmp_path)
    assert mod._model_path("only").name == "only.gguf"
    with pytest.raises(RuntimeError, match="模型不存在"):
        mod._model_path("missing")


def test_prepare_turns_thinking_off_by_default():
    mod = _load_ff_llm()
    p = mod._prepare({"messages": [{"role": "user", "content": "hi"}]})
    assert p["chat_template_kwargs"]["enable_thinking"] is False
    # 调用方显式要 thinking 时不能覆盖
    p2 = mod._prepare({"chat_template_kwargs": {"enable_thinking": True}})
    assert p2["chat_template_kwargs"]["enable_thinking"] is True


def test_unload_without_model_is_noop(monkeypatch):
    mod = _load_ff_llm()
    monkeypatch.setattr(mod, "_state", {"proc": None, "model": "",
                                        "port": 8091, "last_used": 0.0,
                                        "started_at": 0.0, "requests": 0,
                                        "completion_tokens": 0, "prompt_tokens": 0})
    assert mod.unload() == {"ok": True, "unloaded": False}


def test_openai_provider_is_normalised_to_strata(monkeypatch):
    import backend.agent as A
    import backend.describer as D

    monkeypatch.setattr(D, "openai_available", lambda: True)
    monkeypatch.setattr(A, "_agent_cfg", lambda: {"provider": "openai"})
    assert A._provider() == "strata"
    monkeypatch.setattr(A, "_agent_cfg", lambda: {"provider": "ollama"})
    assert A._provider() == "ollama"


def test_openai_cfg_uses_its_own_url_and_model(monkeypatch):
    import backend.describer as D

    monkeypatch.setattr(D, "_agent_cfg_light", lambda: {
        "provider": "openai",
        "openai_url": "http://127.0.0.1:9999/v1",
        "openai_model": "some-gguf",
        "strata_url": "http://127.0.0.1:8091/v1",
    })
    assert D._is_openai_provider() is True
    assert D._strata_cfg() == ("http://127.0.0.1:9999/v1", "some-gguf")


def test_openai_without_engine_falls_back_to_ollama(monkeypatch):
    """默认 provider=openai 后，新装机器上可能还没有 llama.cpp / gguf。

    那时必须回退 Ollama，否则用户看到的是"对话一直连不上"。
    """
    import backend.agent as A
    import backend.describer as D

    monkeypatch.setattr(A, "_agent_cfg", lambda: {"provider": "openai"})
    monkeypatch.setattr(D, "openai_available", lambda: False)
    monkeypatch.setattr(A, "_FALLBACK_LOGGED", False, raising=False)
    assert A._provider() == "ollama"

    monkeypatch.setattr(D, "openai_available", lambda: True)
    assert A._provider() == "strata"


def test_routing_only_uses_openai_when_engine_ready(monkeypatch):
    """★ 2026-12-10 修的 P0：`_call_ollama` / `_stream_once` 原来只认 provider=="strata"，
    provider=openai 时流式和非流式都**悄悄退回 Ollama**（界面看不出差别，换内核其实没生效）。
    """
    import backend.describer as D

    monkeypatch.setattr(D, "_agent_cfg_light", lambda: {"provider": "openai"})
    monkeypatch.setattr(D, "openai_available", lambda: True)
    assert D._openai_route() is True
    monkeypatch.setattr(D, "openai_available", lambda: False)
    assert D._openai_route() is False

    monkeypatch.setattr(D, "_agent_cfg_light", lambda: {"provider": "ollama"})
    monkeypatch.setattr(D, "openai_available", lambda: True)
    assert D._openai_route() is False


def _fake_cli(monkeypatch, mod, listing: str):
    class _P:
        stdout = listing

    monkeypatch.setattr(mod.subprocess, "run", lambda *a, **k: _P())


def test_pick_device_prefers_discrete_gpu(monkeypatch, tmp_path):
    """核显排在 Vulkan0 时，默认会把层铺到核显上（实测 20 tok/s、nvidia-smi 不动）。

    `_pick_device` 必须挑出 NVIDIA/AMD 那块。
    """
    mod = _load_ff_llm()
    fake = tmp_path / "llama-vulkan"
    fake.mkdir()
    (fake / "llama-server.exe").write_bytes(b"")
    monkeypatch.setattr(mod, "BIN_CANDIDATES", [fake / "llama-server.exe"])
    monkeypatch.setattr(mod, "_DEVICE_CACHE", {"key": "", "dev": ""})
    monkeypatch.delenv("FF_LLM_DEVICE", raising=False)
    _fake_cli(monkeypatch, mod, "Available devices:\n"
              "  Vulkan0: Intel(R) UHD Graphics (8081 MiB, 7421 MiB free)\n"
              "  Vulkan1: NVIDIA GeForce RTX 3060 Laptop GPU (5994 MiB, 5226 MiB free)\n")
    assert mod._pick_device() == "Vulkan1"


def test_pick_device_env_override(monkeypatch):
    mod = _load_ff_llm()
    monkeypatch.setenv("FF_LLM_DEVICE", "Vulkan0")
    assert mod._pick_device() == "Vulkan0"
    monkeypatch.delenv("FF_LLM_DEVICE")
    # 纯 CPU 内核不传 device
    cpu = ROOT / "runtime" / "llama" / "llama-server.exe"
    monkeypatch.setattr(mod, "_bin", lambda: cpu)
    monkeypatch.setattr(mod, "_DEVICE_CACHE", {"key": "", "dev": ""})
    assert mod._pick_device() == ""
