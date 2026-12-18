# -*- coding: utf-8 -*-
"""拆件/打印检查接进「一键处理当前模型」+ 对话路由（P0-4 子集）单测。"""
from __future__ import annotations

from pathlib import Path

import trimesh

from backend import capability_router as router
from ui import handlers_capability as hc


def _box(path: Path, ext=(60.0, 40.0, 80.0)) -> str:
    m = trimesh.creation.box(extents=list(ext))
    m.apply_translation([0, 0, ext[2] / 2.0])
    m.export(path)
    return str(path)


def test_route_split_and_print_check(tmp_path):
    mesh = _box(tmp_path / "box.stl")
    st = {"stl_path": mesh}
    r = router.route("拆成两件并做打印检查", st)
    assert r and r["action"] == "split"
    assert r["params"]["parts"] == 2 and r["params"]["pins"] is True
    assert r["params"]["axis"] == "z"
    r3 = router.route("拆成三件", st)
    assert r3 and r3["action"] == "split" and r3["params"]["parts"] == 3
    rx = router.route("沿 x 轴拆成两件不要销，间隙 0.6", st)
    assert rx and rx["action"] == "split"
    assert rx["params"]["axis"] == "x" and rx["params"]["pins"] is False
    assert abs(rx["params"]["clearance"] - 0.6) < 1e-6
    pc = router.route("打印检查当前模型", st)
    assert pc and pc["action"] == "print_check"


def test_route_requires_mesh_and_ignores_new_subject(tmp_path):
    assert router.route("拆成两件", {}) is None
    assert router.route("打印检查当前模型", {}) is None
    mesh = _box(tmp_path / "box2.stl")
    assert router.route("做一个会走路的机器人", {"stl_path": mesh}) is None
    # 没有模型时其它动作仍照常
    r = router.route("给这个模型绑骨骼", {"stl_path": mesh})
    assert r and r["action"] == "rig"


def test_handler_split_run(tmp_path, monkeypatch):
    mesh = _box(tmp_path / "box3.stl")
    project = tmp_path / "proj"
    project.mkdir()
    captured = []

    class _Conv:
        @staticmethod
        def _append_conversation(state, role, content, ai_reply="", **kw):
            captured.append((role, content, ai_reply))

    class _D:
        conv = _Conv

        @staticmethod
        def _update_ui(state, ring=None):
            return tuple("" for _ in range(14))

    monkeypatch.setattr(hc.asset_store, "register", lambda *a, **k: {"id": "asset-test"})
    state = {"path": str(project), "folder": project.name}
    rows = list(hc.run({"action": "split", "input": mesh,
                        "params": {"parts": 2, "axis": "z", "pins": True, "clearance": 0.4},
                        "note": "2 件 · 沿 Z · 双销+3MF"}, state, _D))
    assert rows, "handler 应产出至少一行"
    final = rows[-1]
    assert len(final) == 16
    reply = "\n".join(x[2] for x in captured if x[0] == "assistant")
    assert "拆件完成" in reply and "ZIP" in reply
    assert "asset-test" in reply
    # 产物落在当前项目 parts/ 下
    zips = list((project / "parts").glob("**/split_*.zip"))
    assert zips and zips[0].is_file()
    assert (zips[0].parent / "assembly.3mf").is_file()


def test_handler_print_check_run(tmp_path):
    mesh = _box(tmp_path / "box4.stl")
    project = tmp_path / "proj2"
    project.mkdir()
    captured = []

    class _Conv:
        @staticmethod
        def _append_conversation(state, role, content, ai_reply="", **kw):
            captured.append((role, content, ai_reply))

    class _D:
        conv = _Conv

        @staticmethod
        def _update_ui(state, ring=None):
            return tuple("" for _ in range(14))

    state = {"path": str(project), "folder": project.name}
    rows = list(hc.run({"action": "print_check", "input": mesh, "params": {}, "note": "打印前检查"}, state, _D))
    assert rows and len(rows[-1]) == 16
    reply = "\n".join(x[2] for x in captured if x[0] == "assistant")
    assert "打印检查完成" in reply and "PASS" in reply
    checks = list((project / "parts").glob("print_check_*.json"))
    assert checks and checks[0].is_file()
