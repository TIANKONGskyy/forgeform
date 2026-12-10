# -*- coding: utf-8 -*-
"""生成「星枢」的图标（取 zykt.space 的紫色：nova #9d8dff → #7a66f5，底 #0d1520）。

    py tools\\make_icon.py              # 默认：紫色 + 星屑点缀（用户 2026-12-10 定的）
    py tools\\make_icon.py --no-star    # 不带星屑（纯「枢」字）
    py tools\\make_icon.py --glow       # 加文字发光与顶部紫色光晕（早期试验样式）

产物：
    docs/assets/xingshu.png / xingshu.ico   ← 本地对话服务「星枢」（代码名 ff-llm）

历史：这套图标最初叫「紫枢」（zishu.*），2026-12-10 上游统一改名为「星枢」，
      配色不变（站点 nova 紫），只在右上角加了一颗四角星做区分。
      **主程序图标（铸）不在这里生成** —— 它是早期的青色版（docs/assets/icon.png|ico）。
"""
from __future__ import annotations

import argparse
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "assets"

NOVA = [(157, 141, 255), (122, 102, 245), (91, 33, 182)]   # #9d8dff → #7a66f5 → #5b21b6
STAR_C = [(206, 196, 255), (157, 141, 255), (122, 102, 245)]
INK = (13, 21, 32)                                        # #0d1520
RIM = (39, 48, 66)                                        # #273042
FONT = Path(r"C:\Windows\Fonts\msyhbd.ttc")

ICO_SIZES = [(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)]


def _lerp(a, b, t):
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


def _grad(size, stops):
    img = Image.new("RGB", size)
    d = ImageDraw.Draw(img)
    n = size[1]
    segs = len(stops) - 1
    for i in range(n):
        t = i / max(1, n - 1) * segs
        k = min(int(t), segs - 1)
        d.line([(0, i), (size[0], i)], fill=_lerp(stops[k], stops[k + 1], t - k))
    return img


def _rounded_mask(size, radius_ratio=0.22):
    m = Image.new("L", size, 0)
    ImageDraw.Draw(m).rounded_rectangle(
        [0, 0, size[0] - 1, size[1] - 1], radius=int(min(size) * radius_ratio), fill=255)
    return m


def _glyph_mask(ch: str, size, scale=0.54):
    S = size[0]
    m = Image.new("L", size, 0)
    d = ImageDraw.Draw(m)
    font = ImageFont.truetype(str(FONT), int(S * scale))
    box = d.textbbox((0, 0), ch, font=font)
    w, h = box[2] - box[0], box[3] - box[1]
    d.text(((S - w) / 2 - box[0], (S - h) / 2 - box[1] - S * 0.01), ch, font=font, fill=255)
    return m


def _star_mask(size, center, radius, inner=0.34):
    """单个四角星（凹边）蒙版。"""
    S = size[0]
    cx, cy = S * center[0], S * center[1]
    r_out, r_in = S * radius, S * radius * inner
    pts = []
    for i in range(8):
        ang = math.pi / 2 * (i / 2) - math.pi / 2
        r = r_out if i % 2 == 0 else r_in
        pts.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
    m = Image.new("L", size, 0)
    ImageDraw.Draw(m).polygon(pts, fill=255)
    return m


# 星屑：小的、亮的、多的（用户 2026-12-10：点缀要碎，不要一个大星）
# (x, y, 半径占比, 亮度 0-1)；半径 < 0.02 画成小亮点，≥ 0.02 画成四角星
_SPARKLES = [
    (0.150, 0.130, 0.0150, 1.00), (0.243, 0.082, 0.0095, 0.80),
    (0.086, 0.243, 0.0075, 0.70), (0.305, 0.140, 0.0060, 0.55),
    (0.845, 0.125, 0.0210, 1.00), (0.906, 0.238, 0.0110, 0.85),
    (0.930, 0.075, 0.0070, 0.62), (0.760, 0.070, 0.0060, 0.50),
    (0.128, 0.862, 0.0125, 0.90), (0.238, 0.918, 0.0075, 0.65),
    (0.500, 0.948, 0.0085, 0.72), (0.855, 0.868, 0.0165, 0.95),
    (0.912, 0.782, 0.0080, 0.68), (0.072, 0.500, 0.0065, 0.55),
    (0.930, 0.520, 0.0055, 0.45), (0.420, 0.062, 0.0055, 0.48),
]


def _sparkle_layer(size):
    """把小星屑画到透明层上：亮点 + 几颗四角星，颜色偏白紫。"""
    S = size[0]
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    for (x, y, r, bright) in _SPARKLES:
        col = (232, 228, 255) if bright > 0.9 else (206, 197, 250)
        alpha = int(120 + 130 * bright)
        if r >= 0.02:
            m = _star_mask(size, (x, y), r)
            g = _grad((S, S), [(240, 236, 255), (168, 152, 255)])
            tmp = Image.new("RGBA", size, (0, 0, 0, 0))
            tmp.paste(g, (0, 0), m)
            tmp.putalpha(tmp.getchannel("A").point(lambda v: int(v * alpha / 255)))
            glow = tmp.filter(ImageFilter.GaussianBlur(S * 0.012))
            glow.putalpha(glow.getchannel("A").point(lambda v: int(v * 0.6)))
            layer = Image.alpha_composite(layer, glow)
            layer = Image.alpha_composite(layer, tmp)
        else:
            d = ImageDraw.Draw(layer)
            rr = S * r
            d.ellipse([S * x - rr, S * y - rr, S * x + rr, S * y + rr],
                      fill=col + (alpha,))
    return layer


def build(ch: str, size=1024, glow=False, halo=False, star=True) -> Image.Image:
    """glow=文字外发光；halo=顶部紫色径向光；star=星屑点缀。"""
    S = size
    grad = _grad((S, S), NOVA)
    base = Image.new("RGBA", (S, S), INK + (255,))

    if halo:
        h = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        ImageDraw.Draw(h).ellipse([-S * 0.30, -S * 0.50, S * 0.80, S * 0.48],
                                  fill=NOVA[1] + (255,))
        h.putalpha(h.getchannel("A").filter(ImageFilter.GaussianBlur(S * 0.20))
                   .point(lambda v: int(v * 0.42)))
        base = Image.alpha_composite(base, h)

    # 描边
    rim = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(rim).rounded_rectangle(
        [1, 1, S - 2, S - 2], radius=int(S * 0.22),
        outline=RIM + (255,), width=max(2, S // 160))
    base = Image.alpha_composite(base, rim)

    # 字（渐变填充）
    gm = _glyph_mask(ch, (S, S))
    glyph = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    glyph.paste(grad, (0, 0), gm)

    if glow:
        g = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        g.paste(grad, (0, 0), gm)
        g = g.filter(ImageFilter.GaussianBlur(S * 0.035))
        g.putalpha(g.getchannel("A").point(lambda v: int(v * 0.55)))
        base = Image.alpha_composite(base, g)

    base = Image.alpha_composite(base, glyph)

    if star:
        base = Image.alpha_composite(base, _sparkle_layer((S, S)))

    out = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    out.paste(base, (0, 0), _rounded_mask((S, S)))
    return out


def save(img: Image.Image, stem: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    png, ico = OUT / f"{stem}.png", OUT / f"{stem}.ico"
    img.resize((256, 256), Image.LANCZOS).save(png)
    img.save(ico, format="ICO", sizes=ICO_SIZES)
    print(f"  {png.name} 256x256  |  {ico.name} " + "/".join(str(s[0]) for s in ICO_SIZES))


def main() -> int:
    ap = argparse.ArgumentParser(description="生成星枢图标")
    ap.add_argument("--glow", action="store_true", help="加文字发光与顶部紫色光晕（早期样式）")
    ap.add_argument("--no-star", action="store_true", help="不加星屑点缀")
    ap.add_argument("--stem", default="xingshu")
    args = ap.parse_args()

    big = 1024
    star = not args.no_star
    print(f"生成 星枢（{args.stem}{'·star' if star else '·plain'}）…")
    img = build("枢", big, glow=args.glow, halo=args.glow, star=star)
    save(img, args.stem)

    app = OUT / "icon.png"
    left = (Image.open(app).convert("RGBA").resize((big // 2, big // 2), Image.LANCZOS)
            if app.is_file() else Image.new("RGBA", (big // 2, big // 2), INK + (255,)))
    prev = Image.new("RGB", (big + 36, big // 2 + 24), (11, 15, 22))
    prev.paste(left, (12, 12), left)
    right = img.resize((big // 2, big // 2), Image.LANCZOS)
    prev.paste(right, (24 + big // 2, 12), right)
    p = OUT / "icons-preview.png"
    prev.save(p)
    print(f"预览：{p}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
