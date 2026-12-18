# -*- coding: utf-8 -*-
"""表情包套图（P1，2026-12-18）：参考图 → 一套透明表情包 PNG + 弹跳动图 GIF + 拼图 + ZIP。

纯 CPU（BiRefNet 抠图走后端 ComfyUI，约 3s）+ PIL；不依赖新模型/云/人脸捕捉。
入口：模板「表情包套图」、对话「把当前参考图做成一套表情包」、一键处理当前模型（当前参考图）；
2.5D/52 blendshape 面捕表情包与 WebAR 留后续（P1 余下）。
"""
from __future__ import annotations

import math
import shutil
import time
import zipfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from . import image_workshop as iw

DEFAULT_CAPTIONS = ["收到", "好的", "谢谢", "震惊", "无语", "加油"]
SIZE = 512
FONT_CANDIDATES = [
    r"C:\Windows\Fonts\msyhbd.ttc", r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\simhei.ttf", r"C:\Windows\Fonts\simsun.ttc",
]


def parse_captions(text: str | None, *, limit: int = 8) -> list[str]:
    """把「收到，好的，谢谢」拆成文字列表；空则默认 6 个；最多 8 个。"""
    raw = str(text or "").strip()
    if not raw:
        return list(DEFAULT_CAPTIONS)
    parts = [p.strip() for p in raw.replace("，", ",").replace("、", ",").replace(";", ",").replace("；", ",").replace("\n", ",").split(",")]
    out: list[str] = []
    for p in parts:
        if p and p not in out:
            out.append(p[:8])
    return (out or list(DEFAULT_CAPTIONS))[:limit]


def _font(size: int):
    for f in FONT_CANDIDATES:
        if Path(f).is_file():
            try:
                return ImageFont.truetype(f, size)
            except Exception:
                continue
    try:
        return ImageFont.load_default(size)
    except Exception:
        return ImageFont.load_default()


def _fit_text(draw: ImageDraw.ImageDraw, text: str, max_w: int = 470, start: int = 48):
    size = start
    while size >= 22:
        f = _font(size)
        try:
            bb = draw.textbbox((0, 0), text, font=f, stroke_width=5)
            w = bb[2] - bb[0]
        except Exception:
            w = len(text) * size
        if w <= max_w:
            return f, size
        size -= 2
    return _font(22), 22


def _compose(sticker: Image.Image, caption: str | None, base_y_offset: int = 0) -> Image.Image:
    """把描边贴纸放到 512×512 透明画布上部，下方写描边文字。"""
    canvas = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    sw, sh = sticker.size
    area_h = 408 if caption else 500
    scale = min(480.0 / max(sw, 1), 400.0 / max(sh, 1))
    nw, nh = max(1, int(round(sw * scale))), max(1, int(round(sh * scale)))
    st = sticker.resize((nw, nh), Image.Resampling.LANCZOS)
    x, y = (SIZE - nw) // 2, max(0, (area_h - nh) // 2) + base_y_offset
    canvas.alpha_composite(st, (x, max(0, y)))
    if caption:
        d = ImageDraw.Draw(canvas)
        f, _sz = _fit_text(d, caption)
        try:
            bb = d.textbbox((0, 0), caption, font=f, stroke_width=5)
            tw, th = bb[2] - bb[0], bb[3] - bb[1]
        except Exception:
            tw, th = len(caption) * 40, 50
        tx = (SIZE - tw) // 2 - (bb[0] if "bb" in locals() else 0)
        ty = 436 - (bb[1] if "bb" in locals() else 0)
        d.text((tx, ty), caption, font=f, fill="#141821", stroke_width=5, stroke_fill="#ffffff")
    return canvas


def _gif_frames(sticker: Image.Image, caption: str | None, frames: int = 12) -> list[Image.Image]:
    """白底弹跳 GIF 帧（上下 8px 正弦 + 轻微缩放）。"""
    out = []
    for i in range(frames):
        phase = i / float(frames)
        off = int(round(-8 * abs(math.sin(math.pi * phase))))
        rgba = _compose(sticker, caption, base_y_offset=off)
        bg = Image.new("RGB", (SIZE, SIZE), "#ffffff")
        bg.paste(rgba, (0, 0), rgba)
        out.append(bg)
    return out


def _sheet(items: list[tuple[str, Image.Image]], out_path: Path) -> str:
    """3/4 列拼图预览（深色底 + 白卡）。"""
    n = max(1, len(items))
    cols = 3 if n <= 6 else 4
    rows = (n + cols - 1) // cols
    cell, pad = 320, 16
    W, H = cols * cell + 24, rows * cell + 24
    sheet = Image.new("RGB", (W, H), "#101622")
    d = ImageDraw.Draw(sheet)
    for i, (cap, rgba) in enumerate(items):
        cx = 12 + (i % cols) * cell
        cy = 12 + (i // cols) * cell
        d.rounded_rectangle((cx + 6, cy + 6, cx + cell - 6, cy + cell - 6), radius=18, fill="#ffffff")
        im = rgba.resize((cell - 28, cell - 28), Image.Resampling.LANCZOS)
        sheet.paste(im, (cx + 14, cy + 14), im)
    sheet.save(out_path, "PNG")
    return str(out_path)


def make_pack(image: str | Path, out_dir: str | Path, captions: str | list[str] | None = None,
              *, border: int = 14, make_gif: bool = True, title: str = "") -> dict:
    """参考图 → 表情包套图。返回 {dir, zip, sheet, white_preview, pngs, gifs, captions, elapsed}。"""
    t0 = time.time()
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    caps = (parse_captions(" ".join(captions)) if isinstance(captions, (list, tuple)) else parse_captions(captions))
    base = out_dir / "_base_sticker.png"
    r = iw.make_sticker(image, base, border=border)
    sticker = Image.open(base).convert("RGBA")
    pngs: list[str] = []
    gifs: list[str] = []
    composed: list[tuple[str, Image.Image]] = []
    for i, cap in enumerate(caps, 1):
        rgba = _compose(sticker, cap)
        safe = "".join(ch for ch in cap if ch not in '\\/:*?"<>|').strip() or f"sticker{i}"
        png = out_dir / f"sticker_{i:02d}_{safe}.png"
        rgba.save(png, "PNG")
        pngs.append(str(png))
        composed.append((cap, rgba))
        if make_gif:
            frames = _gif_frames(sticker, cap)
            gif = out_dir / f"sticker_{i:02d}_{safe}.gif"
            frames[0].save(gif, save_all=True, append_images=frames[1:], duration=80, loop=0,
                           disposal=2, optimize=False)
            gifs.append(str(gif))
    sheet = _sheet(composed, out_dir / "sheet.png")
    white = Image.new("RGB", (SIZE, SIZE), "#ffffff")
    first = composed[0][1]
    white.paste(first, (0, 0), first)
    white_path = out_dir / "preview_white.png"
    white.save(white_path, "PNG")
    # README + ZIP
    readme = [
        f"铸想 ForgeForm · 表情包套图 {title or ''}".strip(),
        f"生成时间: {time.strftime('%Y-%m-%d %H:%M:%S')}  文字: {'、'.join(caps)}",
        "",
        "■ PNG（透明底，512×512）：可直接发微信/QQ/钉钉，或当贴纸",
        *[f"  - {Path(p).name}" for p in pngs],
        "",
        "■ GIF（白底弹跳，512×512，12 帧 / 80ms，循环）：聊天动图",
        *[f"  - {Path(p).name}" for p in gifs],
        "",
        "■ sheet.png：6/8 格拼图预览；preview_white.png：白底首图（也可当 3D 参考图）",
        "■ 用法：改「表情文字」重新生成；自定义文字用逗号分隔（最多 8 个）；",
        "  PNG 透明底适合贴纸/表情包，GIF 白底适合聊天；更精细的换脸/2.5D 表情留后续。",
        "",
        f"抠图 {r.get('cutout_elapsed', r.get('elapsed', '?'))}s · 总耗时 {round(time.time() - t0, 2)}s · 描边 {border}px",
    ]
    (out_dir / "README.txt").write_text("\n".join(readme), encoding="utf-8")
    zip_path = out_dir / f"stickers_{time.strftime('%Y%m%d-%H%M%S')}.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in pngs + gifs + [sheet, str(white_path), str(out_dir / "README.txt")]:
            p = Path(f)
            if p.is_file():
                zf.write(p, p.name)
    try:
        base.unlink(missing_ok=True)
    except Exception:
        pass
    return {"dir": str(out_dir), "zip": str(zip_path), "sheet": sheet, "white_preview": str(white_path),
            "pngs": pngs, "gifs": gifs, "captions": caps, "count": len(pngs),
            "elapsed": round(time.time() - t0, 2), "cutout_elapsed": r.get("cutout_elapsed"),
            "title": title}


__all__ = ["DEFAULT_CAPTIONS", "parse_captions", "make_pack", "SIZE"]
