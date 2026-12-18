# -*- coding: utf-8 -*-
"""图片工坊（抠图 / 换背景 / 局部重绘）单测 + 可选真机测试。

真机测试默认跳过：RUN_IMAGE_WORKSHOP_LIVE=1 时跑（需要 ComfyUI 8188 与 birefnet/z_image 权重）。
"""
from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from backend import image_workshop as iw


def _sample(tmp_path):
    src = Image.new("RGB", (600, 400), (30, 120, 200))
    d = ImageDraw.Draw(src)
    d.ellipse((150, 80, 450, 320), fill=(220, 60, 40))
    img = tmp_path / "src.png"
    src.save(img)
    mask = Image.new("L", (600, 400), 0)
    dm = ImageDraw.Draw(mask)
    dm.rectangle((240, 150, 380, 280), fill=255)
    msk = tmp_path / "mask.png"
    mask.save(msk)
    return str(img), str(msk)


def test_prepare_pair_resizes_and_grows_mask(tmp_path):
    img, msk = _sample(tmp_path)
    pair = iw.prepare_pair(img, msk, max_side=512, grow=15, workdir=tmp_path / "work")
    assert pair["width"] % 8 == 0 and pair["height"] % 8 == 0
    assert max(pair["width"], pair["height"]) <= 512
    assert Path(pair["image"]).is_file() and Path(pair["mask"]).is_file()
    with Image.open(pair["image"]) as a, Image.open(pair["mask"]) as b:
        assert a.size == b.size == (pair["width"], pair["height"])
    assert pair["mask_coverage"] > pair["raw_coverage"] > 0
    assert pair["mask_coverage"] < 0.9


def test_prepare_pair_rejects_bad_size(tmp_path):
    img = tmp_path / "tiny.png"
    Image.new("RGB", (32, 32), (0, 0, 0)).save(img)
    msk = tmp_path / "m.png"
    Image.new("L", (32, 32), 0).save(msk)
    pair = iw.prepare_pair(img, msk, max_side=1024, grow=0, workdir=tmp_path)
    assert pair["width"] == 32 and pair["height"] == 32


def test_cutout_workflow_chain():
    wf = iw.build_cutout_workflow("src.png", "birefnet.safetensors")
    types = [n["class_type"] for n in wf.values()]
    assert types == ["LoadImage", "LoadBackgroundRemovalModel", "RemoveBackground",
                     "InvertMask", "JoinImageWithAlpha", "SaveImage"]
    assert wf["3"]["inputs"]["image"] == ["1", 0]
    assert wf["4"]["inputs"]["mask"] == ["3", 0]
    assert wf["5"]["inputs"]["alpha"] == ["4", 0]


class _FakeComfy:
    def _build_zimage_workflow(self, params):
        return {"prompt": {
            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "z.safetensors"}},
            "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": "q.safetensors"}},
            "3": {"class_type": "VAELoader", "inputs": {"vae_name": "ae.safetensors"}},
            "4": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["1", 0], "shift": 3}},
            "5": {"class_type": "CLIPTextEncode", "inputs": {"text": params["prompt"], "clip": ["2", 0]}},
            "6": {"class_type": "CLIPTextEncode", "inputs": {"text": params.get("negative_prompt", ""), "clip": ["2", 0]}},
            "7": {"class_type": "EmptySD3LatentImage", "inputs": {"width": 1024, "height": 1024}},
            "8": {"class_type": "KSampler", "inputs": {"model": ["4", 0], "positive": ["5", 0],
                                                         "negative": ["6", 0], "latent_image": ["7", 0],
                                                         "seed": 1, "steps": 8, "denoise": 1.0}},
            "9": {"class_type": "VAEDecode", "inputs": {"samples": ["8", 0], "vae": ["3", 0]}},
            "10": {"class_type": "SaveImage", "inputs": {"images": ["9", 0], "filename_prefix": "x"}},
        }}


class _FakePipe:
    config = {"models": {"image": {"z_image": {"checkpoint": "z.safetensors", "clip_l": "q.safetensors",
                                               "vae": "ae.safetensors", "steps": 8, "cfg": 1.0}}}}

    def __init__(self):
        self.comfy = _FakeComfy()


def test_zimage_masked_inpaint_workflow():
    wf = iw.build_zimage_inpaint_workflow(_FakePipe(), "src.png", "mask.png", "改这里", steps=8, seed=7)
    types = [n["class_type"] for n in wf.values()]
    assert types.count("LoadImage") == 2
    assert "InpaintModelConditioning" in types and "ImageToMask" in types
    assert "EmptySD3LatentImage" not in types
    ks = next(n for n in wf.values() if n["class_type"] == "KSampler")
    inp_id = next(k for k, n in wf.items() if n["class_type"] == "InpaintModelConditioning")
    assert ks["inputs"]["positive"] == [inp_id, 0]
    assert ks["inputs"]["negative"] == [inp_id, 1]
    assert ks["inputs"]["latent_image"] == [inp_id, 2]
    assert ks["inputs"]["denoise"] == 1.0 and ks["inputs"]["seed"] == 7 and ks["inputs"]["steps"] == 8
    lsrc = next(n for n in wf.values() if n["class_type"] == "LoadImage" and n["inputs"]["image"] == "src.png")
    assert lsrc


def test_replace_background_color_and_image(tmp_path):
    rgba = Image.new("RGBA", (200, 100), (0, 0, 0, 0))
    d = ImageDraw.Draw(rgba)
    d.rectangle((100, 0, 200, 100), fill=(220, 40, 40, 255))
    cut = tmp_path / "cut.png"
    rgba.save(cut)
    out = iw.replace_background(cut, tmp_path / "bg_color.png", color="#10a0c0")
    im = Image.open(out["path"]).convert("RGB")
    assert im.size == (200, 100)
    assert im.getpixel((10, 10)) == (16, 160, 192)
    assert im.getpixel((150, 50)) == (220, 40, 40)
    bg = Image.new("RGB", (50, 50), (0, 255, 0))
    bgp = tmp_path / "bg.png"
    bg.save(bgp)
    out2 = iw.replace_background(cut, tmp_path / "bg_img.png", bg_image=bgp)
    im2 = Image.open(out2["path"]).convert("RGB")
    assert im2.size == (200, 100)
    assert out2["background"] == "image"
    assert im2.getpixel((10, 10)) == (0, 255, 0)  # 背景图 cover 后铺满左侧透明区
    assert im2.getpixel((150, 50)) == (220, 40, 40)


def test_parse_color_fallback():
    assert iw._parse_color("#ff5a36") == (255, 90, 54)
    assert iw._parse_color("bad", default=(1, 2, 3)) == (1, 2, 3)


def test_upscale_workflow():
    wf = iw.build_upscale_workflow(None, "src.png")
    types = {n["class_type"] for n in wf.values()}
    assert {"LoadImage", "UpscaleModelLoader", "ImageUpscaleWithModel", "SaveImage"} <= types
    loader = next(n for n in wf.values() if n["class_type"] == "UpscaleModelLoader")
    assert loader["inputs"]["model_name"] == "RealESRGAN_x4plus.pth"
    up = next(n for n in wf.values() if n["class_type"] == "ImageUpscaleWithModel")
    assert up["inputs"]["upscale_model"][0] in wf
    assert up["inputs"]["image"][0] in wf
    save = next(n for n in wf.values() if n["class_type"] == "SaveImage")
    assert save["inputs"]["images"][0] == next(k for k, n in wf.items() if n["class_type"] == "ImageUpscaleWithModel")


@pytest.mark.skipif(os.environ.get("RUN_IMAGE_WORKSHOP_LIVE") != "1", reason="真机测试需 RUN_IMAGE_WORKSHOP_LIVE=1")
def test_live_cutout_inpaint(tmp_path):
    """真机：抠图 + 换背景 + 局部重绘（需 ComfyUI 8188 + birefnet/z_image 权重）。"""
    img, msk = _sample(tmp_path)
    cut = iw.cutout(img, tmp_path / "cut.png")
    assert cut["alpha_coverage"] > 0.05
    bg = iw.replace_background(cut["path"], tmp_path / "bg.png", color="#f2ede2")
    assert Path(bg["path"]).is_file()
    res = iw.inpaint(img, msk, "change the marked region to a green circle", tmp_path / "inp.png", steps=8)
    assert Path(res["path"]).is_file() and res["elapsed"] > 0
