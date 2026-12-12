# -*- coding: utf-8 -*-
from backend import agent_memory


def test_fact_is_stored_and_retrieved(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_memory, "DB", tmp_path / "mem.sqlite")
    agent_memory.remember("颜色", "用户喜欢磨砂黑")
    block = agent_memory.context_block("我喜欢什么颜色", "p1")
    assert "磨砂黑" in block
