# -*- coding: utf-8 -*-
"""铸想内部能力目录：给用户看、给 Agent 选。

所有能力都走本地执行；云端模型只做规划。
"""
from __future__ import annotations

import html

CAPABILITIES = [
    {"id": "chat", "label": "对话 / 问答", "group": "基础", "tool": "answer",
     "input": {"text": "用户原话"}, "output": "reply",
     "example": "这个模型适合打印吗？", "eta": "0.5–5 s"},
    {"id": "image", "label": "出图", "group": "生成", "tool": "generate_image",
     "input": {"prompt": "需求", "count": "1–9"}, "output": "图片候选",
     "example": "生成一张红色马克杯白底图", "eta": "20–45 s"},
    {"id": "mesh", "label": "3D 建模", "group": "生成", "tool": "generate_3d",
     "input": {"image": "参考图", "model": "2mini/2.1", "quality": "快速/标准/高质量/极致"},
     "output": "GLB", "example": "开始建模", "eta": "50–390 s"},
    {"id": "stl", "label": "导出 STL", "group": "输出", "tool": "export_stl",
     "input": {"size_mm": "20–300"}, "output": "STL",
     "example": "导出 100mm 的 STL", "eta": "10–30 s"},
    {"id": "pptx", "label": "PPT", "group": "办公", "tool": "make_pptx",
     "input": {"title": "标题", "slides": "每页标题/要点"}, "output": "PPTX",
     "example": "做一份介绍铸想的 PPT", "eta": "5–12 s"},
    {"id": "docx", "label": "Word", "group": "办公", "tool": "make_docx",
     "input": {"title": "标题", "paragraphs": "段落/章节"}, "output": "DOCX",
     "example": "写一份产品说明文档", "eta": "1–3 s"},
    {"id": "xlsx", "label": "Excel", "group": "办公", "tool": "make_xlsx",
     "input": {"title": "标题", "sheets": "表名/行"}, "output": "XLSX",
     "example": "把参数做成表格", "eta": "1–3 s"},
    {"id": "website", "label": "网站", "group": "办公", "tool": "make_website",
     "input": {"title": "标题", "sections": "栏目", "template": "tpl-001..540"},
     "output": "index.html + style.css", "example": "做一个官网首页", "eta": "3–8 s"},
    {"id": "rig", "label": "骨骼绑定", "group": "3D 后处理", "tool": "rig_model",
     "input": {"tier": "template/riganything", "template": "auto/humanoid/quadruped/axis"},
     "output": "带 skin 的 GLB", "example": "给它绑骨骼", "eta": "2–60 s"},
    {"id": "paint", "label": "贴图 / 投影", "group": "3D 后处理", "tool": "paint_model",
     "input": {"quality": "纯 Python 投影"}, "output": "带贴图 GLB",
     "example": "给它上个色", "eta": "2–20 s"},
    {"id": "memory", "label": "长期记忆", "group": "Agent", "tool": "memory",
     "input": {"fact": "事实/偏好"}, "output": "SQLite facts",
     "example": "记住我喜欢磨砂黑", "eta": "0.1 s"},
    {"id": "cloud", "label": "云端 API", "group": "Agent", "tool": "cloud",
     "input": {"base_url": "OpenAI 兼容", "model": "模型名"}, "output": "云端规划",
     "example": "把规划切到云端", "eta": "0.1–2 s"},
    {"id": "ff_status", "label": "铸想状态", "group": "铸想运维", "tool": "forgeform_status",
     "input": {}, "output": "版本/端口/模型/磁盘",
     "example": "铸想现在什么状态", "eta": "0.2–1 s"},
    {"id": "ff_outputs", "label": "读取产物", "group": "铸想运维", "tool": "forgeform_outputs",
     "input": {"kind": "image/model/office/website"}, "output": "产物路径列表",
     "example": "列一下最近的产物", "eta": "0.2–1 s"},
    {"id": "ff_doctor", "label": "环境体检", "group": "铸想运维", "tool": "forgeform_doctor",
     "input": {}, "output": "体检结果", "example": "体检一下环境", "eta": "5–60 s"},
    {"id": "ff_update", "label": "检查更新", "group": "铸想运维", "tool": "forgeform_update",
     "input": {"action": "check/update"}, "output": "更新状态",
     "example": "检查有没有新版本", "eta": "2–20 s"},
    {"id": "ff_verify", "label": "产品校验", "group": "铸想运维", "tool": "forgeform_verify",
     "input": {"fast": "true"}, "output": "通过/总数",
     "example": "跑一次产品校验", "eta": "30–120 s"},
    {"id": "ff_download", "label": "下载安装器", "group": "铸想运维", "tool": "forgeform_download",
     "input": {"what": "setup"}, "output": "bat 路径",
     "example": "下载一键安装器", "eta": "1–10 s"},
    {"id": "gaussian_rebuild", "label": "视频转 3D 高斯", "group": "3D 高斯", "tool": "gaussian_rebuild",
     "input": {"path": "本机视频", "duration": "物体 1–12 / 场景 8–60 秒", "quality": "fast/fine/pro", "mode": "object/scene"}, "output": "PLY / SPLAT / 预览",
     "example": "把 D:\\videos\\room.mp4 转成场景 3D 高斯，精细档", "eta": "20 s–10 min（后台）"},
    {"id": "gaussian_list", "label": "高斯结果", "group": "3D 高斯", "tool": "gaussian_list",
     "input": {"limit": "条数"}, "output": "结果列表 / 查看链接",
     "example": "看看最近的高斯作品", "eta": "0.2 s"},
    {"id": "local_status", "label": "本机能力", "group": "本机增强", "tool": "local_status",
     "input": {}, "output": "安装状态/原生能力/终端开关",
     "example": "看看本机增强现在能用什么", "eta": "0.2 s"},
    {"id": "pc_list", "label": "本机文件", "group": "本机增强", "tool": "pc_list",
     "input": {"path": "白名单目录"}, "output": "文件/目录列表",
     "example": "列一下桌面有什么文件", "eta": "0.2 s"},
    {"id": "pc_read", "label": "读取文本", "group": "本机增强", "tool": "pc_read",
     "input": {"path": "文本文件"}, "output": "文本内容",
     "example": "读一下桌面上的 notes.txt", "eta": "0.2 s"},
    {"id": "pc_write", "label": "写本机文件", "group": "本机增强", "tool": "pc_write",
     "input": {"path": "路径", "content": "内容"}, "output": "文件（自动备份）",
     "example": "把这段整理写到桌面报告.md", "eta": "0.2 s"},
    {"id": "pc_patch", "label": "精确改文件", "group": "本机增强", "tool": "pc_patch",
     "input": {"path": "路径", "old": "原文", "new": "替换"}, "output": "修改后的文件",
     "example": "把文件里的旧标题换成新标题", "eta": "0.2 s"},
    {"id": "pc_apps", "label": "运行应用", "group": "本机增强", "tool": "pc_apps",
     "input": {}, "output": "应用/进程名",
     "example": "看看现在开着哪些应用", "eta": "0.3 s"},
    {"id": "pc_screenshot", "label": "屏幕截图", "group": "本机增强", "tool": "pc_screenshot",
     "input": {"path": "可选"}, "output": "PNG 路径",
     "example": "截个屏看看", "eta": "0.5 s"},
    {"id": "pc_web", "label": "网页抓取/搜索", "group": "本机增强", "tool": "web_fetch",
     "input": {"url": "公开网址", "query": "搜索词"}, "output": "标题/正文/结果",
     "example": "查一下这个网页写了什么", "eta": "1–10 s"},
    {"id": "pc_docs", "label": "读 Word/PPT/Excel/PDF", "group": "本机增强", "tool": "read_docx",
     "input": {"path": "文档路径"}, "output": "文档正文",
     "example": "读一下这份报告.docx", "eta": "0.3–2 s"},
    {"id": "pc_shell", "label": "终端（需开启）", "group": "本机增强", "tool": "run_shell",
     "input": {"command": "PowerShell", "confirm": "true"}, "output": "退出码/输出",
     "example": "运行 git status 看看仓库", "eta": "1–60 s"},
    {"id": "pc_memory", "label": "记忆/技能", "group": "本机增强", "tool": "memory_search",
     "input": {"query": "关键词"}, "output": "记忆/技能",
     "example": "记住我喜欢磨砂黑", "eta": "0.2 s"},
]


def public() -> list[dict]:
    return [dict(x) for x in CAPABILITIES]


def agent_spec() -> str:
    lines = []
    for c in CAPABILITIES:
        lines.append(f"- {c['id']} / {c['tool']}：{c['label']}；输入 {c['input']}；输出 {c['output']}")
    return "\n".join(lines)


def html_cards() -> str:
    groups: dict[str, list[dict]] = {}
    for c in CAPABILITIES:
        groups.setdefault(c["group"], []).append(c)
    out = ['<style>'
           '.cap-catalog{display:flex;flex-direction:column;gap:10px}'
           '.cap-catalog h4{margin:6px 0 2px;font-size:13px;opacity:.7}'
           '.cap-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(170px,1fr));gap:8px}'
           '.cap-card{border:1px solid #33415566;border-radius:10px;padding:9px 11px;background:#0f172a55}'
           '.cap-title{font-weight:600;font-size:14px}.cap-id{font-size:11px;opacity:.55}'
           '.cap-example{font-size:12px;opacity:.8;margin-top:4px}.cap-meta{font-size:11px;opacity:.5;margin-top:4px}'
           '</style><div class="cap-catalog">']
    for group, items in groups.items():
        out.append(f'<h4>{html.escape(group)}</h4><div class="cap-grid">')
        for c in items:
            out.append(
                '<div class="cap-card">'
                f'<div class="cap-title">{html.escape(c["label"])}</div>'
                f'<div class="cap-id">{html.escape(c["id"])} · {html.escape(c["tool"])}</div>'
                f'<div class="cap-example">例：{html.escape(c["example"])}</div>'
                f'<div class="cap-meta">{html.escape(c["eta"])}</div>'
                '</div>')
        out.append("</div>")
    out.append("</div>")
    return "".join(out)
