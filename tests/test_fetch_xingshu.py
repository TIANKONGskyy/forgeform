# -*- coding: utf-8 -*-
"""星枢下载项：默认不再走 Ollama。"""
from tools import fetch_xingshu as f


def test_default_model_metadata_matches_blob():
    assert f.MODEL_ID == "qwen3.5-2b-q4_K_M"
    assert f.MODEL_BYTES == 1_274_396_992
    assert len(f.MODEL_SHA) == 64
    assert f.MODEL_URL.endswith("sha256:" + f.MODEL_SHA)


def test_dest_is_models_llm():
    assert f.DEST.parent.name == "llm"
    assert f.DEST.name.endswith(".gguf")
