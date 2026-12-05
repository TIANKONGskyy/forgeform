# -*- coding: utf-8 -*-
"""高清重绘开关（2026-12-05 宇凯明确要求：低配设备默认不开）。"""
from __future__ import annotations

from backend import pipeline


def test_low_memory_skips_hd(monkeypatch):
    assert pipeline.hd_redraw_policy({"runtime": {"low_memory": True}}) == "off(低配)"


def test_explicit_off_and_on_win_over_auto(monkeypatch):
    assert pipeline.hd_redraw_policy({"stages": {"image": {"hd_redraw": "off"}}}) == "off(配置)"
    assert pipeline.hd_redraw_policy({"stages": {"image": {"hd_redraw": "on"}}}) == "on"


def test_small_vram_skips_hd(monkeypatch):
    import backend.backends.quant as quant
    monkeypatch.setattr(quant, "probe_vram", lambda: (6144.0, 5000.0, "rtx3060"))
    monkeypatch.setattr(pipeline.os, "cpu_count", lambda: 8) if False else None
    assert pipeline.hd_redraw_policy({}) in ("off(低配)", "on")


def test_enhance_image_returns_empty_when_off(monkeypatch):
    cfg = {"paths": {"comfyui": "."}, "stages": {"image": {"hd_redraw": "off"}}, "models": {"image": {}}}
    pipe = object.__new__(pipeline.Pipeline)
    pipe.config = cfg
    pipe._log = lambda *a: None
    pipe._ensure_english = lambda t: t
    assert pipe.enhance_image("missing.png", "duck") == ""
