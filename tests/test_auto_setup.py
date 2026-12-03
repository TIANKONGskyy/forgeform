# -*- coding: utf-8 -*-
"""`tools/auto_setup.py`：一条命令装齐（自动选方案 → 装 → 写配置 → 复检）。

为什么值得测
------------
这条路径要在**用户什么都没装**的机器上跑，参数选错就是几十 GB 白下。
所以这里用一个假 Studio 把四个决策点锁住：
  1. 自动选"适配这台机器"的方案（6 GB 走 starter/direct，不装 ComfyUI）；
  2. 不擅自覆盖方案自带的对话模型（按整机显存挑会在 32 GB 卡上选 27B）；
  3. 上次装到一半 → 续装，不从头下；
  4. 失败/暂停 → 退出码 2 且告诉用户再跑一次就能续。
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools import auto_setup


class _Plan:
    def __init__(self, key, name="方案", mode="direct", fits=True, downloads=None,
                 desc="说明", reason=""):
        self.key = key
        self.name = name
        self.desc = desc
        self.backend_mode = mode
        self.fits = fits
        self.reason = reason
        self.downloads = downloads or []


def _dl(kind, plugin, size=5.0, dest="", repo=""):
    return SimpleNamespace(kind=kind, plugin_id=plugin, size_gb=size,
                           dest=dest, repo=repo or plugin, note="")


class FakeStudio:
    def __init__(self, plans, default="", hardware=None, session=None,
                 final_status="done", keep_session=False):
        self.plans = plans
        self.snapshot = {"default": default,
                         "hardware": hardware or {"gpu_name": "Fake GPU", "vram_gb": 6,
                                                  "ram_gb": 16, "disk_free_gb": 120}}
        self._session = session
        self._final_status = final_status
        self._keep_session = keep_session
        self.installed = []
        self.resumed = 0
        self.scanned = []
        self.logs = ["准备开始", "下载中"]
        self.job = {"status": "idle", "logs": self.logs, "percent": 0.0}
        self.paused = 0

    # 与真实 Studio 对齐的接口
    def scan(self, model_root=""):
        self.scanned.append(model_root)

    def status(self):
        return {"job": dict(self.job), "snapshot": self.snapshot,
                "install_session": self._session,
                "ready": False, "runtime_ready": False}

    def install(self, key, llm=""):
        self.installed.append((key, llm))
        self.job.update(status=self._final_status,
                        logs=self.logs + ([] if self._final_status == "done"
                                          else ["下载失败：连接被重置"]),
                        percent=100.0)
        if not self._keep_session:
            self._session = None

    def resume_install(self):
        self.resumed += 1
        self.job.update(status=self._final_status, logs=self.logs, percent=100.0)
        if not self._keep_session:
            self._session = None

    def pause(self):
        self.paused += 1


@pytest.fixture
def patch_common(monkeypatch):
    monkeypatch.setattr(auto_setup, "_ensure_config", lambda: None)
    monkeypatch.setattr(auto_setup, "_run_doctor", lambda: 0)
    monkeypatch.setattr(auto_setup.time, "sleep", lambda _s: None)
    # 这台开发机本身就有出图/建模能力；测试要测"空机器"的决策
    monkeypatch.setattr(auto_setup, "already_ready", lambda: (False, {}))


def _use(monkeypatch, studio):
    monkeypatch.setattr(auto_setup, "make_studio", lambda: studio)
    return studio


def test_dry_run_prints_plan_and_does_not_install(monkeypatch, capsys, patch_common):
    plans = {"starter": _Plan("starter", downloads=[_dl("image", "sd15", 5.3),
                                                    _dl("mesh", "hunyuan_mini", 4.0)])}
    studio = _use(monkeypatch, FakeStudio(plans, default="starter"))
    assert auto_setup.main(["--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "starter" in out and "sd15" in out and "9.3 GB" in out
    assert studio.installed == []
    assert studio.scanned == [""]


def test_falls_back_to_first_fitting_plan(monkeypatch, capsys, patch_common):
    plans = {"reuse": _Plan("reuse", fits=False, reason="缺少节点"),
             "starter": _Plan("starter")}
    studio = _use(monkeypatch, FakeStudio(plans, default="reuse"))
    assert auto_setup.main([]) == 0
    assert studio.installed and studio.installed[0][0] == "starter"


def test_no_fitting_plan_exits_3(monkeypatch, capsys, patch_common):
    plans = {"cpu-only": _Plan("cpu-only", fits=False, reason="diffusers 要 CUDA")}
    _use(monkeypatch, FakeStudio(plans, default="cpu-only"))
    assert auto_setup.main([]) == 3
    assert "没有能装齐的方案" in capsys.readouterr().out


def test_does_not_override_plan_llm_by_default(monkeypatch, capsys, patch_common):
    plans = {"starter": _Plan("starter", downloads=[_dl("llm", "chat", 2.0,
                                                        repo="qwen3.5:2b-q4_K_M")])}
    studio = _use(monkeypatch, FakeStudio(plans, default="starter"))
    assert auto_setup.main([]) == 0
    assert studio.installed == [("starter", "")]          # 不传 llm，用方案自带的
    assert "qwen3.5:2b-q4_K_M" in capsys.readouterr().out


def test_explicit_unfit_llm_is_rejected_not_installed(monkeypatch, capsys, patch_common):
    plans = {"starter": _Plan("starter")}
    studio = _use(monkeypatch, FakeStudio(plans, default="starter"))
    assert auto_setup.main(["--llm", "qwen3.5:27b-q4_K_M"]) == 0
    assert studio.installed == [("starter", "")]
    assert "不适合这台机器" in capsys.readouterr().out


def test_resumes_paused_session_instead_of_restarting(monkeypatch, capsys, patch_common):
    plans = {"starter": _Plan("starter")}
    session = {"version": 1, "key": "starter", "llm": "", "model_root": "", "state": "paused"}
    studio = _use(monkeypatch, FakeStudio(plans, default="starter", session=session))
    assert auto_setup.main([]) == 0
    assert studio.resumed == 1 and studio.installed == []


def test_restart_drops_session_then_installs(monkeypatch, tmp_path, capsys, patch_common):
    session = {"version": 1, "key": "starter", "llm": "", "model_root": "", "state": "paused"}
    studio = _use(monkeypatch, FakeStudio({"starter": _Plan("starter")},
                                          default="starter", session=session))
    monkeypatch.setattr(auto_setup, "ROOT", tmp_path)
    (tmp_path / "runtime").mkdir()
    (tmp_path / "runtime" / "install-session.json").write_text(json.dumps(session), encoding="utf-8")
    assert auto_setup.main(["--restart"]) == 0
    assert studio.resumed == 0 and studio.installed == [("starter", "")]
    assert not (tmp_path / "runtime" / "install-session.json").exists()


def test_failure_returns_2_and_says_resume(monkeypatch, capsys, patch_common):
    plans = {"starter": _Plan("starter")}
    studio = _use(monkeypatch, FakeStudio(plans, default="starter",
                                          final_status="failed", keep_session=True))
    assert auto_setup.main([]) == 2
    out = capsys.readouterr().out
    assert "没装完" in out and "auto_setup.py" in out
    assert "下载失败" in out            # 失败原因要带出来


def test_skips_when_machine_already_works(monkeypatch, capsys, patch_common):
    """已经有出图+建模的机器：不许再下一遍、不许改配置。"""
    monkeypatch.setattr(auto_setup, "already_ready", lambda: (True, {"mesh": True, "image": True}))
    studio = _use(monkeypatch, FakeStudio({"standard": _Plan("standard")}, default="standard"))
    assert auto_setup.main([]) == 0
    assert studio.installed == []
    assert "都已经能用了" in capsys.readouterr().out


def test_force_installs_even_when_ready(monkeypatch, capsys, patch_common):
    monkeypatch.setattr(auto_setup, "already_ready", lambda: (True, {"mesh": True, "image": True}))
    studio = _use(monkeypatch, FakeStudio({"standard": _Plan("standard")}, default="standard"))
    assert auto_setup.main(["--force"]) == 0
    assert studio.installed == [("standard", "")]


def test_hardware_summary_and_big_disk_warning(monkeypatch, capsys, patch_common):
    plans = {"starter": _Plan("starter", downloads=[_dl("image", "sd15", 40.0)])}
    hw = {"gpu_name": "RTX 3060 Laptop GPU", "vram_gb": 6, "ram_gb": 16,
          "disk_free_gb": 30}
    _use(monkeypatch, FakeStudio(plans, default="starter", hardware=hw))
    assert auto_setup.main(["--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "RTX 3060 Laptop GPU" in out
    assert "磁盘余量偏紧" in out
