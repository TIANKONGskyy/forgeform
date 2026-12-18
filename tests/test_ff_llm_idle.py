# -*- coding: utf-8 -*-
"""回归：星枢空闲卸载把正在生成的 llama-server 杀掉（2026-12-18 实测 502）。

现场：14:59:45 预热完成，15:00:22 用户发消息；ff_llm 的空闲循环只看 last_used，
而流式请求的 last_used 要等请求**结束**才更新 → 15 秒到点就把 llama-server 卸了，
正在生成的请求断掉、紧接着的「扩写+英译」拿到 HTTP 502 → 回退兜底模板。
现在请求进行中 busy>0，_idle_tick 不卸载。
"""
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def mod():
    spec = importlib.util.spec_from_file_location("ff_llm_idle_test", ROOT / "tools" / "ff_llm.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_idle_tick_does_not_unload_while_busy(mod, monkeypatch):
    calls = []
    monkeypatch.setattr(mod, "unload", lambda: calls.append(1) or {"ok": True})
    mod._state = {"proc": object(), "model": "m", "last_used": 0.0, "busy": 1}
    mod._idle_sec = 15.0
    assert mod._idle_tick(now=1000.0) is False
    assert calls == []


def test_idle_tick_unloads_when_really_idle(mod, monkeypatch):
    calls = []
    monkeypatch.setattr(mod, "unload", lambda: calls.append(1) or {"ok": True})
    mod._state = {"proc": object(), "model": "m", "last_used": 10.0, "busy": 0}
    mod._idle_sec = 15.0
    assert mod._idle_tick(now=100.0) is True
    assert calls == [1]


def test_state_has_busy_counter(mod):
    assert "busy" in mod._state
