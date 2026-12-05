# -*- coding: utf-8 -*-
"""Agent 通道（M1）：注册表 / 分层约束 / 统一 dispatch（2026-12-05）。

验收要点：
  · 注册表之外的动作一律 404（不能直接调深层函数）；
  · 当前阶段不可见的按钮 → 403（与 UI 完全一致）；
  · 二级菜单没展开 → MenuClosed / 409；
  · 参数不合 schema → InvalidArgs / 422；
  · 每次调用都落 logs/agent-ops.jsonl（人/Agent 共用）。
"""
from __future__ import annotations

import json

import pytest

import importlib

from backend import agent_ui
from backend.agent_ui.registry import InvalidArgs, MenuClosed, UnknownAction

D = importlib.import_module("backend.agent_ui.dispatch")


class FakeConv:
    def __init__(self):
        self.calls = []

    def _do_generate_images(self, state):
        self.calls.append("image")
        state["candidates"] = ["cand.jpg"]
        state["selected"] = "cand.jpg"
        return {"ok": True}

    def _do_generate_3d(self, state):
        self.calls.append("3d")
        state["glb_path"] = "model.glb"
        return {"ok": True}

    def _do_export_stl(self, state):
        self.calls.append("stl")
        state["stl_path"] = "model.stl"
        return {"ok": True}


@pytest.fixture()
def state():
    return {"folder": "proj", "phase": "confirm", "conversation": []}


@pytest.fixture()
def wired(monkeypatch, tmp_path, state):
    conv = FakeConv()
    monkeypatch.setattr(D, "LOG_PATH", tmp_path / "agent-ops.jsonl")
    D.register_context(lambda: (conv, state))
    D._OPEN_MENUS.clear()
    return conv, state, tmp_path


def test_registry_exposes_actions(wired):
    ids = set(agent_ui.list_actions())
    assert {"chat.set_requirement", "actions.generate_image", "actions.build_3d",
            "actions.export_stl", "settings.set_quality"} <= ids


def test_unknown_action_is_rejected(wired):
    with pytest.raises(UnknownAction):
        agent_ui.dispatch("system.eval", {})


def test_hidden_button_is_rejected(wired):
    conv, state, _ = wired
    state["phase"] = "empty"          # 空项目时 stl 不可见
    with pytest.raises(PermissionError):
        agent_ui.dispatch("actions.export_stl", {})


def test_menu_must_be_opened_first(wired):
    with pytest.raises(MenuClosed) as exc:
        agent_ui.dispatch("library.list", {})
    assert exc.value.need == ["library"]
    agent_ui.open_menu("library")
    try:
        agent_ui.dispatch("library.list", {})
    finally:
        agent_ui.close_menu("library")


def test_bad_enum_is_invalid_args(wired):
    with pytest.raises(InvalidArgs):
        agent_ui.dispatch("settings.set_quality", {"quality": "超高"})


def test_generate_flow_updates_state_and_logs(wired):
    conv, state, tmp = wired
    out = agent_ui.dispatch("chat.set_requirement", {"text": "一只猫"})
    assert out["output"]["phase"] == "confirm"
    agent_ui.dispatch("actions.generate_image", {})
    agent_ui.dispatch("actions.build_3d", {})
    agent_ui.dispatch("actions.export_stl", {})
    assert conv.calls == ["image", "3d", "stl"]
    assert state["stl_path"] == "model.stl"
    lines = (tmp / "agent-ops.jsonl").read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 4
    last = json.loads(lines[-1])
    assert last["actor"] == "agent" and last["result"] == "ok"
    assert last["action"] == "actions.export_stl"


def test_state_snapshot_mirrors_ui_visibility(wired):
    conv, state, _ = wired
    snap = agent_ui.state_snapshot()
    assert snap["project"]["phase"] == "confirm"
    assert "gen" in snap["buttons_visible"]      # 与 _buttons_for_phase 一致
    assert snap["regions"]["actions"]["actions"][0]["visible"] in (True, False)
    assert snap["data"]["quality"] == ""


def test_actor_is_recorded(wired):
    conv, state, tmp = wired
    agent_ui.dispatch("settings.set_quality", {"quality": "快速"}, actor="human")
    entry = json.loads((tmp / "agent-ops.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert entry["actor"] == "human" and entry["args"]["quality"] == "快速"
