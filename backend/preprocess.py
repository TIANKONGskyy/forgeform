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


def _recover_bright_subject(source: Image.Image, cutout: Image.Image) -> tuple[Image.Image, bool]:
    """Repair a weak segmentation of a light object on a near-white studio backdrop.

    Only use an independently connected color silhouette that agrees with
    the confident mask in both directions. Never infer content from an
    uploaded alpha channel or fill arbitrary holes in a model.
    """
    if source.size != cutout.size or min(source.size) < 80:
        return cutout, False
    rgb = np.asarray(source.convert("RGB"))
    k = max(1, min(source.size) // 32)
    edge = np.concatenate([band.reshape(-1, 3) for band in
                           (rgb[:k], rgb[-k:], rgb[:, :k], rgb[:, -k:])])
    bg = np.median(edge, axis=0).astype(np.int16)
    if bg.min() < 245 or np.percentile(np.abs(edge - bg), 98) > 4:
        return cutout, False

    alpha = np.asarray(cutout.getchannel("A"))
    confident = alpha >= 180
    if confident.sum() < alpha.size * 0.02:
        return cutout, False
    from scipy import ndimage as ndi
    diff = np.max(np.abs(rgb.astype(np.int16) - bg), axis=2)
    labels, count = ndi.label(diff > 8)
    if not count:
        return cutout, False
    main = labels == (np.argmax(np.bincount(labels.ravel())[1:]) + 1)
    if (main[confident].mean() < 0.9 or (alpha[main] > 5).mean() < 0.92
            or np.median(diff[main]) > 80):
        return cutout, False

    # Ignore boundary antialiasing and tiny shadows. Recovery needs a
    # substantial, bright, under-segmented region inside the subject.
    interior = ndi.binary_erosion(main, iterations=max(2, k // 5))
    weak = interior & (alpha < 128) & (alpha > 5) & (diff < 100)
    if weak.sum() < main.sum() * 0.015:
        return cutout, False
    # Tiny fully transparent breaks can remain inside an otherwise
    # continuous stalk. Accept those only with stronger color evidence.
    restore = main & ((alpha > 5) | (diff > 16)) & (diff < 100)
    matte = Image.fromarray(restore.astype(np.uint8) * 255).filter(ImageFilter.GaussianBlur(0.8))
    # rembg may return pre-multiplied RGB, which would leave a black band
    # if only the opacity was restored.
    repaired = Image.composite(source.convert("RGBA"), cutout, matte)
    return repaired, True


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


def _reflection_axis(img: Image.Image, min_ncc: float = 0.85) -> tuple[int, float] | None:
    """Look for a mirrored silhouette below a real contact line.

    A similar rate of change in two short width profiles is not enough:
    stems and legs often taper in both directions. Compare the whole visible
    reflection in image coordinates, and require independent evidence of a
    separation, a contact point or a change in opacity/brightness.
    """
    original_height = img.height
    if max(img.size) > 640:
        img = img.copy()
        img.thumbnail((640, 640), Image.Resampling.BILINEAR)
    rgba = np.asarray(img.convert("RGBA"))
    alpha = rgba[:, :, 3]
    if alpha.min() < 250:
        mask = alpha > 32
    else:
        # QC may run before background removal. Only infer a mask when the
        # border is uniform, never from two matching bands of empty background.
        rgb = rgba[:, :, :3].astype(np.int16)
        edge = np.concatenate((rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]))
        bg = np.median(edge, axis=0)
        if np.percentile(np.abs(edge - bg), 90) > 16:
            return None
        mask = np.max(np.abs(rgb - bg), axis=2) > 22

    width = mask.sum(axis=1).astype(np.float32)
    rows = np.flatnonzero(width > max(1, width.max() * 0.015))
    if not len(rows) or width.sum() < 200:
        return None
    top, end = int(rows[0]), int(rows[-1]) + 1
    height = end - top
    if height < 80 or height > img.height * 0.98:
        return None
    best = None
    best_score = 0.0
    # A floor reflection cannot be taller than the object it mirrors.
    # Tolerate a couple of antialiased rows and a partial reflection.
    start = max(top + height // 2 - 2, int(img.height * 0.43))
    for y in range(start, end - max(14, int(height * 0.18))):
        k = min(y - top, end - y)
        p, q = width[y-k:y][::-1], width[y:y+k]
        if min(p.sum(), q.sum()) < 100:
            continue
        # Width at the seam must not be the broadest part of a rounded
        # object. A real change in opacity/brightness can also mark a plane.
        near = min(p[0], q[0])
        gap = max(p[0], q[0]) <= 1
        neck = max(p[0], q[0]) < 0.82 * min(p.max(), q.max())
        overlap = mask[y-1] & mask[y]
        seam = False
        if near >= 5 and overlap.sum() >= near * 0.7:
            delta = np.abs(rgba[y-1, overlap].astype(np.int16) - rgba[y, overlap])
            seam = np.median(delta.max(axis=1)) >= 24
        if not (gap or neck or seam):
            continue
        a, b = p - p.mean(), q - q.mean()
        denom = float(np.linalg.norm(a) * np.linalg.norm(b))
        if denom <= 1e-6:
            continue
        ncc = float(a @ b) / denom
        if ncc < min_ncc:
            continue
        # Unlike NCC, pixel overlap distinguishes a cap from a thin stalk
        # and rejects similarly shaped parts at different x positions.
        shared = np.count_nonzero(mask[y-k:y][::-1] & mask[y:y+k])
        iou = shared / float(p.sum() + q.sum() - shared)
        if iou < 0.78:
            continue
        # With no color/alpha break, only accept nearly identical outlines
        # that contract into a distinct point of contact on both sides.
        if not (gap or seam) and (iou < 0.96 or ncc < 0.97 or
                                 near > 0.76 * min(p.max(), q.max())):
            continue
        score = iou * ncc
        if score > best_score:
            best_score = score
            best = (round(y * original_height / img.height), round(min(1.0, ncc), 3))
    return best


def _fade_mirror(img: Image.Image, min_ncc: float = 0.85) -> tuple[Image.Image, dict | None]:
    """Fade only the reflected side. Never erase pixels above the contact line."""
    if img.mode != "RGBA" or img.getchannel("A").getextrema()[0] >= 250:
        return img, None
    match = _reflection_axis(img, min_ncc)
    if match is None:
        return img, None
    axis, ncc = match
    alpha = np.asarray(img.getchannel("A"), dtype=np.float32)
    band = max(2, min(5, img.height // 70))
    ramp = np.clip(1 - (np.arange(len(alpha)) - axis + 1) / band, 0, 1)
    faded = (alpha * ramp[:, None]).astype(np.uint8)
    out = img.copy()
    out.putalpha(Image.fromarray(faded))
    removed = np.count_nonzero(np.any((alpha > 16) & (faded <= 16), axis=1))
    return out, {"ncc": ncc, "axis": axis, "removed_rows": int(removed)}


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
            img, recovered = _recover_bright_subject(img, got)
            steps.append("去背景")
            if recovered:
                steps.append("恢复白底浅色主体的低透明度区域")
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
