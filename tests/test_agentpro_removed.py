"""Guard: standalone Agent Pro module/download removed; native tools stay built in."""
from __future__ import annotations

from pathlib import Path

from backend import agent, capability_catalog, local_tools
from backend.plan_schema import ACTION_NAMES

ROOT = Path(__file__).resolve().parent.parent


def test_standalone_agentpro_module_is_gone():
    for rel in ("backend/agent_pro.py", "tools/agentpro_web_templates.py",
                "docs/AGENTPRO-WEB.md", "docs/AGENTPRO-INTEGRATION.md"):
        assert not (ROOT / rel).exists(), rel
    assert not list((ROOT / "ui/perform").glob("**/*.exe"))


def test_no_agentpro_download_or_branding_in_product():
    for rel in ("app.py", "ui/layout.py", "backend/agent.py",
                "backend/local_tools.py", "backend/capability_catalog.py"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert "Agent Pro" not in text, rel
        assert "下载 Agent Pro" not in text, rel
        assert "agentpro_status" not in text, rel
    assert "local_status" in agent.TOOLS
    assert "local_status" in ACTION_NAMES
    assert "agentpro_status" not in ACTION_NAMES
    assert "本机增强" in (ROOT / "ui/layout.py").read_text(encoding="utf-8")


def test_local_tools_remain_built_in():
    status = local_tools.local_status()
    assert status["ok"] and "内置本机增强" in status["summary"]
    assert len(status["tools"]) == 19
    for name in ("pc_list", "pc_read", "pc_write", "web_fetch", "read_pdf",
                 "memory_add", "skill_list", "run_shell"):
        assert name in status["tools"]
    plan = agent.plan("本机增强现在能做什么", {})
    assert plan["actions"][0]["name"] == "local_status"
    # 老用户仍问 "Agent Pro ..." 时落到本机增强，不再查找已移除模块。
    assert agent.plan("Agent Pro 现在能做什么", {})["actions"][0]["name"] == "local_status"
    groups = {c["group"] for c in capability_catalog.CAPABILITIES}
    assert "Agent Pro" not in groups and "本机增强" in groups
