# -*- coding: utf-8 -*-
"""Guard the ComfyUI filename fallback (2026-12-07, continued from the other
agent's uncommitted work).

The other agent added _loader_options / _resolve_model_file / _qwen21_ref_available
to backend/comfy_client.py but left no tests behind. These lock the behaviour:
  * config name missing on this machine -> pick a file ComfyUI actually has
  * loader has nothing at all -> keep the original name (let ComfyUI explain)
  * name present -> unchanged
  * Qwen ref-image gate: missing weights -> False, offline -> True (conservative)
"""

import pytest

from backend.comfy_client import ComfyUIClient


def _client(options_by_loader: dict | None):
    c = ComfyUIClient.__new__(ComfyUIClient)          # 不跑 __init__（不需要 config）
    opts = options_by_loader or {}

    def _opts(loader, field):
        return list(opts.get((loader, field), []))

    c._loader_options = _opts
    return c


def test_missing_file_falls_back_to_available():
    c = _client({("UNETLoader", "unet_name"): ["other.safetensors"]})
    got = c._resolve_model_file("mine.gguf", "UNETLoader", "unet_name")
    assert got == "other.safetensors"


def test_present_file_is_kept():
    c = _client({("UNETLoader", "unet_name"): ["mine.gguf"]})
    assert c._resolve_model_file("mine.gguf", "UNETLoader", "unet_name") == "mine.gguf"


def test_no_options_keeps_original_name():
    c = _client({})
    assert c._resolve_model_file("mine.gguf", "UNETLoader", "unet_name") == "mine.gguf"


def test_pick_callback_is_used():
    c = _client({("CLIPLoader", "clip_name"): ["a.gguf", "b.gguf"]})
    got = c._resolve_model_file("x.gguf", "CLIPLoader", "clip_name",
                                pick=lambda opts: opts[-1])
    assert got == "b.gguf"


def test_pick_failure_does_not_raise():
    c = _client({("CLIPLoader", "clip_name"): ["a.gguf"]})

    def boom(opts):
        raise IndexError

    assert c._resolve_model_file("x.gguf", "CLIPLoader", "clip_name", pick=boom) == "a.gguf"


def test_qwen_gate_false_when_weights_missing():
    c = _client({("UNETLoader", "unet_name"): ["something_else.safetensors"]})
    params = {"model_config": {"checkpoint": "qwen.safetensors",
                               "clip_l": "qwen_clip.safetensors",
                               "vae": "qwen_vae.safetensors"}}
    assert c._qwen21_ref_available(params) is False


def test_qwen_gate_true_when_weights_present():
    c = _client({("UNETLoader", "unet_name"): ["qwen.safetensors"],
                 ("CLIPLoader", "clip_name"): ["qwen_clip.safetensors"],
                 ("VAELoader", "vae_name"): ["qwen_vae.safetensors"]})
    params = {"model_config": {"checkpoint": "qwen.safetensors",
                               "clip_l": "qwen_clip.safetensors",
                               "vae": "qwen_vae.safetensors"}}
    assert c._qwen21_ref_available(params) is True


def test_qwen_gate_conservative_when_offline():
    """一个加载器都问不到（ComfyUI 没起）→ 保持原行为，不能把参考图这条路切掉。"""
    c = _client({})
    params = {"model_config": {"checkpoint": "qwen.safetensors"}}
    assert c._qwen21_ref_available(params) is True


def test_qwen_gate_false_without_model_config():
    c = _client({("UNETLoader", "unet_name"): ["x.safetensors"]})
    assert c._qwen21_ref_available({}) is False
