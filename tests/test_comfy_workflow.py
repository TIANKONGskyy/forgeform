# -*- coding: utf-8 -*-
"""P1 ComfyUI 工作流 JSON：导出 / 规范化 / 运行（假客户端）。"""
from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from PIL import Image

from backend import comfy_workflow as cw
from backend import image_workshop as iw


def _png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (32, 32), (90, 120, 150)).save(buf, "PNG")
    return buf.getvalue()


def test_export_cutout_and_upscale():
    cut = cw.export_workflow("cutout")
    classes = {n["class_type"] for n in cut.values()}
    assert {"LoadImage", "LoadBackgroundRemovalModel", "RemoveBackground", "JoinImageWithAlpha", "SaveImage"} <= classes
    up = cw.export_workflow("upscale")
    classes = {n["class_type"] for n in up.values()}
    assert {"LoadImage", "UpscaleModelLoader", "ImageUpscaleWithModel", "SaveImage"} <= classes
    with pytest.raises(cw.WorkflowError):
        cw.export_workflow("nope")


def test_normalize_and_validate():
    wf = cw.export_workflow("cutout")
    assert cw.normalize_workflow({"prompt": wf}) == wf
    assert cw.normalize_workflow(json.dumps(wf)) == wf
    with pytest.raises(cw.WorkflowError):
        cw.normalize_workflow("{}")
    with pytest.raises(cw.WorkflowError):
        cw.normalize_workflow({"1": {"inputs": {}}})
    with pytest.raises(cw.WorkflowError):
        cw.normalize_workflow("not json")


class _Resp:
    status_code = 200
    content = _png_bytes()


class _FakeClient:
    def __init__(self):
        self.uploaded = []
        self.submitted = None
        self.config = {"models": {"image": {"z_image": {"checkpoint": "z.safetensors"}}}}

    def upload_image(self, path, stage="image"):
        self.uploaded.append(str(path))
        return "uploaded_src.png"

    def submit_workflow(self, payload, stage="image"):
        self.submitted = payload
        return "pid-test"

    def wait_for_completion(self, pid, timeout=300, thermal_guard=True):
        return {"outputs": {"9": {"images": [{"filename": "out.png"}]}}}

    def get_result_image(self, outputs, stage="image"):
        return "http://fake/out.png"

    def _build_zimage_workflow(self, params):
        return {"prompt": {
            "1": {"class_type": "CLIPTextEncode", "inputs": {"text": params["prompt"]}},
            "2": {"class_type": "KSampler", "inputs": {"seed": params["seed"], "steps": params["steps"]}},
            "3": {"class_type": "SaveImage", "inputs": {"images": ["1", 0]}},
        }}


def test_run_workflow_replaces_first_loadimage(tmp_path, monkeypatch):
    fake = _FakeClient()
    monkeypatch.setattr(iw, "_client", lambda pipe=None: fake)
    monkeypatch.setattr(cw.requests, "get", lambda url, timeout=90: _Resp())
    src = tmp_path / "in.png"
    Image.new("RGB", (32, 32), "red").save(src)
    wf = {"prompt": {
        "1": {"class_type": "LoadImage", "inputs": {"image": "orig.png"}},
        "2": {"class_type": "LoadImage", "inputs": {"image": "mask.png"}},
        "3": {"class_type": "SaveImage", "inputs": {"images": ["1", 0]}},
    }}
    out = tmp_path / "out.png"
    r = cw.run_workflow(wf, image_path=src, out_path=out, prefix="ff_test")
    assert Path(r["path"]).is_file() and r["elapsed"] >= 0
    assert r["nodes"] == 3 and r["replaced_load_image"] == "1"
    sub = fake.submitted["prompt"]
    assert sub["1"]["inputs"]["image"] == "uploaded_src.png"
    assert sub["2"]["inputs"]["image"] == "mask.png"  # 只换第一个
    assert sub["3"]["inputs"]["filename_prefix"] == "ff_test"
    assert fake.uploaded == [str(src)]


def test_run_workflow_errors(tmp_path, monkeypatch):
    fake = _FakeClient()
    monkeypatch.setattr(iw, "_client", lambda pipe=None: fake)
    monkeypatch.setattr(cw.requests, "get", lambda url, timeout=90: _Resp())
    src = tmp_path / "in.png"
    Image.new("RGB", (32, 32), "red").save(src)
    wf = {"1": {"class_type": "LoadImage", "inputs": {"image": "a.png"}},
          "2": {"class_type": "SaveImage", "inputs": {"images": ["1", 0]}}}
    with pytest.raises(cw.WorkflowError):
        cw.run_workflow(wf, out_path=tmp_path / "o.png")  # 缺输入图
    no_out = {"1": {"class_type": "CLIPTextEncode", "inputs": {"text": "x"}}}
    old = fake.get_result_image
    monkeypatch.setattr(fake, "get_result_image", lambda *a, **k: "")
    with pytest.raises(cw.WorkflowError):
        cw.run_workflow(no_out, out_path=tmp_path / "o.png")
    monkeypatch.setattr(fake, "get_result_image", old)


def test_export_image_and_save(tmp_path, monkeypatch):
    fake = _FakeClient()
    monkeypatch.setattr(iw, "_client", lambda pipe=None: fake)
    wf = cw.export_workflow("image", prompt="a test mug")
    assert any(n["inputs"].get("text") == "a test mug" for n in wf.values())
    r = cw.save_workflow("cutout", tmp_path, name="c.json")
    assert r["nodes"] >= 6 and Path(r["path"]).is_file()
    data = json.loads(Path(r["path"]).read_text(encoding="utf-8"))
    assert isinstance(data, dict) and all("class_type" in n for n in data.values())
    wf2 = tmp_path / "wf.json"
    wf2.write_text(json.dumps({"prompt": cw.export_workflow("cutout")}), encoding="utf-8")
    out = tmp_path / "run"
    r2 = cw.run_workflow_file(wf2, image_path=tmp_path / "missing.png", out_dir=out) if False else None
    with pytest.raises(cw.WorkflowError):
        cw.run_workflow_file(wf2, image_path=tmp_path / "missing.png", out_dir=out)
