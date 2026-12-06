# -*- coding: utf-8 -*-
"""原生作品库：直接读本机 projects/ 生成卡片（2026-12-06）。

不依赖站点：铸想自己就能列出做过的作品、看缩略图、下载 GLB/STL。
"""
from __future__ import annotations

import html
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROJECTS = ROOT / "projects"


def _thumb(p: Path) -> str:
    for name in ("preview.png", "selected.jpg", "selected.png"):
        f = p / name
        if f.is_file():
            return f"/file={f.as_posix()}"
    cand = sorted((p / "candidates").glob("*")) if (p / "candidates").is_dir() else []
    return f"/file={cand[0].as_posix()}" if cand else ""


def _size(f: Path) -> str:
    try:
        return f"{f.stat().st_size / 1048576:.1f} MB"
    except OSError:
        return ""


def gallery_html(limit: int = 12) -> str:
    if not PROJECTS.is_dir():
        return "<div class='ff-gallery'><div class='ff-g-empty'>还没有作品，先做一件吧</div></div>"
    rows = []
    for p in sorted((x for x in PROJECTS.iterdir() if x.is_dir()), key=lambda x: x.stat().st_mtime, reverse=True)[:limit]:
        meta = p / "meta.json"
        title = p.name
        try:
            import json
            data = json.loads(meta.read_text(encoding="utf-8"))
            title = (data.get("user_prompt") or data.get("base_prompt") or title)[:28]
        except (OSError, ValueError):
            pass
        thumb = _thumb(p)
        img = f"<img src='{thumb}' loading='lazy' alt=''>" if thumb else "<div class='ff-g-noimg'>无预览</div>"
        glb = p / "model.glb"
        stl = p / "model.stl"
        links = []
        if glb.is_file():
            links.append(f"<a href='/file={glb.as_posix()}' download>GLB {_size(glb)}</a>")
        if stl.is_file():
            links.append(f"<a href='/file={stl.as_posix()}' download>STL {_size(stl)}</a>")
        rows.append(
            "<div class='ff-g-card'>" + img +
            f"<div class='ff-g-title'>{html.escape(str(title))}</div>"
            f"<div class='ff-g-meta'>{p.name}</div>"
            f"<div class='ff-g-links'>{' · '.join(links) or '<span>仅预览</span>'}</div></div>"
        )
    return ("<div class='ff-gallery'><div class='ff-g-head'>作品库"
            f"<span>本机 {len(rows)} 件</span></div><div class='ff-g-grid'>" + "".join(rows) + "</div></div>")
