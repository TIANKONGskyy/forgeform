# -*- coding: utf-8 -*-
"""provider=openai（紫枢 / 任意 OpenAI 兼容服务）的路由。"""
import backend.agent as agent
import backend.describer as describer


def test_openai_cfg_uses_agent_fields(monkeypatch):
    monkeypatch.setattr(describer, "_agent_cfg_light", lambda: {
        "provider": "openai",
        "openai_url": "http://127.0.0.1:8090/v1",
        "openai_model": "qwen3.5:2b-q4_K_M",
    })
    rc = describer._remote_cfg()
    assert rc["base_url"] == "http://127.0.0.1:8090/v1"
    assert rc["model"] == "qwen3.5:2b-q4_K_M"


def test_openai_call_uses_remote_route(monkeypatch):
    monkeypatch.setattr(describer, "_agent_cfg_light", lambda: {
        "provider": "openai", "openai_url": "http://127.0.0.1:8090/v1",
        "openai_model": "m",
    })
    seen = {}
    monkeypatch.setattr(describer, "_call_remote", lambda prompt, **kw: seen.setdefault("prompt", prompt) and "OK")
    assert describer._call_ollama("hello") == "OK"
    assert seen["prompt"] == "hello"


def test_openai_stream_uses_openai_route(monkeypatch):
    monkeypatch.setattr(agent, "_provider", lambda: "openai")

    def fake_stream(prompt, timeout, status, json_mode=True, json_schema=None):
        yield "你"
        yield "你好"

    monkeypatch.setattr(describer, "_stream_remote", fake_stream)
    chunks = list(agent._stream_model("hi", timeout=10))
    assert chunks[-1] == "你好"


def test_openai_provider_available_probes_models(monkeypatch):
    monkeypatch.setattr(agent, "_provider", lambda: "openai")
    monkeypatch.setattr(describer, "_agent_cfg_light", lambda: {
        "provider": "openai", "openai_url": "http://127.0.0.1:8090/v1",
        "openai_model": "m",
    })

    class R:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    import urllib.request
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: R())
    assert agent.provider_available() is True
