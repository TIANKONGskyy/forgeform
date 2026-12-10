# -*- coding: utf-8 -*-
"""参考图体检 + "建模必须手动" 的回归测试（2026-12-09）。

用户的规则：
  · 3D 前可以有检测，但**不许自动重出图**；
  · **取消自动建模**，必须手动点「生成建模」。
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

import backend.project_manager as pm
from backend import conversation as C
from backend.reference_qc import check_reference


def _clean(path):
    img = Image.new("RGB", (320, 320), "white")
    d = ImageDraw.Draw(img)
    d.ellipse([90, 120, 230, 200], fill=(40, 40, 40))
    img.save(path)
    return path


def _sheet(path):
    """像正交工程图：白底 + 画框 + 两条分栏线 + 两个主体。"""
    img = Image.new("RGB", (320, 320), "white")
    d = ImageDraw.Draw(img)
    d.rectangle([4, 4, 315, 315], outline=(20, 20, 20), width=4)
    d.line([4, 150, 315, 150], fill=(20, 20, 20), width=3)
    d.line([4, 230, 315, 230], fill=(20, 20, 20), width=3)
    d.ellipse([40, 40, 200, 110], fill=(30, 30, 30))
    d.ellipse([60, 170, 240, 220], fill=(30, 30, 30))
    img.save(path)
    return path


def test_clean_reference_passes(tmp_path):
    r = check_reference(_clean(tmp_path / "clean.png"))
    assert r["ok"] is True, r["warnings"]
    assert not r["severe"]


def test_drawing_sheet_is_rejected(tmp_path):
    r = check_reference(_sheet(tmp_path / "sheet.png"))
    assert r["ok"] is False
    assert any("边框" in s or "分栏" in s for s in r["severe"]), r


def test_3d_refuses_bad_reference_without_generating(tmp_path, monkeypatch):
    """硬伤图要在建模入口被挡下，且**不能自动重出图**。"""
    monkeypatch.setattr(pm, "save_project", lambda st: None)
    img = _sheet(tmp_path / "sheet.png")
    m = C.ConversationManager.__new__(C.ConversationManager)
    m.current_project = {"folder": "t", "path": str(tmp_path), "phase": "selecting",
                         "candidates": [img], "selected": img, "auto_params": {}}
    m._append_conversation = lambda *a, **k: None
    r = m._do_generate_3d(m.current_project)
    assert "不适合" in r["reply"]
    assert not (r["project"].get("glb_path") or ""), "不合格的图不该建模"
    assert not r["images"] or r["images"] == [img]


def test_autopilot_is_off_by_default():
    cfg_path = Path(__file__).resolve().parents[1] / "config.json"
    try:
        if json.loads(cfg_path.read_text(encoding="utf-8")).get("autopilot", {}).get("enabled"):
            pytest.skip("本机 config 开启了自动建模；默认值需用干净 config 验证")
    except (OSError, ValueError):
        pass
    m = C.ConversationManager.__new__(C.ConversationManager)
    assert m.autopilot_cfg()["enabled"] is False, "用户要求：建模必须手动点"
