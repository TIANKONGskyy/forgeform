# -*- coding: utf-8 -*-
"""各阶段的可用操作（2026-12-04：把"死路"堵上）。

审计发现的真实问题：
  * 3D 完成后按钮全被藏掉 —— 想换一版 / 改图 / 重新建模都没有入口，只能新建作品；
  * 导出 STL 后同理，只剩一张文件卡片；
  * 出图后「生成图片」被藏起来 —— 想再来一版只能重新描述需求。
"""
from __future__ import annotations

from ui.pure import _buttons_for_phase


def _vis(phase, state=None):
    return [k for k, v in _buttons_for_phase(phase, state or {}).items() if v.get("visible")]


def test_empty_has_no_buttons():
    assert _vis("empty") == []


def test_requirement_phase_offers_generate_first():
    assert _vis("confirm") == ["refine", "gen"]


def test_selecting_offers_regenerate_and_model():
    assert set(_vis("selecting", {"candidates": ["a.png"]})) == {"gen", "edit", "model"}


def test_model_done_can_still_change_image_or_rebuild():
    vis = _vis("3d", {"candidates": ["a.png"], "glb_path": "m.glb"})
    assert {"gen", "edit", "model", "stl"}.issubset(set(vis))


def test_stl_phase_is_not_a_dead_end():
    vis = _vis("stl", {"glb_path": "m.glb", "stl_path": "m.stl"})
    assert {"gen", "edit", "model", "stl"}.issubset(set(vis))


def test_generating_without_images_offers_retry_not_new():
    vis = _vis("generating", {})
    assert "gen" in vis and "new" not in vis
