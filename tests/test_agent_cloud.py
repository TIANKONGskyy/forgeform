# -*- coding: utf-8 -*-
import json

from backend import agent_cloud


def test_cloud_configure_and_local_switch(tmp_path, monkeypatch):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"agent": {"provider": "openai"}}), encoding="utf-8")
    monkeypatch.setattr(agent_cloud, "CONFIG", cfg)
    from backend import describer
    monkeypatch.setattr(describer, "reload_config", lambda: {})
    r = agent_cloud.configure("https://api.example.com/v1", "model-x")
    assert r["ok"] and r["provider"] == "remote"
    assert r["model"] == "model-x"
    data = json.loads(cfg.read_text(encoding="utf-8"))
    assert data["models"]["llm"]["remote"]["base_url"].endswith("/v1")
    r2 = agent_cloud.use_local("openai")
    assert r2["provider"] == "openai"
