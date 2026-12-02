# -*- coding: utf-8 -*-
"""结构化输出（JSON Schema 约束解码）的测试（2026-12-02）。"""
import json

import pytest

from backend import plan_schema as PS


def test_schema_shape():
    s = PS.PLAN_SCHEMA
    assert s["type"] == "object"
    assert set(s["required"]) == {"reply", "actions"}
    props = s["properties"]
    assert props["reply"]["type"] == "string"
    assert props["actions"]["type"] == "array"
    item = props["actions"]["items"]
    assert item["properties"]["name"]["enum"] == list(PS.ACTION_NAMES)


def test_schema_is_json_serializable():
    json.dumps(PS.PLAN_SCHEMA)          # 必须能直接发给推理端
    json.dumps(PS.schema_for())


def test_action_names_cover_executor_actions():
    """schema 里的动作名必须都真实存在（防止约束到不存在的动作）。"""
    from backend import agent
    src = agent.__file__
    text = open(src, encoding="utf-8").read()
    for name in PS.ACTION_NAMES:
        assert name in text, f"agent 里找不到动作 {name}"


def test_format_payload_prefers_schema():
    from backend import describer
    payload = describer._format_payload(True, PS.PLAN_SCHEMA)
    assert payload["format"] is PS.PLAN_SCHEMA
    # 没有 schema 时行为与以前一致
    assert describer._format_payload(True, None) == {"format": "json"}
    assert describer._format_payload(False, None) == {}


def test_response_format_variants():
    from backend import describer
    rf = describer._response_format(PS.PLAN_SCHEMA)
    assert rf["type"] == "json_schema"
    assert rf["json_schema"]["schema"] is PS.PLAN_SCHEMA
    assert describer._response_format(None) == {"type": "json_object"}


def test_agent_uses_schema_by_default(monkeypatch):
    from backend import agent
    monkeypatch.setattr(agent, "_agent_cfg", lambda: {})
    assert agent._use_schema() is True
    monkeypatch.setattr(agent, "_agent_cfg", lambda: {"structured_outputs": False})
    assert agent._use_schema() is False


def test_ollama_request_carries_schema(monkeypatch):
    """真的拦一次 HTTP 请求，确认 body 里带的是 schema 而不是 'json'。"""
    from backend import describer
    captured = {}

    class _Resp:
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
        def read(self):
            return json.dumps({"response": "{\"reply\":\"ok\",\"actions\":[]}"}).encode()

    def fake_urlopen(req, timeout=None):
        captured["body"] = json.loads(req.data.decode("utf-8"))
        return _Resp()

    import urllib.request as _ur
    monkeypatch.setattr(_ur, "urlopen", fake_urlopen)
    describer._generate_once("hi", "m", False, 16, 0.1, 5, 2048,
                             json_mode=True, json_schema=PS.PLAN_SCHEMA)
    assert isinstance(captured["body"].get("format"), dict)
    assert captured["body"]["format"]["type"] == "object"
