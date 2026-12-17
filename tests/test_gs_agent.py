"""Agent/chat tools for video -> 3D Gaussian."""
from __future__ import annotations

import json
from pathlib import Path

from backend import agent, capability_catalog, gs_tools, local_tools
from backend.gs_jobs import FILES
from backend.plan_schema import ACTION_NAMES


def test_tools_are_registered():
    assert {"gaussian_rebuild", "gaussian_list"} <= set(agent.TOOLS)
    assert {"gaussian_rebuild", "gaussian_list"} <= set(ACTION_NAMES)
    assert {"gaussian_rebuild", "gaussian_list"} <= set(gs_tools.TOOL_NAMES)
    groups = {c["group"] for c in capability_catalog.CAPABILITIES}
    assert "3D 高斯" in groups


def test_deterministic_routing():
    p = agent.plan(r"把 D:\ForgeForm-oss\outputs\gs-check\flowers.mp4 转成 3D 高斯，精细档，4 秒", {})
    a = p["actions"][0]
    assert a["name"] == "gaussian_rebuild"
    assert a["args"]["path"].endswith("flowers.mp4")
    assert a["args"]["quality"] == "fine" and a["args"]["duration"] == 4
    p = agent.plan("看看最近的高斯作品", {})
    assert p["actions"][0]["name"] == "gaussian_list"
    p = agent.plan(r"把 D:\videos\room.mp4 转成场景 3D 高斯，精细档", {})
    a = p["actions"][0]
    assert a["name"] == "gaussian_rebuild" and a["args"]["mode"] == "scene"
    assert a["args"]["duration"] == 20 and a["args"]["quality"] == "fine"
    # Existing local-enhancement routing must stay intact.
    assert agent.plan("本机增强现在能做什么", {})["actions"][0]["name"] == "local_status"
    # A bare mention lists results instead of guessing a video.
    assert agent.plan("3D 高斯", {})["actions"][0]["name"] == "gaussian_list"


def test_gaussian_list_reads_reports(tmp_path, monkeypatch):
    monkeypatch.setattr(gs_tools, "ROOT", tmp_path)
    d = tmp_path / "outputs" / "gaussian" / "20261217120000-abcdef1234"
    d.mkdir(parents=True)
    (d / "report.json").write_text(json.dumps({"points": 241936, "psnr": 20.8, "quality": "fine", "frames": 29}), encoding="utf-8")
    r = gs_tools.gaussian_list(5)
    assert r["ok"] and r["items"][0]["id"] == d.name
    assert "241936" in r["summary"] and "20.8" in r["summary"]
    assert "id=" + d.name in r["items"][0]["viewer"]


def test_gaussian_rebuild_validates_and_starts(tmp_path, monkeypatch):
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"0" * 100)
    monkeypatch.setattr(local_tools, "READ_ROOTS", [tmp_path])
    calls = {}

    class FakeJobs:
        def start(self, stream, count, start, duration, quality, mode="object"):
            calls.update(count=count, start=start, duration=duration, quality=quality, mode=mode)
            return {"id": "20261217120000-abcdef1234", "state": "running"}

    monkeypatch.setattr(gs_tools, "_jobs", lambda: FakeJobs())
    r = gs_tools.gaussian_rebuild(str(clip), 1, 4, "fast")
    assert r["ok"] and "abcdef1234" in r["summary"]
    assert calls == {"count": clip.stat().st_size, "start": 1.0, "duration": 4.0, "quality": "fast", "mode": "object"}
    assert not gs_tools.gaussian_rebuild(str(tmp_path / "missing.mp4"))["ok"]
    assert not gs_tools.gaussian_rebuild(str(clip), 0, 4, "ultra")["ok"]
    assert not gs_tools.gaussian_rebuild(str(clip), 0, 99, "fast")["ok"]
    assert not gs_tools.gaussian_rebuild(str(clip), 0, 4, "fast", "scene")["ok"]
    outside = tmp_path.parent / "outside.mp4"
    assert not gs_tools.gaussian_rebuild(str(outside))["ok"]
