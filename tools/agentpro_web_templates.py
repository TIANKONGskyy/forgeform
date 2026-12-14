# -*- coding: utf-8 -*-
"""ZYKT Agent Pro 插件：网站模板 + 540 套映射 + 自定义 HTML。

安装到 %LOCALAPPDATA%\\ZYKT Agent Pro\\plugins 并签名后，
Agent Pro 的工具列表会多出 plugin_web_templates_make_website。
"""
from __future__ import annotations

import hashlib
import html
import os
import re
import time
from pathlib import Path

THEMES = ["tech", "editorial", "minimal", "warm", "brutalist", "glass"]
PALETTES = [
    ("#0b1120", "#38bdf8", "#e2e8f0"), ("#111827", "#a78bfa", "#f3f4f6"),
    ("#f8fafc", "#0f766e", "#0f172a"), ("#1c1917", "#f59e0b", "#fafaf9"),
    ("#0f172a", "#f472b6", "#e2e8f0"), ("#f5f5f4", "#dc2626", "#1c1917"),
    ("#082f49", "#22d3ee", "#e0f2fe"), ("#1e1b4b", "#818cf8", "#eef2ff"),
    ("#171717", "#84cc16", "#fafafa"), ("#3b0764", "#e879f9", "#faf5ff"),
]
FONTS = [
    "-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif",
    "Georgia,'Noto Serif SC',serif",
    "'Trebuchet MS',sans-serif",
    "'Courier New',monospace",
    "Verdana,sans-serif",
    "'Microsoft YaHei',sans-serif",
    "Palatino,'Songti SC',serif",
    "'Arial Black',sans-serif",
    "'Noto Sans SC',sans-serif",
]

TOOLS = [{
    "name": "make_website",
    "description": ("生成响应式静态网站。支持 540 套模板映射（template=tpl-001..540），"
                    "也可传 custom_html/custom_css 让模型自写模板。"),
    "input": {"type": "object", "properties": {
        "title": {"type": "string"}, "tagline": {"type": "string"},
        "sections": {"type": "array"}, "template": {"type": "string"},
        "custom_html": {"type": "string"}, "custom_css": {"type": "string"}},
        "required": ["title"]},
}]


def template_count() -> int:
    return len(THEMES) * len(PALETTES) * len(FONTS)


def template_id(index: int) -> str:
    n = max(1, min(template_count(), int(index)))
    return f"tpl-{n:03d}"


def _pick(template: str, title: str):
    m = re.fullmatch(r"(?:tpl-)?(\d+)", str(template or "").strip().lower())
    n = int(m.group(1)) if m else 1 + int(hashlib.sha256(
        (title or "").encode("utf-8")).hexdigest()[:8], 16) % template_count()
    n = max(1, min(template_count(), n))
    i = n - 1
    theme = THEMES[i % len(THEMES)]
    pal = PALETTES[(i // len(THEMES)) % len(PALETTES)]
    font = FONTS[(i // (len(THEMES) * len(PALETTES))) % len(FONTS)]
    return n, theme, pal, font


def _bullets(value):
    if isinstance(value, str):
        return [x.strip() for x in re.split(r"[\n;；]+", value) if x.strip()]
    out = []
    for x in value or []:
        if isinstance(x, dict):
            x = x.get("text") or x.get("name") or x.get("title") or ""
        if str(x).strip():
            out.append(str(x).strip())
    return out


def call(name: str, args: dict):
    if name != "make_website":
        return {"ok": False, "error": "unknown tool"}
    a = dict(args or {})
    title = str(a.get("title") or "网站")
    tagline = str(a.get("tagline") or "")
    sections = a.get("sections") or []
    n, theme, (bg, accent, fg), font = _pick(str(a.get("template") or ""), title)

    root = Path(os.environ.get("ZYKT_WORKSPACE") or (Path.home() / "ZYKT-Workspace"))
    slug = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", title)[:40] or "site"
    out = root / "websites" / f"{slug}-{time.strftime('%H%M%S')}"
    out.mkdir(parents=True, exist_ok=True)

    custom_html = str(a.get("custom_html") or "")
    if custom_html:
        if len(custom_html) > 500_000:
            return {"ok": False, "error": "custom_html too large"}
        (out / "index.html").write_text(custom_html, encoding="utf-8")
        (out / "style.css").write_text(str(a.get("custom_css") or ""), encoding="utf-8")
        return {"ok": True, "path": str(out / "index.html"), "dir": str(out),
                "template": n, "theme": theme, "custom": True}

    blocks, nav = [], []
    for i, sec in enumerate(sections or []):
        sec = sec if isinstance(sec, dict) else {"heading": str(sec)}
        h = html.escape(str(sec.get("heading") or f"Section {i + 1}"))
        body = html.escape(str(sec.get("body") or ""))
        items = "".join(f"<li>{html.escape(x)}</li>" for x in _bullets(sec.get("items")))
        blocks.append(f'<section id="s{i}" class="section"><h2>{h}</h2>'
                      f'<p>{body}</p>{"<ul>" + items + "</ul>" if items else ""}</section>')
        nav.append(f'<a href="#s{i}">{h}</a>')
    if not blocks:
        blocks = ['<section class="section"><h2>欢迎</h2><p>由 Agent Pro 生成。</p></section>']
    page = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)}</title><link rel="stylesheet" href="style.css"></head>
<body><header class="hero"><div class="wrap"><p class="eyebrow">ZYKT AGENT PRO</p>
<h1>{html.escape(title)}</h1><p class="tagline">{html.escape(tagline)}</p>
<nav>{''.join(nav)}</nav></div></header><main class="wrap">{''.join(blocks)}</main>
<footer class="wrap">Agent Pro · 模板 {n}/540 · {time.strftime('%Y-%m-%d')}</footer></body></html>"""
    css = f""":root{{--bg:{bg};--accent:{accent};--fg:{fg};--font:{font}}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--fg);font:16px/1.7 var(--font)}}
.wrap{{max-width:1040px;margin:auto;padding:0 24px}}
.hero{{padding:88px 0 60px;background:radial-gradient(circle at 15% 0,var(--accent)33,transparent 45%)}}
.eyebrow{{color:var(--accent);letter-spacing:.18em;font-size:12px}}
h1{{font-size:clamp(34px,6vw,64px);line-height:1.1;margin:12px 0}}
.tagline{{opacity:.75;font-size:20px}}nav{{display:flex;gap:10px;flex-wrap:wrap;margin-top:26px}}
nav a{{color:var(--fg);text-decoration:none;border:1px solid var(--accent)66;border-radius:999px;padding:7px 14px}}
.section{{padding:40px 0;border-bottom:1px solid var(--accent)22}}h2{{font-size:28px}}
footer{{padding:30px 0;opacity:.55;font-size:13px}}"""
    (out / "index.html").write_text(page, encoding="utf-8")
    (out / "style.css").write_text(css, encoding="utf-8")
    return {"ok": True, "path": str(out / "index.html"), "dir": str(out),
            "template": n, "theme": theme}
