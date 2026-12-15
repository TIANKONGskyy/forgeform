# -*- coding: utf-8 -*-
from backend import agent, forgeform_ops, plan_schema


def test_forgeform_tools_are_exposed():
    for name in ("forgeform_status", "forgeform_outputs", "forgeform_doctor",
                 "forgeform_update", "forgeform_verify", "forgeform_config",
                 "forgeform_download"):
        assert name in agent.TOOLS
        assert name in plan_schema.ACTION_NAMES


def test_forgeform_status_and_outputs_read_local():
    st = forgeform_ops.status()
    assert st["ok"] is True and st["version"]
    out = forgeform_ops.outputs(limit=3)
    assert out["ok"] is True
    assert out["count"] <= 3
    # 读取接口只列本地路径，不执行文件。
    for item in out["items"]:
        assert "path" in item and "kind" in item
