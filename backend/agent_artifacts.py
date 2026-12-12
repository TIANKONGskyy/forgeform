# -*- coding: utf-8 -*-
"""Agent 的文档/演示/网站产物生成：本地文件，不占显存。"""
from __future__ import annotations

import html
import re
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "outputs" / "agent"


def _slug(text: str, fallback: str = "artifact") -> str:
    s = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", str(text or "").strip()).strip("-")
    return (s[:48] or fallback) + "-" + time.strftime("%H%M%S")


def _out_dir(name: str) -> Path:
    p = OUT / _slug(name)
    p.mkdir(parents=True, exist_ok=True)
    return p


def _bullets(value) -> list[str]:
    if isinstance(value, str):
        return [x.strip() for x in re.split(r"[\n;；]+", value) if x.strip()]
    out = []
    for x in (value or []):
        if isinstance(x, dict):
            x = x.get("text") or x.get("name") or x.get("title") or ""
        if str(x).strip():
            out.append(str(x).strip())
    return out


def make_pptx(title: str, slides: list[dict], subtitle: str = "") -> dict:
    """生成 16:9 演示文稿；slides=[{title, bullets, notes}]。"""
    from pptx import Presentation
    from pptx.util import Inches, Pt
    from pptx.dml.color import RGBColor
    from pptx.enum.text import PP_ALIGN

    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    bg = RGBColor(17, 24, 39)
    accent = RGBColor(56, 189, 248)
    white = RGBColor(248, 250, 252)
    muted = RGBColor(148, 163, 184)

    s = prs.slides.add_slide(prs.slide_layouts[6])
    s.background.fill.solid()
    s.background.fill.fore_color.rgb = bg
    box = s.shapes.add_textbox(Inches(0.9), Inches(2.1), Inches(11.5), Inches(1.2))
    p = box.text_frame.paragraphs[0]
    p.text = title or "未命名演示"
    p.font.size, p.font.bold, p.font.color.rgb = Pt(42), True, white
    if subtitle:
        sub = s.shapes.add_textbox(Inches(0.95), Inches(3.35), Inches(11), Inches(0.8))
        q = sub.text_frame.paragraphs[0]
        q.text, q.font.size, q.font.color.rgb = subtitle, Pt(20), muted
    bar = s.shapes.add_shape(1, Inches(0.95), Inches(1.85), Inches(1.6), Inches(0.08))
    bar.fill.solid()
    bar.fill.fore_color.rgb = accent
    bar.line.fill.background()

    for i, item in enumerate(slides or [], 1):
        item = item if isinstance(item, dict) else {"title": str(item)}
        sl = prs.slides.add_slide(prs.slide_layouts[6])
        sl.background.fill.solid()
        sl.background.fill.fore_color.rgb = bg
        t = sl.shapes.add_textbox(Inches(0.8), Inches(0.55), Inches(11.8), Inches(0.9))
        tp = t.text_frame.paragraphs[0]
        tp.text = str(item.get("title") or f"第 {i} 页")
        tp.font.size, tp.font.bold, tp.font.color.rgb = Pt(30), True, white
        accent_bar = sl.shapes.add_shape(1, Inches(0.85), Inches(1.4), Inches(0.9), Inches(0.06))
        accent_bar.fill.solid()
        accent_bar.fill.fore_color.rgb = accent
        accent_bar.line.fill.background()
        body = sl.shapes.add_textbox(Inches(0.95), Inches(1.75), Inches(11.4), Inches(4.9))
        tf = body.text_frame
        tf.word_wrap = True
        for j, b in enumerate(_bullets(item.get("bullets"))[:8]):
            para = tf.paragraphs[0] if j == 0 else tf.add_paragraph()
            para.text = "• " + b
            para.font.size, para.font.color.rgb = Pt(20), white
            para.space_after = Pt(12)
        if item.get("notes"):
            sl.notes_slide.notes_text_frame.text = str(item["notes"])
        pg = sl.shapes.add_textbox(Inches(11.9), Inches(6.95), Inches(1), Inches(0.3))
        pp = pg.text_frame.paragraphs[0]
        pp.text, pp.font.size, pp.font.color.rgb = str(i), Pt(11), muted
        pp.alignment = PP_ALIGN.RIGHT

    out = _out_dir(title) / "presentation.pptx"
    prs.save(out)
    return {"ok": True, "kind": "pptx", "path": str(out), "slides": len(prs.slides)}


def make_docx(title: str, paragraphs: list) -> dict:
    from docx import Document
    from docx.shared import Pt

    doc = Document()
    doc.add_heading(title or "未命名文档", 0)
    for item in paragraphs or []:
        if isinstance(item, dict):
            if item.get("heading"):
                doc.add_heading(str(item["heading"]), level=1)
            bullets = item.get("bullets")
            lines = item.get("paragraphs") or item.get("body") or bullets or []
            for line in _bullets(lines):
                doc.add_paragraph(line, style="List Bullet" if bullets else None)
        else:
            doc.add_paragraph(str(item))
    out = _out_dir(title) / "document.docx"
    doc.save(out)
    return {"ok": True, "kind": "docx", "path": str(out)}


def make_xlsx(title: str, sheets: list[dict]) -> dict:
    import xlsxwriter

    out = _out_dir(title) / "workbook.xlsx"
    wb = xlsxwriter.Workbook(str(out))
    bold = wb.add_format({"bold": True, "bg_color": "#1f2937", "font_color": "#ffffff"})
    sheets = sheets or [{"name": "Sheet1", "rows": [["内容"]]}]
    for sh in sheets:
        ws = wb.add_worksheet(str(sh.get("name") or "Sheet1")[:31])
        rows = sh.get("rows") or []
        for r, row in enumerate(rows):
            for c, val in enumerate(row if isinstance(row, list) else [row]):
                ws.write(r, c, val, bold if r == 0 else None)
        for c in range(max((len(r) for r in rows if isinstance(r, list)), default=1)):
            ws.set_column(c, c, 24)
    wb.close()
    return {"ok": True, "kind": "xlsx", "path": str(out)}


def make_website(title: str, tagline: str = "", sections: list[dict] | None = None) -> dict:
    """生成静态网站：index.html + style.css，响应式、可直接打开。"""
    sections = sections or []
    out = _out_dir(title)
    cards, blocks = [], []
    for i, sec in enumerate(sections):
        sec = sec if isinstance(sec, dict) else {"heading": str(sec)}
        h = html.escape(str(sec.get("heading") or f"Section {i + 1}"))
        body = html.escape(str(sec.get("body") or ""))
        items = _bullets(sec.get("items"))
        block = f'<section class="section"><h2>{h}</h2><p>{body}</p>'
        if items:
            block += '<ul class="items">' + "".join(f"<li>{html.escape(x)}</li>" for x in items) + "</ul>"
        block += "</section>"
        blocks.append(block)
        cards.append(f'<a class="nav-link" href="#s{i}">{h}</a>')
        blocks[-1] = blocks[-1].replace("<section ", f'<section id="s{i}" ', 1)
    if not blocks:
        blocks = ['<section class="section"><h2>欢迎</h2><p>这是铸想 Agent 生成的网站。</p></section>']
    page = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)}</title><link rel="stylesheet" href="style.css"></head>
<body>
<header class="hero"><div class="wrap"><p class="eyebrow">FORGEFORM AGENT</p>
<h1>{html.escape(title)}</h1><p class="tagline">{html.escape(tagline)}</p>
<nav class="nav">{' '.join(cards)}</nav></div></header>
<main class="wrap">{''.join(blocks)}</main>
<footer class="footer"><div class="wrap">由铸想 ForgeForm Agent 生成 · {time.strftime('%Y-%m-%d')}</div></footer>
</body></html>"""
    css = """*{box-sizing:border-box}body{margin:0;background:#0b1120;color:#e2e8f0;
font:16px/1.7 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}
.wrap{max-width:1040px;margin:0 auto;padding:0 24px}
.hero{padding:90px 0 60px;background:radial-gradient(circle at 20% 0,#1d4ed8 0,transparent 45%),
radial-gradient(circle at 80% 10%,#0891b2 0,transparent 40%),#0b1120}
.eyebrow{color:#38bdf8;letter-spacing:.2em;font-size:12px}
h1{font-size:clamp(34px,6vw,64px);line-height:1.1;margin:12px 0}
.tagline{color:#94a3b8;font-size:20px;max-width:720px}
.nav{display:flex;gap:10px;flex-wrap:wrap;margin-top:28px}
.nav-link{color:#e2e8f0;text-decoration:none;border:1px solid #334155;border-radius:999px;padding:7px 14px}
.section{padding:42px 0;border-bottom:1px solid #1e293b}
h2{font-size:28px;color:#f8fafc}.items{padding-left:22px;color:#cbd5e1}
.footer{padding:28px 0;color:#64748b;font-size:13px}
@media(max-width:600px){.hero{padding:56px 0 36px}h1{font-size:38px}}"""
    (out / "index.html").write_text(page, encoding="utf-8")
    (out / "style.css").write_text(css, encoding="utf-8")
    return {"ok": True, "kind": "website", "path": str(out / "index.html"),
            "dir": str(out), "files": [str(out / "index.html"), str(out / "style.css")]}


def make(kind: str, args: dict) -> dict:
    kind = str(kind or "").lower()
    if kind == "pptx":
        return make_pptx(args.get("title") or "演示", args.get("slides") or [],
                         args.get("subtitle") or "")
    if kind == "docx":
        return make_docx(args.get("title") or "文档", args.get("paragraphs") or
                         args.get("sections") or [])
    if kind == "xlsx":
        return make_xlsx(args.get("title") or "表格", args.get("sheets") or [])
    if kind in ("website", "site", "html"):
        return make_website(args.get("title") or "网站", args.get("tagline") or "",
                            args.get("sections") or [])
    return {"ok": False, "error": f"不支持的产物类型：{kind}"}
