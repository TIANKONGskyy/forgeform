# -*- coding: utf-8 -*-
from pathlib import Path

from backend import firstrun


def test_comfy_checkpoint_detects_sdxl(tmp_path):
    ckpt = tmp_path / "models" / "checkpoints" / "sd_xl_base_1.0.safetensors"
    ckpt.parent.mkdir(parents=True)
    ckpt.write_bytes(b"x")
    assert firstrun._comfy_checkpoint({"comfyui": str(tmp_path)}, "sdxl") == ckpt.name
    assert firstrun._comfy_checkpoint({"comfyui": str(tmp_path)}, "sd15") == ""


def test_hunyuan21_local_mesh_is_ready(tmp_path):
    root = tmp_path / "hy21"
    for sub, vae in (("hunyuan3d-dit-v2-0", "hunyuan3d-vae-v2-0"),):
        (root / sub).mkdir(parents=True)
        (root / sub / "config.yaml").write_text("x", encoding="utf-8")
        (root / sub / "model.fp16.safetensors").write_bytes(b"x")
        (root / vae).mkdir(parents=True)
        (root / vae / "config.yaml").write_text("x", encoding="utf-8")
        (root / vae / "model.fp16.safetensors").write_bytes(b"x")
    cfg = {"models": {"3d": {"hunyuan21": {"path": str(root),
                                          "subfolder": "hunyuan3d-dit-v2-0"}}}}
    ok, how = firstrun._model_ready("mesh", "hunyuan21", cfg, {"hy3dgen": True})
    assert ok and "hunyuan21" in how


def test_image_only_button_is_wired():
    src = (Path(__file__).resolve().parent.parent / "app.py").read_text(encoding="utf-8")
    assert "btn_image_only.click" in src
    assert "cancel_autopilot(last[0], \"只出图\")" in src
