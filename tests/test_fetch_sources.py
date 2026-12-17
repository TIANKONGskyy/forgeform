"""Model download sources: ModelScope mapping, per-file split, linked ETag."""
from __future__ import annotations

from tools import fetch_model


def test_modelscope_repo_mapping():
    assert fetch_model.MS_REPOS["tencent/Hunyuan3D-2mini"] == "AI-ModelScope/Hunyuan3D-2mini"
    assert fetch_model.MS_REPOS["black-forest-labs/FLUX.2-klein-base-4B"] == "black-forest-labs/FLUX.2-klein-base-4B"
    url = fetch_model._source_url("ms:AI-ModelScope/Hunyuan3D-2mini", "tencent/Hunyuan3D-2mini", "abc123", "hunyuan3d-vae-v2-mini/model.fp16.safetensors")
    assert url == "https://modelscope.cn/models/AI-ModelScope/Hunyuan3D-2mini/resolve/master/hunyuan3d-vae-v2-mini/model.fp16.safetensors"
    hf = fetch_model._source_url("https://huggingface.co", "tencent/Hunyuan3D-2mini", "abc123", "x.bin")
    assert hf == "https://huggingface.co/tencent/Hunyuan3D-2mini/resolve/abc123/x.bin"


def test_gitee_third_mirror_mapping():
    assert fetch_model.GITEE_REPOS["tencent/Hunyuan3D-2mini"] == "hf-models/Hunyuan3D-2mini"
    # FLUX.2 的 Gitee 镜像实测过慢，不映射（避免自动分流误选）。
    assert "black-forest-labs/FLUX.2-klein-base-4B" not in fetch_model.GITEE_REPOS
    url = fetch_model._source_url("gt:hf-models/Hunyuan3D-2mini", "tencent/Hunyuan3D-2mini", "abc", "hunyuan3d-vae-v2-mini/model.fp16.safetensors")
    assert url == "https://gitee.com/hf-models/Hunyuan3D-2mini/raw/main/hunyuan3d-vae-v2-mini/model.fp16.safetensors"


def test_identity_uses_linked_etag(monkeypatch):
    class Resp:
        headers = {"X-Linked-Etag": "deadbeef", "Content-Length": "0"}
        def __enter__(self): return self
        def __exit__(self, *a): pass

    monkeypatch.setattr(fetch_model, "_route_open", lambda *a, **k: Resp())
    assert fetch_model._identity("https://cdn.test/file") == (0, "deadbeef")
