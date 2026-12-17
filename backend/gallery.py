# -*- coding: utf-8 -*-
"""原生作品库：projects/ + outputs/agent 的全部产物卡片。"""
from __future__ import annotations

import html
import json
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent.parent
PROJECTS = ROOT / "projects"
AGENT_OUT = ROOT / "outputs" / "agent"
GAUSSIAN_OUT = ROOT / "outputs" / "gaussian"


def _thumb(p: Path) -> str:
    for name in ("preview.png", "selected.jpg", "selected.png"):
        f = p / name
        if f.is_file():
            return f"/gradio_api/file={quote(f.as_posix(), safe='/:')}"
    cand = sorted((p / "candidates").glob("*")) if (p / "candidates").is_dir() else []
    return (f"/gradio_api/file={quote(cand[0].as_posix(), safe='/:')}"
            if cand and cand[0].is_file() else "")


def _size(f: Path) -> str:
    try:
        n = f.stat().st_size
        if n < 1024:
            return f"{n} B"
        return f"{n / 1024:.1f} KB" if n < 1048576 else f"{n / 1048576:.1f} MB"
    except OSError:
        return ""


def _url(f: Path) -> str:
    return "/gradio_api/file=" + quote(f.as_posix(), safe="/:")


def _project_cards(limit: int = 12) -> list[str]:
    rows = []
    if not PROJECTS.is_dir():
        return rows
    for p in sorted((x for x in PROJECTS.iterdir() if x.is_dir()),
                    key=lambda x: x.stat().st_mtime, reverse=True):
        if len(rows) >= limit:
            break
        meta = p / "meta.json"
        title = p.name
        try:
            data = json.loads(meta.read_text(encoding="utf-8"))
            title = (data.get("user_prompt") or data.get("base_prompt") or title)[:28]
        except (OSError, ValueError):
            pass
        thumb = _thumb(p)
        has_model = (p / "model.glb").is_file() or (p / "model.stl").is_file()
        if not thumb and not has_model:
            continue
        img = (f"<img src='{thumb}' loading='lazy' alt=''>" if thumb
               else "<div class='ff-g-noimg'>无预览</div>")
        links = [f"<a href='{thumb}' download>下载图片</a>"] if thumb else []
        for label, name in (("GLB", "model.glb"), ("STL", "model.stl")):
            f = p / name
            if f.is_file():
                links.append(f"<a href='{_url(f)}' download>{label} {_size(f)}</a>")
        rows.append(
            "<div class='ff-g-card'>" + img +
            f"<div class='ff-g-title'>{html.escape(str(title))}</div>"
            f"<div class='ff-g-meta'>{html.escape(p.name)}</div>"
            f"<div class='ff-g-links'>{' · '.join(links) or '<span>仅预览</span>'}</div></div>"
        )
    return rows


def _agent_cards(limit: int = 18) -> list[str]:
    rows = []
    if not AGENT_OUT.is_dir():
        return rows
    dirs = sorted((x for x in AGENT_OUT.iterdir() if x.is_dir()),
                  key=lambda x: x.stat().st_mtime, reverse=True)
    for p in dirs:
        # 一个目录可能同时有 pptx/docx/xlsx/website
        for f in sorted(p.iterdir()):
            if not f.is_file():
                continue
            low = f.name.lower()
            kind, label = "", ""
            if low.endswith(".pptx"):
                kind, label = "pptx", "PPT"
            elif low.endswith(".docx"):
                kind, label = "docx", "Word"
            elif low.endswith(".xlsx"):
                kind, label = "xlsx", "Excel"
            elif low == "index.html":
                kind, label = "website", "网站"
            if not kind:
                continue
            title = p.name
            # 取目录名的前段（时间戳前的标题）
            if "-" in title and title.rsplit("-", 1)[-1].isdigit():
                title = title.rsplit("-", 1)[0]
            link = _url(f) if kind == "website" else _url(f)
            target = " target='_blank' rel='noopener'" if kind == "website" else " download"
            icon = {"pptx": "PPT", "docx": "W", "xlsx": "X", "website": "WEB"}[kind]
            rows.append(
                f"<div class='ff-g-card ff-g-{kind}'>"
                f"<div class='ff-g-type'>{icon}</div>"
                f"<div class='ff-g-title'>{html.escape(title[:28])}</div>"
                f"<div class='ff-g-meta'>{label} · {_size(f)}</div>"
                f"<div class='ff-g-links'><a href='{link}'{target}>打开</a></div></div>"
            )
            if len(rows) >= limit:
                return rows
    return rows


def _gaussian_cards(limit: int = 6) -> list[str]:
    """Video → 3D Gaussian results (PLY/SPLAT) share the same 作品库 grid."""
    rows = []
    if not GAUSSIAN_OUT.is_dir():
        return rows
    qmap = {"fast": "快速", "fine": "精细", "pro": "超清"}
    for p in sorted((x for x in GAUSSIAN_OUT.iterdir() if x.is_dir()),
                    key=lambda x: x.stat().st_mtime, reverse=True):
        if len(rows) >= limit:
            break
        if not (p / "report.json").is_file():
            continue
        try:
            r = json.loads((p / "report.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        thumb = next((p / n for n in ("preview.jpg", "reference.jpg") if (p / n).is_file()), None)
        img = (f"<img src='{_url(thumb)}' loading='lazy' alt=''>" if thumb
               else "<div class='ff-g-noimg'>无预览</div>")
        links = [f"<a href='http://127.0.0.1:7861/#gaussian?id={p.name}' target='_blank' rel='noopener'>交互预览</a>"]
        for label, name in (("PLY", "scene.ply"), ("SPLAT", "scene.splat"), ("参考图", "reference.jpg")):
            f = p / name
            if f.is_file():
                links.append(f"<a href='{_url(f)}' download>{label} {_size(f)}</a>")
        scene = r.get("mode") == "scene"
        meta = (f"{'场景 · ' if scene else ''}{int(r.get('points') or 0):,} 高斯 · 留出 PSNR {r.get('psnr')} dB · "
                f"{qmap.get(r.get('quality') or 'fast', r.get('quality') or 'fast')} · {r.get('frames')} 机位")
        rows.append(
            "<div class='ff-g-card ff-g-gaussian'>" + img +
            f"<div class='ff-g-title'>{'场景 3D 高斯' if scene else '视频转 3D 高斯'}</div>"
            f"<div class='ff-g-meta'>{meta}</div>"
            f"<div class='ff-g-links'>{' · '.join(links)}</div></div>"
        )
    return rows


def gallery_html(limit: int = 12) -> str:
    rows = _gaussian_cards(6) + _project_cards(limit) + _agent_cards(18)
    if not rows:
        return ("<div class='ff-gallery'><div class='ff-g-empty'>"
                "还没有产物，先做一件吧</div></div>")
    return ("<div class='ff-gallery'><div class='ff-g-head'>所有产物"
            f"<span>图片 / 3D / 3D 高斯 / PPT / 文档 / 表格 / 网站</span></div>"
            "<div class='ff-g-grid'>" + "".join(rows) + "</div></div>")
