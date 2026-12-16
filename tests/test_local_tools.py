"""Native local enhancements integrated into ForgeForm's Agent."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend import agent, local_tools as lt
from backend.plan_schema import ACTION_NAMES


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    read = tmp_path / "read"
    write = tmp_path / "outputs"
    read.mkdir()
    write.mkdir()
    monkeypatch.setattr(lt, "READ_ROOTS", [read])
    monkeypatch.setattr(lt, "WRITE_ROOTS", [write])
    monkeypatch.setattr(lt, "ROOT", tmp_path)
    return read, write


def test_tools_are_registered_in_agent_and_schema():
    for name in ("pc_list", "pc_read", "pc_write", "pc_patch", "pc_apps",
                 "pc_screenshot", "run_shell", "web_fetch", "web_search",
                 "read_docx", "read_pptx", "read_xlsx", "read_pdf",
                 "memory_add", "memory_search", "skill_list", "skill_read",
                 "local_status"):
        assert name in agent.TOOLS, name
        assert name in ACTION_NAMES, name


def test_pc_file_roundtrip_backup_patch_and_guard(sandbox):
    read, write = sandbox
    (read / "hello.txt").write_text("hello 世界", encoding="utf-8")
    assert lt.pc_list(str(read))["entries"][0]["name"] == "hello.txt"
    assert lt.pc_read(str(read / "hello.txt"))["text"] == "hello 世界"

    target = write / "note.txt"
    r = lt.pc_write(str(target), "第一版")
    assert r["ok"] and target.read_text(encoding="utf-8") == "第一版"
    assert not lt.dispatch("pc_write", {"path": str(target), "content": "没有 overwrite"})["ok"]
    r = lt.pc_write(str(target), "第二版", overwrite=True)
    assert r["ok"] and Path(r["backup"]).read_text(encoding="utf-8") == "第一版"
    r = lt.pc_patch(str(target), "第二", "第 2")
    assert r["ok"] and target.read_text(encoding="utf-8") == "第 2版"
    assert Path(r["backup"]).is_file()

    assert not lt.dispatch("pc_read", {"path": str(read / "missing.txt")})["ok"]
    (read / "config.json").write_text("{}", encoding="utf-8")
    assert not lt.dispatch("pc_read", {"path": str(read / "config.json")})["ok"]
    assert not lt.dispatch("pc_write", {"path": str(read / "outside.txt"), "content": "x"})["ok"]
    assert not lt.dispatch("pc_list", {"path": str(read.parent)})["ok"]


def test_shell_requires_opt_in_confirm_and_records_result(sandbox, monkeypatch):
    monkeypatch.setattr(lt, "shell_enabled", lambda: False)
    assert "未开启" in lt.run_shell("echo ok", confirm=True)["summary"]
    monkeypatch.setattr(lt, "shell_enabled", lambda: True)
    assert "confirm" in lt.run_shell("echo ok", confirm=False)["summary"]

    def run(*a, **kw):
        return SimpleNamespace(returncode=0, stdout="ok\n", stderr="")
    monkeypatch.setattr(lt.subprocess, "run", run)
    r = lt.run_shell("echo ok", confirm=True)
    assert r["ok"] and r["stdout"] == "ok\n"


def test_web_fetch_rejects_local_and_strips_html(monkeypatch):
    assert not lt.dispatch("web_fetch", {"url": "http://127.0.0.1:7860/"})["ok"]
    assert not lt.dispatch("web_fetch", {"url": "http://localhost/"})["ok"]
    monkeypatch.setattr(lt, "_public_url", lambda u: u)
    monkeypatch.setattr(lt, "_http_get", lambda u, timeout=12: (
        "<html><head><title>T</title><script>x()</script></head><body><p>正文</p></body></html>",
        "text/html; charset=utf-8"))
    r = lt.web_fetch("https://example.com")
    assert r["ok"] and r["title"] == "T" and "正文" in r["text"] and "x()" not in r["text"]


def test_web_search_parses_results(monkeypatch):
    raw = '<a class="result__a" href="https://example.com/a">标题</a>'
    monkeypatch.setattr(lt, "_http_get", lambda u, timeout=12: (raw, "text/html"))
    r = lt.web_search("测试")
    assert r["ok"] and r["results"][0]["title"] == "标题"


def test_web_search_parses_bing_and_decodes_redirect(monkeypatch):
    raw = ('<li class="b_algo" data-id iid=SERP.1><h2><a href="https://www.bing.com/ck/a?u=a1'
           'aHR0cHM6Ly9leGFtcGxlLmNvbS8&ntb=1">示例标题</a></h2><p>示例摘要</p></li>')
    monkeypatch.setattr(lt, "_http_get", lambda u, timeout=12: (raw, "text/html"))
    r = lt.web_search("测试", 3)
    assert r["ok"] and r["source"] == "bing"
    assert r["results"][0]["url"] == "https://example.com/"
    assert r["results"][0]["title"] == "示例标题" and r["results"][0]["snippet"] == "示例摘要"


def test_office_readers(sandbox):
    from docx import Document
    from pptx import Presentation
    from openpyxl import Workbook

    read, _ = sandbox
    d = Document()
    d.add_paragraph("Word 内容")
    d.save(read / "a.docx")
    assert "Word 内容" in lt.read_docx(str(read / "a.docx"))["text"]

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[5])
    slide.shapes.title.text = "PPT 标题"
    prs.save(read / "a.pptx")
    assert "PPT 标题" in lt.read_pptx(str(read / "a.pptx"))["text"]

    wb = Workbook()
    wb.active.append(["列1", "列2"])
    wb.save(read / "a.xlsx")
    assert "列1" in lt.read_xlsx(str(read / "a.xlsx"))["text"]


def test_memory_and_skills(monkeypatch, tmp_path):
    keys = []
    monkeypatch.setattr("backend.agent_memory.remember", lambda *a, **k: keys.append((a, k)))
    r = lt.memory_add("color", "磨砂黑")
    assert r["ok"] and keys
    monkeypatch.setattr("backend.agent_memory.context_block", lambda *a, **k: "记得：磨砂黑")
    assert "磨砂黑" in lt.memory_search("颜色")["text"]
    skills = [{"name": "forgeform", "description": "x", "version": "1", "path": str(tmp_path / "SKILL.md")}]
    (tmp_path / "SKILL.md").write_text("---\nname: forgeform\n---\n内容", encoding="utf-8")
    monkeypatch.setattr("backend.skills.list_skills", lambda: skills)
    assert lt.skill_list()["skills"][0]["name"] == "forgeform"
    assert "内容" in lt.skill_read("forgeform")["text"]


def test_status_and_dispatch_never_raise(sandbox, monkeypatch):
    monkeypatch.setattr(lt, "shell_enabled", lambda: False)
    r = lt.dispatch("local_status", {})
    assert r["ok"] and "内置本机增强" in r["summary"] and "19 个能力" in r["summary"]
    assert not lt.dispatch("nope", {})["ok"]
    assert not lt.dispatch("pc_read", {"path": ""})["ok"]


def test_deterministic_local_tools_routing(sandbox):
    from docx import Document
    read, _ = sandbox
    d = Document()
    d.add_paragraph("报告正文")
    doc = read / "报告.docx"
    d.save(doc)
    assert agent.plan("列一下桌面文件", {})["actions"][0]["name"] == "pc_list"
    assert agent.plan("截个屏", {})["actions"][0]["name"] == "pc_screenshot"
    p = agent.plan(f"读一下 {doc}", {})
    assert p["actions"][0]["name"] == "read_docx"
    assert p["actions"][0]["args"]["path"] == str(doc)
    assert agent.plan("本机增强现在能做什么", {})["actions"][0]["name"] == "local_status"
    assert agent.plan("Agent Pro 现在能做什么", {})["actions"][0]["name"] == "local_status"
    assert agent.plan("有哪些技能", {})["actions"][0]["name"] == "skill_list"
