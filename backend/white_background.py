"""Conservatively composite generated subjects on white, preserving originals."""
from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path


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
            if not (model_root / "u2net.onnx").is_file():
                return False, "本机未安装背景分离模型，保留原图"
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
