# -*- coding: utf-8 -*-
import json

from backend import agent


def test_chat_reply_unwraps_json(monkeypatch):
    monkeypatch.setattr(agent, "_call_model", lambda *a, **k: json.dumps(
        {"user": "hi", "assistant": "你好"}, ensure_ascii=False))
    assert agent.chat_reply("hi", {"conversation": []}) == "你好"


def test_chat_reply_plain_text(monkeypatch):
    monkeypatch.setattr(agent, "_call_model", lambda *a, **k: "直接回答")
    assert agent.chat_reply("hi", {"conversation": []}) == "直接回答"


def test_four_modes_and_agent_panel_are_wired():
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    layout = (root / "ui" / "layout.py").read_text(encoding="utf-8")
    app = (root / "app.py").read_text(encoding="utf-8")
    # 顶部模式条已移除：Agent 内置在对话/工作流里。
    assert "workspace_mode" not in layout
    assert "agent_mode_panel" in layout
    assert 'initial["mode"] = "Agent"' in app
    assert "on_forgeform_tool" in app
    assert "on_local_tools_status" in app
    assert "下载 Agent Pro" not in layout
    assert "Agent Pro" not in layout
    assert "本机增强能力" in layout
