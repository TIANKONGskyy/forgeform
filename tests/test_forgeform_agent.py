# -*- coding: utf-8 -*-
"""Driving agent CLI: parsing, redaction and the install safety gate."""
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("forgeform_agent", ROOT / "tools" / "forgeform_agent.py")
agent = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(agent)


def test_status_shape():
    status = agent.status()
    assert status["ok"] is True
    assert status["version"]
    assert "app_7860" in status and "venv" in status


def test_secret_values_are_redacted_but_others_pass():
    assert agent._redact("cloud.key", "sk-xxx") == "***"
    assert agent._redact("runtime.agent_token", "abc") == "***"
    assert agent._redact("quality", "标准") == "标准"


def test_payload_picks_the_largest_json_value():
    text = 'log line\n{"version": "4.6.21"}\n{"version": "4.6.21", "update": {"latest": "4.6.22"}}\n'
    data = agent._payload(text)
    assert data["update"]["latest"] == "4.6.22"


def test_real_setup_requires_confirm(monkeypatch):
    called = []
    monkeypatch.setattr(agent, "run", lambda *a, **k: called.append(a) or {"ok": True})
    out = agent.setup(dry_run=False, confirm=False)
    assert out["ok"] is False and "confirm" in out["error"]
    assert called == []


def test_dry_run_setup_uses_dry_run_flag(monkeypatch):
    seen = []
    monkeypatch.setattr(agent, "run", lambda argv, timeout=300: seen.append(argv) or {"ok": True})
    agent.setup(dry_run=True)
    assert "--dry-run" in seen[-1]
