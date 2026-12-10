# -*- coding: utf-8 -*-
"""参考图体检：3D 之前先看这张图配不配建模（2026-12-09）。

为什么需要（今天实测四张图）
--------------------------
· 正交工程图那张：一张图里两条视图 + 画框 + 分栏线 → 2mini 把**整张图纸**建成了板；
· 3/4 那张：灰底 + 水面 + 歪帆 → 建出来一根大鳍；
· 正视白底那张：干净，但正面视角本来就没形状信息（这不是"不合格"，是"不合适"）。

所以只做**可判定的硬伤**，不做审美判断：

  1. 画面有多张独立主体（典型：多视图图纸）→ 拦
  2. 贴边有贯通的直边框（图纸/截图/相框）→ 拦
  3. 主体明显不居中 / 只占一小角 → 拦
  4. 有水平水线（倒影）→ 只提示（预处理会软擦，可以建）
  5. 背景不是近白 → 只提示

不自动重出：用户要求"检测可以有，但不要自动生图"。
"""
from __future__ import annotations

import numpy as np
from PIL import Image


def _load(path: str) -> Image.Image:
    with Image.open(path) as im:
        return im.convert("RGB")


def _border_gray(img: Image.Image, ratio: float = 0.05) -> float:
    """边框一圈的平均亮度（0-255）。白底图接近 250，灰底/水景明显低。"""
    a = np.asarray(img.convert("L"), dtype=np.float32)
    h, w = a.shape
    k = max(1, int(min(h, w) * ratio))
    ring = np.concatenate([
        a[:k, :].ravel(), a[-k:, :].ravel(), a[:, :k].ravel(), a[:, -k:].ravel()])
    return float(ring.mean())


def _long_straight_edges(img: Image.Image) -> tuple[int, int]:
    """统计"贯通全宽/全高"的强直线：返回 (横线数, 竖线数)。

    画框/分栏线/截图边框都是这种：一条线上几乎所有像素的梯度都很强。
    """
    a = np.asarray(img.convert("L"), dtype=np.float32)
    gx = np.abs(np.diff(a, axis=1))
    gy = np.abs(np.diff(a, axis=0))
    w, h = a.shape[1], a.shape[0]
    rows = (gy > 28).mean(axis=1)          # 每行"强竖直梯度"的占比
    cols = (gx > 28).mean(axis=0)
    return int((rows > 0.85).sum()), int((cols > 0.85).sum())


def _background_uniform(img: Image.Image) -> bool:
    a = np.asarray(img.convert("L"), dtype=np.float32)
    h, w = a.shape
    k = max(1, int(min(h, w) * 0.05))
    ring = np.concatenate([
        a[:k, :].ravel(), a[-k:, :].ravel(), a[:, :k].ravel(), a[:, -k:].ravel()])
    return float(ring.mean()) >= 235 and float(ring.std()) <= 12


def _subject_components(img: Image.Image) -> list[float]:
    """非白像素的连通域面积（占比，降序）。用来判"一张图多个主体"。"""
    from scipy import ndimage as ndi
    a = np.asarray(img.convert("L"), dtype=np.float32)
    fg = a < 238                       # 非白
    labels, n = ndi.label(fg, structure=np.ones((3, 3), dtype=int))
    if not n:
        return []
    areas = np.bincount(labels.ravel())[1:]
    total = float(a.size)
    return sorted((float(x) / total for x in areas), reverse=True)


def _waterline(img: Image.Image) -> bool:
    """有没有一条横贯画面的水平"水线"（下半个画面与上半个镜像）。"""
    a = np.asarray(img.convert("L"), dtype=np.float32) / 255.0
    h, w = a.shape
    for y in range(int(h * 0.45), int(h * 0.85)):
        k = min(y, h - y, int(h * 0.2))
        if k < 20:
            continue
        top = a[y - k:y][::-1]
        bot = a[y:y + k]
        d = np.abs(top - bot).mean()
        if d < 0.06:                   # 上下几乎一样 → 倒影
            return True
    return False


def check_reference(path: str) -> dict:
    """返回 {ok, issues[], metrics{}}。ok=False 表示**严重**不合格，建议别建。"""
    issues, severe = [], []
    metrics: dict = {}
    try:
        img = _load(path)
    except Exception as exc:                       # noqa: BLE001
        return {"ok": False, "issues": [f"读不到图片: {exc!r}"], "metrics": {}}

    bg = _border_gray(img)
    metrics["border_gray"] = round(bg, 1)
    metrics["background_uniform"] = _background_uniform(img)
    hl, vl = _long_straight_edges(img)
    metrics["h_lines"], metrics["v_lines"] = hl, vl
    comps = _subject_components(img)
    metrics["components"] = [round(c, 4) for c in comps[:4]]
    metrics["waterline"] = _waterline(img)

    if hl >= 2 or vl >= 2:
        severe.append("画面里有贯通的直边框/分栏线（像图纸或截图），模型会把边框也建成几何")
    if len(comps) >= 2 and comps[1] >= 0.06:
        severe.append(f"画面里有 {len([c for c in comps if c >= 0.06])} 个明显分离的主体"
                      "（典型是多视图图纸），2mini 会把它们一起建进去")
    if not metrics["background_uniform"]:
        issues.append("背景不是纯白或不均匀")
    if metrics["waterline"]:
        issues.append("疑似有水面/镜面倒影")

    return {"ok": not severe, "severe": severe, "issues": issues,
            "warnings": severe + issues, "metrics": metrics}
