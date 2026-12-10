# -*- coding: utf-8 -*-
"""「说一句话，它只聊天、不出图」的回归测试（2026-12-08）。

线上现象（用户 2026-12-08 报）
------------------------------
在创作空间输入一个名词（「魔法书」）：
  · 对话模型有时只回一句反问，状态里什么都没记；
  · 有时直接排 `generate_3d`，但执行层因为"用户没明确说要生成"把这步挡回去，
    回复却写着「需求已记录。确认后点🧊生成建模」——状态里其实是空的
    （phase 还是 empty、base_prompt 没有）。用户再点「生成图片」当然出不来东西。

两条确定性规则（都不依赖模型听话）：
  1. `agent.guard_requirement_recorded`：短名词也要记进需求（问候/废话/提问/命令除外）；
     模型跳过记录直接排出图/建模时，同样补一条 set_requirement。
  2. `ConversationManager._execute_plan`：生成动作被"用户没明确要生成"挡回时，
     先把这句话记进需求，再告诉用户点哪个按钮 —— 不许说"需求已记录"却什么都没记。
"""
from __future__ import annotations

import backend.project_manager as pm
from backend import agent
from backend import conversation as C


def test_bare_noun_is_recorded_as_requirement():
    acts = agent.guard_requirement_recorded(
        {"phase": "empty"}, "魔法书", [{"name": "answer", "args": {}}])
    assert [a["name"] for a in acts] == ["set_requirement", "answer"]
    assert acts[0]["args"]["text"] == "魔法书"


def test_greeting_noise_and_question_are_not_recorded():
    for text in ("你好", "随便", "都行", "为什么不出图", "开始建模"):
        acts = agent.guard_requirement_recorded(
            {"phase": "empty"}, text, [{"name": "answer", "args": {}}])
        assert [a["name"] for a in acts] == ["answer"], f"{text!r} 不该被当成需求"


def test_jumped_generation_gets_requirement_recorded():
    """模型没记需求、直接排生成：也要补一条 set_requirement（否则状态是空的）。"""
    acts = agent.guard_requirement_recorded(
        {"phase": "empty"}, "魔法书", [{"name": "generate_3d", "args": {}}])
    assert [a["name"] for a in acts] == ["set_requirement", "generate_3d"]


def test_explicit_generate_command_is_left_alone():
    """用户真的说了"建模"时不能插一条 set_requirement 覆盖需求。"""
    acts = agent.guard_requirement_recorded(
        {"phase": "confirm"}, "就按这个开始建模", [{"name": "generate_3d", "args": {}}])
    assert [a["name"] for a in acts] == ["generate_3d"]


def _empty_manager(tmp_path, monkeypatch):
    monkeypatch.setattr(pm, "save_project", lambda st: None)
    m = C.ConversationManager.__new__(C.ConversationManager)
    m.current_project = {"folder": "t", "path": str(tmp_path), "phase": "empty",
                         "conversation": [], "candidates": [], "selected": "",
                         "selected_idx": -1, "glb_path": "", "stl_path": ""}
    m._append_conversation = lambda *a, **k: None
    return m


def test_blocked_generation_records_requirement_instead_of_lying(tmp_path, monkeypatch):
    """被挡回的 generate_3d 必须先把需求记进状态，回复才配得上"需求已记录"。"""
    m = _empty_manager(tmp_path, monkeypatch)
    res = m._execute_plan(
        {"understanding": [], "reply": "收到！我来帮你生成一个 3D 模型。",
         "actions": [{"name": "generate_3d", "args": {}}], "thinking": ""},
        "魔法书")
    st = res["project"]
    assert st.get("base_prompt"), "需求没有被记进状态"
    assert st.get("phase") == "confirm", "phase 还停在 empty，界面上不会出现生成按钮"
    assert "需求已记录" in res["reply"]


def test_answer_only_turn_leaves_empty_project_empty(tmp_path, monkeypatch):
    """纯问答不能让空项目凭空变成"有需求"（否则用户聊两句就被记成需求）。"""
    m = _empty_manager(tmp_path, monkeypatch)
    res = m._execute_plan(
        {"understanding": [], "reply": "你好，我是铸想。", "actions": [{"name": "answer", "args": {}}],
         "thinking": ""},
        "你好")
    assert not res["project"].get("base_prompt")
    assert res["project"].get("phase") == "empty"


def test_first_requirement_reply_tells_user_the_next_step(tmp_path, monkeypatch):
    """第一次记下需求时，回复里必须出现"点生成图片"——不能只留一句反问。"""
    m = _empty_manager(tmp_path, monkeypatch)
    res = m._execute_plan(
        {"understanding": [], "reply": "请问你要基于《魔法书》生成模型吗？",
         "actions": [{"name": "set_requirement", "args": {"text": "魔法书"}},
                     {"name": "answer", "args": {}}], "thinking": ""},
        "魔法书")
    assert "需求已记录" in res["reply"]
    assert "生成图片" in res["reply"]
