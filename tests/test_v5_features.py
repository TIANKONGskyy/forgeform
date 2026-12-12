# -*- coding: utf-8 -*-
from pathlib import Path

from backend import firstrun


def test_comfy_checkpoint_detects_sdxl(tmp_path):
    ckpt = tmp_path / "models" / "checkpoints" / "sd_xl_base_1.0.safetensors"
    ckpt.parent.mkdir(parents=True)
    ckpt.write_bytes(b"x")
    assert firstrun._comfy_checkpoint({"comfyui": str(tmp_path)}, "sdxl") == ckpt.name
    assert firstrun._comfy_checkpoint({"comfyui": str(tmp_path)}, "sd15") == ""


def test_image_only_button_is_wired():
    src = (Path(__file__).resolve().parent.parent / "app.py").read_text(encoding="utf-8")
    assert "btn_image_only.click" in src
    assert "cancel_autopilot(last[0], \"只出图\")" in src
