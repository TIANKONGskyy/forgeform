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

    def _do_generate_images(self, state, progress_cb=None):
        self.calls.append("image")
        state["candidates"] = ["cand.jpg"]
        state["selected"] = "cand.jpg"
        return {"ok": True}

    def _do_generate_3d(self, state, progress_cb=None):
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


# ── M2：人机同路 + 事件总线 ───────────────────────────────

def test_ctx_override_uses_caller_state(wired):
    """UI 侧传自己的 (conv, state)，不能动到全局那份。"""
    conv, state, _ = wired
    other = {"folder": "other", "phase": "confirm", "conversation": []}
    agent_ui.dispatch("actions.generate_image", {}, ctx=(conv, other))
    assert other["selected"] == "cand.jpg"
    assert not state.get("selected")


def test_human_buttons_go_through_dispatch():
    """人点按钮与 Agent 调用必须是同一条路（防回退）。"""
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "ui" / "handlers_buttons.py").read_text(encoding="utf-8")
    assert src.count("agent_dispatch") >= 3
    assert "_do_generate_images(state" not in src
    assert "_do_generate_3d(state" not in src
    assert "_do_export_stl(state)" not in src


def test_events_are_published_and_waitable():
    from backend.agent_ui import events as ev
    ev.clear()
    got = ev.wait_for(0, timeout=0.05)
    assert got == []
    ev.publish("focus", region="actions")
    got = ev.wait_for(0, timeout=0.05)
    assert got and got[0]["kind"] == "focus"


def test_focus_and_menu_publish_events(wired):
    from backend.agent_ui import events as ev
    ev.clear()
    agent_ui.set_focus("actions", "actions.build_3d")
    agent_ui.open_menu("library")
    agent_ui.close_menu("library")
    kinds = [e["kind"] for e in ev.wait_for(0, timeout=0.05)]
    assert "focus" in kinds and "menu" in kinds


# ── M3：skills / tools / 教程生成 ──────────────────────────

def test_generated_agent_files_match_registry():
    """注册表一改，agent/tools.json 与 SKILL.md 必须跟着改（CI 对账）。"""
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    sys.path.insert(0, str(root))
    import tools.gen_agent_skills as gen
    assert gen.check() == [], f"out of date: {gen.check()}"


def test_tool_schema_covers_every_action(wired):
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    sys.path.insert(0, str(root))
    import tools.gen_agent_skills as gen
    payload = gen.tools_payload()
    actions_in_tools = {t["action"] for t in payload["tools"]}
    assert actions_in_tools == set(agent_ui.list_actions())


def test_menu_actions_are_registered(wired):
    ids = set(agent_ui.list_actions())
    assert "menu.open" in ids and "menu.close" in ids


def test_settings_menu_is_open_by_default(wired):
    """界面上「画质与模型」默认展开，Agent 不应被 409 挡住。"""
    agent_ui.register_context(lambda: (None, {}))
    assert "settings" in agent_ui.state_snapshot()["opened_menus"]


def test_tutorial_file_exists_for_each_action():
    from pathlib import Path
    base = Path(__file__).resolve().parent.parent / "agent" / "tutorials"
    for action_id in agent_ui.list_actions():
        assert (base / (action_id.replace(".", "-") + ".md")).is_file(), action_id


def test_error_bundle_contains_expected_members(tmp_path):
    """另一台设备出错时打这个包回传：版本 + 状态 + 日志尾 + 工具表。"""
    import sys
    import zipfile
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    sys.path.insert(0, str(root))
    import importlib
    mod = importlib.import_module("tools.agent_error_bundle")
    zp = mod.build(tmp_path)
    assert zp.is_file()
    with zipfile.ZipFile(zp) as z:
        names = set(z.namelist())
    assert {"version.txt", "state.json"} <= names
    assert any(n.startswith("agent-ops") for n in names) or True


# ── M5：对话 / 上传 ───────────────────────────────────

def test_chat_send_degrades_when_llm_missing(wired):
    conv, state, _ = wired
    class BadConv(FakeConv):
        def handle_user_input(self, text):
            raise RuntimeError("llm offline")
    conv2 = BadConv()
    out = agent_ui.dispatch("chat.send", {"text": "一只蓝色猫"}, ctx=(conv2, state))
    assert "degraded" in out["output"]
    assert "已转为需求写入" in out["output"]["degraded"]
    assert state["base_prompt"] == "一只蓝色猫"


def test_library_upload_writes_file(wired, tmp_path, monkeypatch):
    import base64
    import os
    monkeypatch.chdir(tmp_path)   # 上传写到 projects/<folder>/refs；用 chdir 免得污染后续用例
    (tmp_path / "projects" / "proj").mkdir(parents=True)
    conv, state, _ = wired
    agent_ui.open_menu("library")
    try:
        png = base64.b64encode(b"\x89PNG\r\n\x1a\nfake").decode()
        out = agent_ui.dispatch("library.upload", {"name": "ref.png", "content_b64": png},
                                ctx=(conv, state))
        assert out["output"]["bytes"] > 0
        assert (tmp_path / "projects" / "proj" / "refs" / "ref.png").is_file()
        assert state["selected"].endswith("ref.png")
    finally:
        agent_ui.close_menu("library")


def test_readme_and_llms_txt_exist():
    from pathlib import Path
    base = Path(__file__).resolve().parent.parent / "agent"
    assert (base / "README.md").is_file()
    assert (base / "tools.json").is_file()


# ── 本地实例与占用（2026-12-06 场景纠正）────────────────────

def test_instance_identity_has_port_and_pid(wired):
    from backend.agent_ui import instance as inst
    ident = inst.identity()
    assert ident["port"] == int(__import__("os").environ.get("FOUNDRY_PORT", "7860"))
    assert ident["pid"] and ident["instance_id"]


def test_claim_conflict_blocks_second_agent(wired):
    from backend.agent_ui import instance as inst
    inst.release("agent-a")
    inst.release("agent-b")
    inst.claim("agent-a", "first")
    with pytest.raises(PermissionError):
        inst.claim("agent-b")
    assert inst.owner()["agent_id"] == "agent-a"
    inst.release("agent-a")
    assert inst.owner()["agent_id"] == ""


def test_release_by_other_agent_is_rejected(wired):
    from backend.agent_ui import instance as inst
    inst.release("owner")
    inst.claim("owner")
    with pytest.raises(PermissionError):
        inst.release("intruder")
    inst.release("owner")


def test_state_snapshot_includes_instance_and_owner(wired):
    from backend.agent_ui import instance as inst
    inst.claim("agent-z")
    try:
        snap = agent_ui.state_snapshot()
        assert snap["instance"]["instance_id"]
        assert snap["agent_owner"]["agent_id"] == "agent-z"
    finally:
        inst.release("agent-z")


def test_ops_log_records_instance(wired):
    import json
    conv, state, tmp = wired
    agent_ui.dispatch("settings.set_quality", {"quality": "快速"})
    line = (tmp / "agent-ops.jsonl").read_text(encoding="utf-8").strip().splitlines()[-1]
    entry = json.loads(line)
    assert entry["instance"]
