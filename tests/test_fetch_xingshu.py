# -*- coding: utf-8 -*-
"""星枢下载项：默认不再走 Ollama。"""
from tools import fetch_xingshu as f


def test_default_model_metadata_matches_blob():
    assert f.MODEL_ID == "qwen3.5-2b-q4_K_M"
    # 2026-12-18：Ollama registry（1.36MB/s）→ ModelScope unsloth Q4_K_M（34MB/s）
    assert f.MODEL_BYTES == 1_280_835_840
    assert len(f.MODEL_SHA) == 64
    assert f.MODEL_URL.endswith("Qwen3.5-2B-Q4_K_M.gguf")
    assert "modelscope.cn" in f.MODEL_URL
    assert any("hf-mirror.com" in u for u in f.FALLBACK_URLS)
    assert f.LEGACY_BYTES == 1_274_396_992 and f.LEGACY_URL.endswith("sha256:" + f.LEGACY_SHA)


def test_dest_is_models_llm():
    assert f.DEST.parent.name == "llm"
    assert f.DEST.name.endswith(".gguf")
