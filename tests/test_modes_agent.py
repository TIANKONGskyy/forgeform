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
    for mode in ("对话", "出图", "建模", "Agent"):
        assert f'"{mode}"' in layout
    assert "agent_mode_panel" in app and "on_agent_pro" in app
