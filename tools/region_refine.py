# -*- coding: utf-8 -*-
"""ROI 区域修复原型：裁区域 → 放大重绘 → 羽化贴回 → 可选整体 3D。

为什么不做“每个区域各自 3D 再拼”：各区域独立归一化，尺度和姿态对不上，
接缝/布尔并集很容易失败。先把每个区域修清楚，再整体建一次 3D 更稳。

用法：
    python tools/region_refine.py --image in.png --box 700,380,320,320 \
        --prompt "green ceramic mug, glaze texture, handle" --out out.png
    python tools/region_refine.py ... --model3d hunyuan_mini --octree 512
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def parse_box(text: str) -> tuple[int, int, int, int]:
    parts = [int(float(x)) for x in str(text).replace("，", ",").split(",")]
    if len(parts) != 4:
        raise ValueError(f"box 要是 x,y,w,h：{text!r}")
    x, y, w, h = parts
    if w <= 0 or h <= 0:
        raise ValueError(f"box 宽高必须 >0：{text!r}")
    return x, y, w, h


def refine(image_path: str, boxes, prompt: str, out_path: str,
           model_key: str = "sdxl", denoise: float = 0.35, scale: float = 2.0,
           quality: str = "高质量", seed: int = -1) -> list[dict]:
    from PIL import Image, ImageDraw, ImageFilter
    from backend.pipeline import Pipeline

    src = Image.open(image_path).convert("RGB")
    W, H = src.size
    base = src.copy()
    pipe = Pipeline()
    done = []
    for i, (x, y, w, h) in enumerate(boxes):
        # 带 12% 上下文，避免把边缘切断
        mx, my = int(w * 0.12), int(h * 0.12)
        x0, y0 = max(0, x - mx), max(0, y - my)
        x1, y1 = min(W, x + w + mx), min(H, y + h + my)
        cw, ch = x1 - x0, y1 - y0
        crop = src.crop((x0, y0, x1, y1))
        tmp = ROOT / "outputs" / "roi" / f"roi_{i}_src.png"
        tmp.parent.mkdir(parents=True, exist_ok=True)
        crop.save(tmp)

        tw = min(1024, max(256, int(cw * scale)))
        th = min(1024, max(256, int(ch * scale)))
        enhanced = pipe.enhance_image(
            str(tmp), prompt, model_key=model_key, quality_name=quality,
            negative="", seed=seed, denoise=denoise, force_hd=True,
            width_override=tw, height_override=th,
        )
        if not enhanced:
            done.append({"box": [x, y, w, h], "ok": False, "error": "enhance failed"})
            continue
        roi = Image.open(enhanced).convert("RGB").resize((cw, ch), Image.LANCZOS)

        # 羽化 mask：中心实、边缘 18px 渐隐，贴回不出现硬边
        mask = Image.new("L", (cw, ch), 0)
        d = ImageDraw.Draw(mask)
        d.rounded_rectangle((12, 12, cw - 12, ch - 12), radius=24, fill=255)
        mask = mask.filter(ImageFilter.GaussianBlur(10))
        base.paste(roi, (x0, y0), mask)
        done.append({"box": [x, y, w, h], "ok": True, "crop": str(tmp),
                     "enhanced": enhanced, "target": [tw, th]})

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    base.save(out)
    return done


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="ROI 区域修复原型")
    ap.add_argument("--image", required=True)
    ap.add_argument("--box", action="append", default=[], help="x,y,w,h；可重复")
    ap.add_argument("--prompt", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--model", default="sdxl")
    ap.add_argument("--denoise", type=float, default=0.35)
    ap.add_argument("--scale", type=float, default=2.0)
    ap.add_argument("--seed", type=int, default=-1)
    ap.add_argument("--model3d", default="", help="可选：修完直接建模，如 hunyuan_mini")
    ap.add_argument("--octree", type=int, default=512)
    ns = ap.parse_args(argv)

    boxes = [parse_box(b) for b in ns.box] or [(0, 0, 0, 0)]
    if boxes == [(0, 0, 0, 0)]:
        from PIL import Image
        w, h = Image.open(ns.image).size
        boxes = [(int(w * 0.2), int(h * 0.2), int(w * 0.6), int(h * 0.6))]
    for x, y, w, h in boxes:
        if x < 0 or y < 0:
            raise SystemExit("box 坐标必须 >=0")

    done = refine(ns.image, boxes, ns.prompt, ns.out,
                  model_key=ns.model, denoise=ns.denoise, scale=ns.scale,
                  seed=ns.seed)
    print(f"输出：{ns.out}")
    for d in done:
        print(d)

    if ns.model3d:
        from backend.pipeline import Pipeline
        p = Pipeline()
        r = p.generate_3d(model_key=ns.model3d, quality_name="高质量",
                          image_path=ns.out, octree_override=ns.octree)
        print("3D:", r.success, r.output_path, r.error)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
