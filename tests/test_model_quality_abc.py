# -*- coding: utf-8 -*-
"""A/B/C 三条"提升建模质量"改动的回归测试（2026-12-09）。

背景（真机）：
  · 潜艇参考图带镜面倒影 → 2mini 把倒影重建成一个和机身一样长的大圆盘；
  · 384 octree 以上产物会散成多块、不水密；
  · 出图侧"white background"压不住反光地面。
"""
from __future__ import annotations

import numpy as np
import trimesh
from PIL import Image, ImageDraw

from backend.preprocess import _fade_mirror


def _mirror_image(size=(120, 200)) -> Image.Image:
    """上半是"物体"，下半是它的垂直镜像 —— 模拟水线倒影。"""
    w, h = size
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    axis = h // 2
    d.ellipse([20, axis - 45, w - 20, axis + 5], fill=(120, 120, 120, 255))
    # 倒影：把上半部分翻下来
    top = img.crop((0, 0, w, axis))
    img.paste(top.transpose(Image.FLIP_TOP_BOTTOM), (0, axis))
    return img


def test_mirror_fade_finds_waterline_and_clears_reflection():
    img = _mirror_image()
    out, info = _fade_mirror(img)
    assert info and info.get("axis") is not None, info
    axis = info["axis"]
    assert 70 <= axis <= 120, f"水线判歪了：{axis}"
    alpha = np.asarray(out.getchannel("A"))
    below = alpha[axis + 5:]
    assert below.max() == 0, "水线以下必须完全透明（倒影要走掉）"
    assert alpha[: axis - 10].max() > 0, "水线以上不能被误擦"


def test_normal_object_is_untouched():
    """不是倒影的图（只有上半一个物体）不能被动。"""
    img = Image.new("RGBA", (120, 200), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rectangle([30, 40, 90, 120], fill=(200, 200, 200, 255))   # 不对称物体
    out, info = _fade_mirror(img)
    assert info is None or info.get("axis") is None
    assert np.array_equal(np.asarray(out.getchannel("A")), np.asarray(img.getchannel("A")))


def test_heal_fragments_keeps_main_body_and_makes_it_watertight(tmp_path):
    from backend.pipeline import _heal_fragments

    big = trimesh.creation.box(extents=(2, 2, 2))
    big = big.subdivide().subdivide()      # 面数过 200，才能验证"丢碎屑"的阈值
    tiny = trimesh.creation.box(extents=(0.05, 0.05, 0.05))
    tiny.apply_translation((3.0, 0.0, 0.0))
    mesh = trimesh.util.concatenate([big, tiny])
    path = tmp_path / "frag.glb"
    mesh.export(path)

    info = _heal_fragments(str(path))
    assert info.get("changed") is True, info
    assert info["components_in"] == 2
    assert info["kept"] == 1, "碎屑块应当被丢掉"
    assert info["watertight"] is True
    healed = trimesh.load(str(path), force="mesh")
    assert len(healed.split(only_watertight=False)) == 1
