# -*- coding: utf-8 -*-
"""各阶段的可用操作（2026-12-04：把"死路"堵上）。

只锁**能力**，不锁具体集合：按钮策略 codex 还在演进（例如把生成按钮常驻），
但"到了某一步还能不能回去操作"是硬需求：
  * 3D 完成后能换图 / 改图 / 重新建模；
  * 导出 STL 后同样能回退；
  * 出图后能"再来一版"。
"""
from __future__ import annotations

from ui.pure import _buttons_for_phase


def _vis(phase, state=None):
    return set(k for k, v in _buttons_for_phase(phase, state or {}).items() if v.get("visible"))


def test_selecting_offers_regenerate_and_model():
    assert {"gen", "model"} <= _vis("selecting", {"candidates": ["a.png"]})


def test_model_done_can_still_change_image_or_rebuild():
    vis = _vis("3d", {"candidates": ["a.png"], "glb_path": "m.glb"})
    assert {"gen", "model", "stl"} <= vis
    assert "edit" in vis or "refine" in vis


def test_stl_phase_is_not_a_dead_end():
    vis = _vis("stl", {"glb_path": "m.glb", "stl_path": "m.stl"})
    assert {"gen", "model", "stl"} <= vis


def test_generating_without_images_always_offers_retry():
    assert "gen" in _vis("generating", {})


def test_stl_export_only_when_a_model_exists():
    assert "stl" not in _vis("confirm", {})
    assert "stl" in _vis("3d", {"glb_path": "m.glb"})


def test_requirement_phase_offers_generate():
    assert "gen" in _vis("confirm")
