# -*- coding: utf-8 -*-
"""创作空间的实时硬件读数条（2026-12-04，宇凯：「运算时看不到显卡功率/显存/核心」）。"""
from __future__ import annotations

from ui import hardware_panel as hw


def _stats(**over):
    base = {"gpu": 46, "vram_used_gb": 12.3, "vram_total_gb": 32.0, "gpu_temp": 71,
            "gpu_power_w": 248, "gpu_power_limit_w": 250, "gpu_clock_mhz": 1400,
            "cpu": 12, "ram_used_gb": 40.2, "ram_total_gb": 128.0,
            "gpu_model": "Tesla V100"}
    base.update(over)
    return base


def test_render_shows_power_vram_clock_util():
    html = hw.render(_stats())
    for expected in ("46%", "12.3 / 32.0 GB", "71°C", "248 / 250 W", "1400 MHz", "12%"):
        assert expected in html, expected
    assert "hw-busy" in html          # 有负载 → 高亮


def test_idle_has_no_busy_class():
    html = hw.render(_stats(gpu=0, vram_used_gb=0.2))
    assert "hw-busy" not in html


def test_missing_values_render_as_dash_not_zero():
    html = hw.render({})
    assert "0%" not in html and "0.0 GB" not in html
    assert html.count("—") >= 5


def test_tick_survives_monitor_failure(monkeypatch):
    import backend.monitor as monitor

    def boom():
        raise RuntimeError("nvidia-smi 挂了")

    monkeypatch.setattr(monitor, "get_stats", boom)
    html = hw.tick()
    assert "监控" in html and "不可用" in html


def test_tick_uses_monitor(monkeypatch):
    import backend.monitor as monitor
    monkeypatch.setattr(monitor, "get_stats", lambda: _stats(gpu=88))
    assert "88%" in hw.tick()
