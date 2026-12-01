# -*- coding: utf-8 -*-
import json
import pathlib

import pytest


def _setup(tmp_path, monkeypatch):
    from backend import model_manager as mm

    comfy = tmp_path / "comfy"
    (comfy / "models" / "diffusion_models").mkdir(parents=True)
    (comfy / "models" / "diffusion_models" / "z_image_turbo_int8_convrot.safetensors").write_bytes(b"x" * 1024)
    hy = tmp_path / "hy3dgen"
    (hy / "hunyuan3d-2mini").mkdir(parents=True)
    (hy / "hunyuan3d-2mini" / "config.json").write_text("{}", encoding="utf-8")
    (hy / "hunyuan3d-2mini" / "weights.safetensors").write_bytes(b"weights")
    cfg = {
        "paths": {"comfyui": str(comfy)},
        "models": {
            "image": {"z_image": {"name": "Z", "checkpoint": "z_image_turbo_int8_convrot.safetensors"},
                       "flux": {"name": "F"}},
            "3d": {"hunyuan_mini": {"name": "Mini", "path": str(hy / "hunyuan3d-2mini")}},
            "active": {},
        },
    }
    (tmp_path / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
    monkeypatch.setattr(mm, "ROOT", tmp_path)
    monkeypatch.setattr(mm, "COMFY", comfy)
    monkeypatch.setattr(mm, "HY3DGEN", hy)
    return mm


def test_list_models_marks_installed(tmp_path, monkeypatch):
    mm = _setup(tmp_path, monkeypatch)
    rows = {r["key"]: r for r in mm.list_models()}
    assert rows["z_image"]["installed"] is True
    assert rows["flux"]["installed"] is False
    assert rows["hunyuan_mini"]["installed"] is True


def test_switch_writes_config(tmp_path, monkeypatch):
    mm = _setup(tmp_path, monkeypatch)
    mm.switch("image", "z_image")
    assert mm.active("image") == "z_image"
    assert json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))["stages"]["image"]["default_model"] == "z_image"
    with pytest.raises(KeyError):
        mm.switch("image", "不存在")


def test_delete_removes_only_its_files(tmp_path, monkeypatch):
    mm = _setup(tmp_path, monkeypatch)
    cfg_before = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    r = mm.delete("image", "z_image")
    assert r["ok"] is True and r["freed_gb"] >= 0
    rows = {x["key"]: x for x in mm.list_models()}
    assert rows["z_image"]["installed"] is False
    # 配置里的其它模型没被动
    cfg_after = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    assert set(cfg_after["models"]["image"]) == set(cfg_before["models"]["image"])


def test_delete_3d_removes_dir(tmp_path, monkeypatch):
    mm = _setup(tmp_path, monkeypatch)
    r = mm.delete("3d", "hunyuan_mini")
    assert r["ok"] is True
    assert not (tmp_path / "hy3dgen" / "hunyuan3d-2mini").exists()


def test_usage_reports(tmp_path, monkeypatch):
    mm = _setup(tmp_path, monkeypatch)
    from collections import namedtuple
    disk = namedtuple("disk", "total used free")
    monkeypatch.setattr(mm.shutil, "disk_usage", lambda _: disk(100 * 1024**3, 80 * 1024**3, 20 * 1024**3))
    u = mm.usage()
    assert u["total"] >= 2 and u["installed"] >= 1 and u["free_gb"] == 20

def test_weight_files_uses_checkpoint_field(tmp_path, monkeypatch):
    """配置里自带 checkpoint（用户自己的模型）也要能被列出/删除。"""
    from backend import model_manager as mm
    import json

    comfy = tmp_path / "comfy"
    (comfy / "models" / "diffusion_models").mkdir(parents=True)
    f = comfy / "models" / "diffusion_models" / "my_own.safetensors"
    f.write_bytes(b"x" * 512)
    cfg = {"paths": {"comfyui": str(comfy)},
           "models": {"image": {"mine": {"name": "我的模型", "checkpoint": "my_own.safetensors"}}}}
    (tmp_path / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
    monkeypatch.setattr(mm, "ROOT", tmp_path)
    monkeypatch.setattr(mm, "COMFY", comfy)

    rows = {r["key"]: r for r in mm.list_models()}
    assert rows["mine"]["installed"] is True
    r = mm.delete("image", "mine")
    assert r["ok"] is True
    assert not f.exists()


def test_partial_files_not_counted_as_installed(tmp_path, monkeypatch):
    """只有 .part / .incomplete 时不能算已装（子 agent 实测：半成品被当成品）。"""
    from backend import model_manager as mm
    import json

    comfy = tmp_path / "comfy"
    (comfy / "models" / "diffusion_models").mkdir(parents=True)
    (comfy / "models" / "diffusion_models" / "z.safetensors.part").write_bytes(b"x" * 1024)
    cfg = {"paths": {"comfyui": str(comfy)},
           "models": {"image": {"z_image": {"name": "Z", "checkpoint": "z.safetensors"}}}}
    (tmp_path / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
    monkeypatch.setattr(mm, "ROOT", tmp_path)
    monkeypatch.setattr(mm, "COMFY", comfy)

    rows = {r["key"]: r for r in mm.list_models()}
    assert rows["z_image"]["installed"] is False
    assert rows["z_image"]["incomplete"] is True
    # 切到没装好的模型要报错，而不是静默写配置
    try:
        mm.switch("image", "z_image")
        raise AssertionError("未装好的模型不应允许切换")
    except RuntimeError:
        pass


def test_delete_rejects_shared_weight(tmp_path, monkeypatch):
    mm = _setup(tmp_path, monkeypatch)
    path = tmp_path / "config.json"
    cfg = json.loads(path.read_text(encoding="utf-8"))
    cfg["models"]["image"]["other"] = {"checkpoint": "z_image_turbo_int8_convrot.safetensors"}
    path.write_text(json.dumps(cfg), encoding="utf-8")
    result = mm.delete("image", "z_image")
    assert not result["ok"] and "共享" in result["error"]
    assert (mm.COMFY / "models/diffusion_models/z_image_turbo_int8_convrot.safetensors").is_file()


def test_checkpoint_path_traversal_is_not_recognized(tmp_path, monkeypatch):
    mm = _setup(tmp_path, monkeypatch)
    outside = tmp_path / "outside.safetensors"
    outside.write_bytes(b"data")
    cfg = {"models": {"image": {"bad": {"checkpoint": str(outside)}}}}
    assert mm._weight_files(cfg, "image", "bad") == []
    assert outside.is_file()


def test_switch_rejects_incomplete_directory(tmp_path, monkeypatch):
    mm = _setup(tmp_path, monkeypatch)
    (mm.HY3DGEN / "hunyuan3d-2mini" / "weights.incomplete").write_bytes(b"partial")
    with pytest.raises(RuntimeError, match="还没装好"):
        mm.switch("3d", "hunyuan_mini")
    assert mm.active("3d") == ""


def test_model_detection_uses_configured_comfy_path(tmp_path, monkeypatch):
    mm = _setup(tmp_path, monkeypatch)
    monkeypatch.delenv("FORGEFORM_COMFY_DIR", raising=False)
    monkeypatch.setattr(mm, "COMFY", tmp_path / "other-comfy")
    assert any(r["key"] == "z_image" and r["installed"] for r in mm.list_models())


def test_usable_prefers_selected_model(tmp_path, monkeypatch):
    mm = _setup(tmp_path, monkeypatch)
    other = mm.COMFY / "models/diffusion_models/other.safetensors"
    other.write_bytes(b"weights")
    path = tmp_path / "config.json"
    cfg = json.loads(path.read_text(encoding="utf-8"))
    cfg["models"]["image"]["flux"]["checkpoint"] = other.name
    path.write_text(json.dumps(cfg), encoding="utf-8")
    mm.switch("image", "flux")
    assert mm.usable("image") == "flux"


def test_delete_refuses_external_discovered_weights(tmp_path, monkeypatch):
    mm = _setup(tmp_path / "app", monkeypatch)
    external = tmp_path / "shared"
    weights = external / "models/diffusion_models/other.safetensors"
    weights.parent.mkdir(parents=True)
    weights.write_bytes(b"weights")
    path = mm.ROOT / "config.json"
    cfg = json.loads(path.read_text(encoding="utf-8"))
    cfg["paths"]["comfyui"] = str(external)
    cfg["models"]["image"]["flux"]["checkpoint"] = weights.name
    path.write_text(json.dumps(cfg), encoding="utf-8")
    monkeypatch.delenv("FORGEFORM_COMFY_DIR", raising=False)
    assert not mm.delete("image", "flux")["ok"]
    assert weights.is_file()


def test_directory_with_only_config_is_not_installed(tmp_path, monkeypatch):
    mm = _setup(tmp_path, monkeypatch)
    (mm.HY3DGEN / "hunyuan3d-2mini" / "weights.safetensors").unlink()
    row = next(r for r in mm.list_models() if r["key"] == "hunyuan_mini")
    assert not row["installed"]
    with pytest.raises(RuntimeError):
        mm.switch("3d", "hunyuan_mini")


def test_download_rejects_wrong_suite_before_starting_process(monkeypatch):
    from backend import model_ui
    import subprocess

    def forbidden(*args, **kwargs):
        pytest.fail("unsupported models must not launch another model's download")

    monkeypatch.setattr(subprocess, "run", forbidden)
    assert "暂无对应" in model_ui.do_download("· image/flux · Flux")


def test_unrelated_known_weight_does_not_make_configured_checkpoint_ready(tmp_path, monkeypatch):
    mm = _setup(tmp_path, monkeypatch)
    path = tmp_path / "config.json"
    cfg = json.loads(path.read_text(encoding="utf-8"))
    cfg["models"]["image"]["z_image"]["checkpoint"] = "missing.gguf"
    path.write_text(json.dumps(cfg), encoding="utf-8")
    row = next(r for r in mm.list_models() if r["key"] == "z_image")
    assert not row["installed"]
    assert not mm.delete("image", "z_image")["ok"]


def test_external_configured_3d_model_is_detected_but_not_deleted(tmp_path, monkeypatch):
    mm = _setup(tmp_path / "app", monkeypatch)
    external = tmp_path / "shared" / "my-model"
    external.mkdir(parents=True)
    (external / "model.safetensors").write_bytes(b"weight")
    path = mm.ROOT / "config.json"
    cfg = json.loads(path.read_text(encoding="utf-8"))
    cfg["models"]["3d"]["hunyuan_mini"]["path"] = str(external)
    path.write_text(json.dumps(cfg), encoding="utf-8")
    row = next(r for r in mm.list_models() if r["key"] == "hunyuan_mini")
    assert row["installed"]
    assert not mm.delete("3d", "hunyuan_mini")["ok"]
    assert (external / "model.safetensors").is_file()
