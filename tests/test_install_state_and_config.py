# -*- coding: utf-8 -*-
"""安装收尾的两个坑（2026-12-04 笔记本现场）。

1. **装完 config 没切对话模型**：`minimal` 方案里带 `llm` 下载，但 config_patch 不写
   `models.llm.default_model`，装完还是 `qwen3.8:latest`（那台机器没有）= 提示词扩写
   一路 404；`agent.provider` 也可能残留示例配置的 `strata`（V100 专用 8091）。
2. **install-session 永远停在 running**：装到一半关窗口/崩溃不会清文件，
   auto_setup 明明成功，报告里还写 running，看起来像卡死。
"""
from __future__ import annotations

import json
import os
import time
from types import SimpleNamespace

import pytest

from backend.backends.recommend import Download
from backend.studio import Studio


def _app(tmp_path):
    (tmp_path / "VERSION").write_text("test", encoding="utf-8")
    (tmp_path / "config.example.json").write_text("{}", encoding="utf-8")
    app = Studio(tmp_path)
    app.plans = {"minimal": SimpleNamespace(
        key="minimal", name="最小", desc="", backend_mode="direct", fits=True, reason="ok",
        downloads=[Download("framework", "pydeps", "deps"),
                   Download("llm", "chat", "qwen3.5:2b-q4_K_M", size_gb=2.0),
                   Download("image", "sd15", "sd15", dest=str(tmp_path / "m" / "sd15"), size_gb=5.3)],
        config_patch={"backend": {"mode": "direct"},
                      "stages": {"image": {"default_model": "sd15"},
                                 "3d": {"default_model": "hunyuan_mini"}},
                      "models": {"image": {"sd15": {"path": "x"}}}},
        llm_options=[], quant_hints=[])}
    app.snapshot = {"hardware": {"vram_gb": 6, "ram_gb": 16, "disk_free_gb": 40}}
    app.log = lambda *a, **k: None
    return app


def _patch_install_edge(monkeypatch, app):
    """把真正干活的三步换成空操作，只验流程与配置落盘。"""
    monkeypatch.setattr(app, "runtime_install", lambda: None)
    monkeypatch.setattr(app, "_install_prerequisites", lambda items: None)
    monkeypatch.setattr(app, "_install_chat", lambda items: None)
    monkeypatch.setattr(app, "_download_models", lambda items: None)
    monkeypatch.setattr(app, "command", lambda argv: None)
    monkeypatch.setattr("backend.studio.subprocess.run",
                        lambda *a, **k: SimpleNamespace(returncode=0, stdout=""))


def _wait(app, seconds: float = 15.0) -> str:
    """install() 在后台线程跑，等它结束。"""
    deadline = time.time() + seconds
    while time.time() < deadline:
        status = app.job.get("status")
        if status in ("done", "failed", "paused", "cancelled"):
            return status
        time.sleep(0.05)
    return str(app.job.get("status"))


def test_install_writes_llm_default_and_provider(tmp_path, monkeypatch):
    app = _app(tmp_path)
    _patch_install_edge(monkeypatch, app)
    # 真实入口：HTTP 路由走 start_job(kind='install', install_intent=...)，install() 是 worker
    app.start_job("安装方案", lambda: app.install("minimal"), kind="install",
                  install_intent=("minimal", ""))
    assert _wait(app) == "done", app.job["logs"]
    cfg = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    assert cfg["models"]["llm"]["default_model"] == "qwen3.5:2b-q4_K_M"
    assert cfg["models"]["llm"]["fallback_model"] == "qwen3.5:2b-q4_K_M"
    assert cfg["models"]["llm"]["think"] is False
    assert cfg["agent"]["provider"] == "ollama"
    assert cfg["stages"]["image"]["default_model"] == "sd15"
    # 装完不留恢复记录
    assert not (tmp_path / "runtime" / "install-session.json").exists()


def test_session_marked_interrupted_when_owner_is_gone(tmp_path):
    app = _app(tmp_path)
    path = tmp_path / "runtime" / "install-session.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"version": 1, "key": "minimal", "llm": "",
                                "model_root": str(tmp_path / "models"),
                                "state": "running", "pid": 999999,
                                "started_at": time.time()}), encoding="utf-8")
    assert app._read_install_session()["state"] == "interrupted"


def test_session_kept_running_while_owner_alive(tmp_path):
    app = _app(tmp_path)
    path = tmp_path / "runtime" / "install-session.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"version": 1, "key": "minimal", "llm": "",
                                "model_root": str(tmp_path / "models"),
                                "state": "running", "pid": os.getpid(),
                                "started_at": time.time()}), encoding="utf-8")
    assert app._read_install_session()["state"] == "running"


def test_old_session_without_pid_is_interrupted(tmp_path):
    app = _app(tmp_path)
    path = tmp_path / "runtime" / "install-session.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"version": 1, "key": "minimal", "llm": "",
                                "model_root": str(tmp_path / "models"),
                                "state": "running"}), encoding="utf-8")
    old = time.time() - 3 * 3600
    os.utime(path, (old, old))
    assert app._read_install_session()["state"] == "interrupted"


def test_stale_started_at_is_interrupted(tmp_path):
    app = _app(tmp_path)
    path = tmp_path / "runtime" / "install-session.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"version": 1, "key": "minimal", "llm": "",
                                "model_root": str(tmp_path / "models"),
                                "state": "running", "pid": os.getpid(),
                                "started_at": time.time() - 4 * 3600}), encoding="utf-8")
    assert app._read_install_session()["state"] == "interrupted"
