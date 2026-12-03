# -*- coding: utf-8 -*-
"""自检的"现场崩点"回归（2026-12-03 笔记本日志）。

日志里两行看不懂的报错，背后都是自检：
    [bootstrap] ❌ ComfyUI: 启动异常(8188): [WinError 267] 目录名称无效。
    [bootstrap] ⚠️ GPU: invalid literal for int() with base 10: '74.16'
第一条：机器上根本没装 ComfyUI，旧代码照样 Popen(cwd=不存在的目录)；
第二条：那台机器的 nvidia-smi 温度字段是小数（74.16），int() 直接抛。
两者都不该出现 —— 前者应给"没装 + 怎么装"，后者应正常读出温度。
"""
from __future__ import annotations

import pytest

from backend import startup
import backend.backends.detect as detect


def _isolate_comfy(monkeypatch, tmp_path):
    """让 _comfy_layout 只看一个空目录，别把本机真装的 ComfyUI 认进来。"""
    monkeypatch.setattr(startup, "COMFY_DIR", tmp_path / "not-installed")
    monkeypatch.setattr(startup, "APP_DIR", tmp_path)
    monkeypatch.setattr(startup, "_COMFY_LAYOUT",
                        {"dir": None, "python": tmp_path / "python.exe", "checked": False})
    monkeypatch.setattr(detect, "guess_comfy_dir", lambda: "")


def test_int_field_accepts_decimals_and_na():
    assert startup._int_field("74.16") == 74
    assert startup._int_field(" 3072 ") == 3072
    assert startup._int_field(74) == 74
    assert startup._int_field("[N/A]") == 0
    assert startup._int_field("N/A") == 0
    assert startup._int_field("", 5) == 5
    assert startup._int_field(None, 5) == 5


def test_gpu_check_survives_decimal_temperature(monkeypatch):
    out = "NVIDIA GeForce RTX 3060 Laptop GPU, 74.16, 2508, 6144, [N/A]\n"
    monkeypatch.setattr(startup.subprocess, "check_output",
                        lambda *a, **k: out.encode())
    checker = startup.StartupChecker()
    checker._check_gpu()
    text = " | ".join(f"{r.name}:{r.message}" for r in checker.results)
    assert "74°C" in text
    assert "invalid literal" not in text
    assert "GPU:fail" not in text


def test_missing_comfy_dir_does_not_spawn(monkeypatch, tmp_path):
    _isolate_comfy(monkeypatch, tmp_path)
    started = []
    monkeypatch.setattr(startup.subprocess, "Popen",
                        lambda *a, **k: started.append(a))
    checker = startup.StartupChecker()
    assert checker._start_comfyui() is False
    assert started == []
    assert any("未安装" in r.message for r in checker.results)


def test_check_comfyui_reports_not_installed_without_starting(monkeypatch, tmp_path):
    _isolate_comfy(monkeypatch, tmp_path)
    checker = startup.StartupChecker()
    monkeypatch.setattr(checker, "_comfy_online", lambda: False)
    monkeypatch.setattr(checker, "_start_comfyui",
                        lambda: pytest.fail("没装 ComfyUI 时不应该尝试启动"))
    checker._check_comfyui()
    assert any(r.name == "ComfyUI" and "未安装" in r.message
               for r in checker.results)


def test_models_check_skips_without_comfy(monkeypatch, tmp_path):
    _isolate_comfy(monkeypatch, tmp_path)
    checker = startup.StartupChecker()
    checker._check_models()
    assert any("跳过" in r.message for r in checker.results)


def test_models_check_reads_from_resolved_comfy_dir(monkeypatch, tmp_path):
    comfy = tmp_path / "ComfyUI-custom"
    (comfy / "models" / "vae").mkdir(parents=True)
    (comfy / "main.py").write_text("# fake", encoding="utf-8")
    (comfy / "models" / "vae" / "ae.safetensors").write_bytes(b"x")

    monkeypatch.setattr(startup, "COMFY_DIR", comfy)
    monkeypatch.setattr(startup, "APP_DIR", tmp_path)
    monkeypatch.setattr(startup, "_COMFY_LAYOUT",
                        {"dir": None, "python": tmp_path / "python.exe", "checked": False})
    monkeypatch.setattr(detect, "guess_comfy_dir", lambda: "")
    checker = startup.StartupChecker()
    checker._check_models()
    msg = " ".join(r.message for r in checker.results)
    # 8 个关键权重里只放了 VAE → 1/8，且不该把已放的算成"缺少"
    assert "1/8" in msg
    assert "FLUX VAE" not in msg


# ── 温度看门狗：读不出/读成小数时不能白等 60s（现场日志的"超过 90°C"是假的）──
from types import SimpleNamespace


def _stub_pipe(logs):
    return SimpleNamespace(_log=logs.append)


def test_gpu_cool_guard_does_not_wait_on_decimal_temperature(monkeypatch):
    from backend import pipeline as P
    monkeypatch.setattr("subprocess.check_output", lambda *a, **k: b"74.16\n")
    slept, logs = [], []
    monkeypatch.setattr(P.time, "sleep", lambda s: slept.append(s))
    P.Pipeline._wait_gpu_cool(_stub_pipe(logs), target_temp=90, max_wait=60)
    assert slept == []
    assert logs == []


def test_gpu_cool_guard_waits_when_genuinely_hot(monkeypatch):
    from backend import pipeline as P
    temps = [b"95.2\n", b"88.0\n"]
    monkeypatch.setattr("subprocess.check_output",
                        lambda *a, **k: temps.pop(0) if temps else b"80\n")
    slept, logs = [], []
    monkeypatch.setattr(P.time, "sleep", lambda s: slept.append(s))
    P.Pipeline._wait_gpu_cool(_stub_pipe(logs), target_temp=90, max_wait=60)
    assert slept == [10]
    assert any("已降温" in m for m in logs)


def test_gpu_cool_guard_skips_without_nvidia_smi(monkeypatch):
    from backend import pipeline as P

    def boom(*a, **k):
        raise FileNotFoundError("nvidia-smi")

    monkeypatch.setattr("subprocess.check_output", boom)
    slept, logs = [], []
    monkeypatch.setattr(P.time, "sleep", lambda s: slept.append(s))
    P.Pipeline._wait_gpu_cool(_stub_pipe(logs), target_temp=90, max_wait=60)
    assert slept == [] and logs == []


def test_nvparse_handles_real_world_fields():
    from backend.nvparse import to_int
    assert to_int("74.16") == 74
    assert to_int("6144") == 6144
    assert to_int("[N/A]") is None
    assert to_int("") is None
    assert to_int(None, 0) == 0

