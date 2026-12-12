# -*- coding: utf-8 -*-
import json

from backend import agent_artifacts as A


def test_artifacts_generate(tmp_path, monkeypatch):
    monkeypatch.setattr(A, "OUT", tmp_path)
    p = A.make_pptx("演示", [{"title": "一", "bullets": ["a", "b"]}], "副标题")
    assert p["ok"] and p["path"].endswith(".pptx") and p["slides"] == 2
    d = A.make_docx("文档", [{"heading": "章", "paragraphs": ["正文"]}])
    assert d["ok"] and d["path"].endswith(".docx")
    x = A.make_xlsx("表格", [{"name": "S", "rows": [["a", "b"]]}])
    assert x["ok"] and x["path"].endswith(".xlsx")
    w = A.make_website("网站", "tag", [{"heading": "关于", "body": "内容"}])
    assert w["ok"] and "index.html" in w["path"]


def test_agent_api_artifact_mode(tmp_path, monkeypatch):
    from tools import agent_api
    monkeypatch.setattr(agent_api, "execute", lambda b: {"ok": True, "status": "done",
                                                         "output": {"reply": b["goal"]}})
    # schema is pure data
    assert "goal" in agent_api._INPUT_SCHEMA["required"]
    assert "output" in agent_api._OUTPUT_SCHEMA["properties"]
