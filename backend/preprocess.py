# -*- coding: utf-8 -*-
"""把参考图处理成"适合重建"的样子，再喂给 3D 模型。

## 为什么需要这一步

Meshy / Tripo / 腾讯混元在做图生 3D 之前都会先过一道图像预处理，原因很实在：

1. **背景会被当成几何重建出来** —— 我们实测过：产品摄影的灰底 + 地面阴影，
   2mini 会一起重建，模型底下多一块平板（见 docs/MODEL-BENCH.md）。
   提示词里加 "white background" 能减轻，但**去背景（rembg）才是彻底的**。
2. **主体占画面的比例决定有效分辨率** —— 一张 1024² 的图，主体只占中间 40%，
   等于给模型看了 400px 的细节。裁掉空白再放大，同样 1024² 里主体占满。
3. **边缘要清晰** —— octree 是靠图像特征推轮廓的，边缘糊 → 轮廓糊。

## 做什么

    rembg 去背景 → 按 alpha 紧裁 → 居中补成正方形 → unsharp 锐化 → 输出 PNG

不做超分：`realesrgan` 没装，而且实测把 512 放大到 1024 对 2mini 没帮助
（它内部还是缩到 512），真正有用的是"去背景 + 主体占满"。
"""
from __future__ import annotations

import io
from pathlib import Path

import numpy as np
from PIL import ImageOps, Image, ImageFilter


_SESSION = None


def _session():
    """复用 rembg 的推理会话。

    不缓存的话每次都要重新加载 1 GB 的 u2net 模型 —— 实测单次 73 秒，
    缓存后降到 2 秒左右。建模是一次一个图，进程常驻，所以缓存很划算。
    """
    global _SESSION
    if _SESSION is None:
        from rembg import new_session
        import os
        model_root = Path(os.environ.get("U2NET_HOME") or Path.home() / ".u2net")
        model = "u2netp" if (model_root / "u2netp.onnx").is_file() else "u2net"
        # Leave the GPU available for image and 3D inference on small cards.
        _SESSION = new_session(model, providers=["CPUExecutionProvider"])
    return _SESSION


def _remove_bg(img: Image.Image) -> Image.Image:
    """rembg 去背景。失败就原样返回（不能因为去背景失败就不建模）。"""
    try:
        from rembg import remove
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        out = remove(buf.getvalue(), session=_session())
        return Image.open(io.BytesIO(out)).convert("RGBA")
    except Exception:
        return img.convert("RGBA")


def _tight_crop(img: Image.Image, pad_ratio: float = 0.12) -> Image.Image:
    """按 alpha 通道紧裁，留出足够上下文（4%→12%，避免手柄/薄边贴边）。"""
    alpha = np.array(img.split()[-1])
    ys, xs = np.where(alpha > 16)
    if len(xs) == 0 or len(ys) == 0:
        return img
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    # 贴边时紧裁会把主体切掉（手柄/薄壁最常见）；保留整图，交给 _square 留白。
    if x0 <= 2 or y0 <= 2 or x1 >= img.width - 2 or y1 >= img.height - 2:
        return img
    pad = int(max(x1 - x0, y1 - y0) * pad_ratio)
    box = (max(0, x0 - pad), max(0, y0 - pad),
           min(img.width, x1 + pad), min(img.height, y1 + pad))
    return img.crop(box)


def _square(img: Image.Image, size: int = 1024, padding: float = 0.08) -> Image.Image:
    """居中补成正方形（透明底），并额外留白，避免主体被画布边缘切断。"""
    side = int(max(img.size) * (1 + max(0.0, padding) * 2))
    canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    canvas.paste(img, ((side - img.width) // 2, (side - img.height) // 2))
    return canvas.resize((size, size), Image.LANCZOS)


def _sharpen(img: Image.Image, amount: float = 1.4) -> Image.Image:
    """unsharp mask。只作用于 RGB，alpha 不动。"""
    rgb = img.convert("RGB").filter(
        ImageFilter.UnsharpMask(radius=2, percent=int(amount * 100), threshold=3))
    out = rgb.convert("RGBA")
    out.putalpha(img.split()[-1])
    return out


def _enhance_detail(img: Image.Image, clip_limit: float = 2.2,
                    amount: float = 1.8) -> Image.Image:
    """把细节推出来：局部对比度 + 强锐化。

    为什么 3D 建模前要这一步：
      octree / DiT 是靠**图像梯度**推轮廓的。卡通角色那种大片纯色 + 细黑描边，
      梯度集中在描边上，模型只能抓到"外轮廓"，抓不到内部的起伏（衣褶、发丝、
      手指之间的间隙）。增强之后这些过渡变成可检测的梯度，重建出来的表面就有
      东西可抓，而不是一片平板。

    用 CLAHE（自适应直方图均衡）而不是全局对比度：
      全局拉对比会把白底拉灰、把浅色区域拉成噪点；CLAHE 按局部窗口做，
      白底还是白的，暗部细节才提。

    ★ 只对 RGB 做，alpha 原样保留 —— 改 alpha 会破坏"主体在哪"这个信息。
    """
    try:
        import cv2
        import numpy as np
        rgb = np.array(img.convert("RGB"))
        lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB)
        l, a, b = cv2.split(lab)
        l = cv2.createCLAHE(clipLimit=clip_limit, tileGridSize=(8, 8)).apply(l)
        rgb = cv2.cvtColor(cv2.merge([l, a, b]), cv2.COLOR_LAB2RGB)
        out = Image.fromarray(rgb)
    except Exception:
        out = img.convert("RGB")
    out = out.filter(ImageFilter.UnsharpMask(radius=1.5, percent=int(amount * 100), threshold=2))
    result = out.convert("RGBA")
    result.putalpha(img.split()[-1])
    return result


def _fade_mirror(img: Image.Image, min_ncc: float = 0.85) -> tuple[Image.Image, dict | None]:
    """把"地面镜面倒影"软擦掉（2026-12-09）。

    为什么需要：出图侧即使写了 white background，SD 仍常画一块反光地面；
    2mini 会把倒影当成实体。实测潜艇那张：镜像轴 y=259／NCC 0.918，
    重建出来机身下面多一个和机身一样长的大圆盘，trim/pose 都判不出来
    （圆盘三角形只占 1.1%，低于"底部尖峰"阈值）。

    做法：在 alpha 里找一条水平对称轴（下半段 ≈ 上半段的镜像），
    沿轴做**渐隐**（不是硬裁 —— 硬裁会留一条直边，模型会把直边重建成方形底板）。
    """
    if img.mode != "RGBA":
        return img, None
    alpha = np.asarray(img.getchannel("A"), dtype=np.uint8)
    ys, xs = np.where(alpha > 16)
    if len(ys) < 200:
        return img, None
    top, bot = int(ys.min()), int(ys.max())
    h = bot - top + 1
    if h < 80 or h > alpha.shape[0] * 0.98:
        return img, None
    gray = np.asarray(img.convert("L"), dtype=np.float32) / 255.0
    mask = alpha > 128
    # 主判据：**轮廓宽度**的上下对称（倒影的剪影几乎是主体的镜像）。
    # 实测潜艇那张：宽度 NCC 0.987 命中的正是水线；亮度 NCC 只有 0.53
    # （倒影被压暗了），所以亮度不能当主判据。
    width = mask.sum(axis=1).astype(np.float32)
    best, best_y = 0.0, None
    for y in range(top + int(h * 0.35), top + int(h * 0.90)):
        k = min(y - top, bot - y, int(h * 0.25))
        if k < 15:
            continue
        p = width[y - k:y][::-1]
        q = width[y:y + k]
        p = p - p.mean(); q = q - q.mean()
        denom = (np.linalg.norm(p) * np.linalg.norm(q)) or 1e-6
        ncc = float(p @ q) / denom
        if ncc > best:
            best, best_y = ncc, y
    if best_y is None or best < min_ncc:
        return img, {"ncc": round(best, 3), "axis": None}
    band = max(6, int(h * 0.08))
    ramp = np.ones(alpha.shape[0], dtype=np.float32)
    ramp[best_y:] = 0.0
    y0 = max(0, best_y - band)
    ramp[y0:best_y] = np.linspace(1.0, 0.0, best_y - y0, endpoint=False, dtype=np.float32)
    new_alpha = (alpha.astype(np.float32) * ramp[:, None]).astype(np.uint8)
    out = img.copy()
    out.putalpha(Image.fromarray(new_alpha))
    return out, {"ncc": round(best, 3), "axis": int(best_y),
                 "removed_rows": int((ramp < 0.5).sum())}


def prepare(img_path: str, out_path: str | None = None, size: int = 1024,
            do_remove_bg: bool = True, do_sharpen: bool = True,
            do_enhance: bool = True, clean_fragments: bool = False,
            require_foreground: bool = False) -> dict:
    """跑完整预处理，返回 {ok, path, steps, before, after}。

    任何一步失败都降级继续 —— 建模不能因为预处理失败就中断。
    """
    src = Path(img_path)
    if not src.exists():
        return {"ok": False, "error": f"图片不存在: {img_path}"}

    steps = []
    with Image.open(src) as original:
        img = ImageOps.exif_transpose(original).convert("RGBA")
    before = img.size

    if do_remove_bg and img.getextrema()[-1][0] >= 250:
        got = _remove_bg(img)
        if np.array(got.split()[-1]).min() < 250:
            img = got
            steps.append("去背景")
        else:
            steps.append("去背景（无变化）")

    if require_foreground and img.getextrema()[-1][0] >= 250:
        return {"ok": False, "error": "无法分离背景，请检查去背景模型或上传透明 PNG"}
    if clean_fragments:
        from scipy.ndimage import label
        alpha = np.asarray(img.getchannel("A"))
        labels, count = label(alpha > 16, structure=np.ones((3, 3), dtype=int))
        if not count:
            return {"ok": False, "error": "图片中没有可识别的主体"}
        if count > 1:
            areas = np.bincount(labels.ravel())
            main = np.argmax(areas[1:]) + 1
            remove = (labels != 0) & (labels != main) & (areas[labels] < max(16, areas[main] * 0.01))
            if remove.any():
                img.putalpha(Image.fromarray(np.where(remove, 0, alpha).astype(np.uint8)))
                steps.append("清除孤立小碎片")

    # ★ 2026-12-09：去背景之后、紧裁之前，把地面镜面倒影软擦掉。
    #   放在 rembg 之后是因为这时才有可信的 alpha；放在紧裁之前是因为
    #   倒影会把 bbox 拉到图片下半部分，裁出来的主体偏小。
    faded, _mirror = _fade_mirror(img)
    if _mirror and _mirror.get("axis") is not None:
        img = faded
        steps.append(f"擦除地面倒影（镜像轴 y={_mirror['axis']}，NCC {_mirror['ncc']}）")

    cropped = _tight_crop(img)
    if cropped.size != img.size:
        img = cropped
        steps.append(f"紧裁 {before[0]}×{before[1]} → {img.width}×{img.height}")
    if img.size != (size, size):
        img = _square(img, size)
        steps.append(f"补方+缩放到 {size}²")

    if do_sharpen:
        img = _sharpen(img)
        steps.append("锐化")
    if do_enhance:
        img = _enhance_detail(img)
        steps.append("细节增强（CLAHE + 强锐化）")

    dst = Path(out_path) if out_path else src.with_name(src.stem + "_prep.png")
    img.save(dst)
    return {"ok": True, "path": str(dst), "steps": steps,
            "before": list(before), "after": list(img.size)}


def prepare_inplace(img_path: str, **kw) -> dict:
    """预处理后写回一个同目录的 `_prep.png`，原图不动。"""
    return prepare(img_path, **kw)
