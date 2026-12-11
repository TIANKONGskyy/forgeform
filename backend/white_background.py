"""Conservatively composite generated subjects on white, preserving originals."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

_prepare_lock = threading.Lock()
_preparing = False


def _prepare_model_in_background() -> None:
    """Existing installs can obtain the small optional model without blocking UI."""
    global _preparing
    with _prepare_lock:
        if _preparing:
            return
        _preparing = True

    def run():
        global _preparing
        try:
            helper = Path(__file__).resolve().parent.parent / 'tools' / 'fetch_foreground.py'
            subprocess.run([sys.executable, str(helper)], timeout=90, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except (OSError, subprocess.TimeoutExpired):
            pass
        finally:
            with _prepare_lock:
                _preparing = False

    threading.Thread(target=run, daemon=True, name='foreground-model-setup').start()


def _fit_white(img, alpha, pad_ratio: float = 0.08):
    """贴边兜底：按 alpha 轮廓裁切 → 留 8% 白边 → 贴回白底。

    贴边不等于主体不完整：按 mask bbox 裁下来、四周补白，主体不丢，白底也回来。
    """
    from PIL import Image
    import numpy as np

    a = np.asarray(alpha)
    ys, xs = np.where(a > 32)
    if ys.size == 0:
        return None
    y0, y1, x0, x1 = int(ys.min()), int(ys.max()), int(xs.min()), int(xs.max())
    w, h = img.size
    bw, bh = x1 - x0 + 1, y1 - y0 + 1
    if bw < w * 0.08 or bh < h * 0.08:
        return None
    pad = int(max(bw, bh) * pad_ratio)
    crop = img.crop((x0, y0, x1 + 1, y1 + 1))
    cw, ch = crop.size
    side = max(cw, ch) + pad * 2
    canvas = Image.new("RGBA", (side, side), (255, 255, 255, 255))
    canvas.alpha_composite(crop, ((side - cw) // 2, (side - ch) // 2))
    out = canvas.resize((w, h), Image.LANCZOS)
    arr = np.asarray(out.convert("RGB")).astype(np.int16)
    k = max(2, min(w, h) // 60)
    border = np.concatenate([arr[:k].reshape(-1, 3), arr[-k:].reshape(-1, 3),
                             arr[:, :k].reshape(-1, 3), arr[:, -k:].reshape(-1, 3)])
    if border.mean() < 246:
        return None
    return out.convert("RGB")


def composite_white(path: str) -> tuple[bool, str]:
    from PIL import Image
    import numpy as np

    src = Path(path)
    try:
        with Image.open(src) as original:
            img = original.convert("RGBA")
        alpha = np.asarray(img.getchannel("A"))
        if int(alpha.min()) >= 250:
            model_root = Path(os.environ.get("U2NET_HOME") or Path.home() / ".u2net")
            if not any((model_root / name).is_file() for name in ("u2netp.onnx", "u2net.onnx")):
                _prepare_model_in_background()
                return False, "本机缺少背景分离模型，已保留原图；正在后台尝试准备，成功后对后续图片生效"
            from .preprocess import _remove_bg
            img = _remove_bg(img)
            alpha = np.asarray(img.getchannel("A"))
        opaque = alpha > 32
        fraction = float(opaque.mean())
        h, w = alpha.shape
        patch = max(1, min(h, w) // 30)
        corners = (opaque[:patch, :patch], opaque[:patch, -patch:],
                   opaque[-patch:, :patch], opaque[-patch:, -patch:])
        if not 0.02 <= fraction <= 0.95 or any(float(c.mean()) > 0.2 for c in corners):
            return False, "主体分离不可靠，保留原图"
        edges = (opaque[0, :], opaque[-1, :], opaque[:, 0], opaque[:, -1])
        if any(float(edge.mean()) > 0.01 for edge in edges):
            fitted = _fit_white(img, alpha)
            if fitted is not None:
                fd2, name2 = tempfile.mkstemp(prefix=".forge-white-", suffix=".png", dir=src.parent)
                os.close(fd2)
                tmp2 = Path(name2)
                try:
                    fitted.save(tmp2, format="PNG")
                    original_path = src.with_name(src.stem + "_original.png")
                    if not original_path.exists():
                        shutil.copy2(src, original_path)
                    os.replace(tmp2, src)
                finally:
                    tmp2.unlink(missing_ok=True)
                return True, "主体贴边：已按轮廓裁切 + 白边补齐（原图已保留）"
            return False, "主体或附着物碰到画面边缘，可能不完整；保留原图，建议重新生成"
        # A detached tail/limb can pass the area and edge checks above.  We
        # cannot know whether separate objects are intentional, so do not
        # overwrite the source when a substantial second region is present.
        try:
            from scipy.ndimage import label
            labels, count = label(opaque, structure=np.ones((3, 3), dtype=np.uint8))
            if count > 1:
                sizes = np.bincount(labels.ravel())[1:]
                sizes.sort()
                largest, second = int(sizes[-1]), int(sizes[-2])
                if second >= max(80, int(largest * 0.015)):
                    return False, "主体或附着物可能分离，保留原图；建议检查后重新生成"
        except ImportError:
            return False, "无法验证主体是否分离，保留原图"
        canvas = Image.new("RGBA", img.size, (255, 255, 255, 255))
        canvas.alpha_composite(img)
        fd, name = tempfile.mkstemp(prefix=".forge-white-", suffix=".png", dir=src.parent)
        os.close(fd)
        tmp = Path(name)
        try:
            canvas.convert("RGB").save(tmp, format="PNG")
            # Keep the untouched image available if segmentation lost a detail.
            original_path = src.with_name(src.stem + "_original.png")
            if not original_path.exists():
                shutil.copy2(src, original_path)
            os.replace(tmp, src)
        finally:
            tmp.unlink(missing_ok=True)
        return True, "已分离主体并合成白底（原图已保留）"
    except Exception as exc:
        return False, f"白底处理不可用，保留原图：{type(exc).__name__}"
