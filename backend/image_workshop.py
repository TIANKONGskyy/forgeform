# -*- coding: utf-8 -*-
"""图片工坊（旧创作空间内的新增创作能力）：抠图 / 换背景 / 局部重绘·消除。

设计（2026-12-18，参考 ComfyUI + 国内商业化软件）：
  · 全部走本机 ComfyUI（8188），不新增模型、不依赖云端；
  · 抠图：ComfyUI 原生 LoadBackgroundRemovalModel(birefnet) → RemoveBackground → InvertMask → JoinImageWithAlpha；
    实测 ~6s / 4.6GB / 透明 RGBA。
  · 局部重绘/消除：Z-Image Turbo 6B + InpaintModelConditioning（masked inpaint）；
    实测 8 步 ~18.6s（默认 z_image 原来静默忽略 mask 的路径已绕开，专用 masked 工作流）；
    FLUX 也可作兜底但 ~161s/24.6GB/83°C，不作为默认。
  · 换背景：BiRefNet 透明抠图 + PIL 合成纯色/上传背景（确定性、秒级）；生成式背景可后续用 inpaint 背景 mask（P1）。
  · 6GB 笔记本：抠图/换背景可试（BiRefNet 实测 4.6GB）；局部重绘 16.7GB 峰值 → 仅 V100/≥16GB 服务器；UI 标注。
"""
from __future__ import annotations

import copy
import random
import time
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageFilter

DEFAULT_NEGATIVE = "artifact, blurry, deformed, extra objects, text, watermark, low quality"
DEFAULT_ERASE_PROMPT = ("remove the marked object or defect, reconstruct a clean natural background, "
                        "seamless, photorealistic, keep everything outside the mask unchanged")
DEFAULT_INPAINT_PROMPT = ("edit only the marked region according to the instruction, keep everything outside "
                          "the mask unchanged, seamless, photorealistic")
MAX_SIDE = 1024


class WorkshopError(RuntimeError):
    """图片工坊业务错误（给 UI 可读提示）。"""


def _client(pipe=None):
    """拿到 ComfyUIClient：支持直接传 client、Pipeline(hybrid/comfy) 或 None。"""
    if pipe is not None:
        if hasattr(pipe, "_build_zimage_workflow"):
            return pipe
        c = getattr(pipe, "comfy", None)
        if c is not None and hasattr(c, "_build_zimage_workflow"):
            return c
        cc = getattr(c, "_comfy", None) if c is not None else None
        if cc is not None and hasattr(cc, "_build_zimage_workflow"):
            return cc
    else:
        # Pipeline 的 hybrid 后端也可能把请求路由到 direct；图片工坊固定走本机 ComfyUI。
        from backend.pipeline import Pipeline
        p = Pipeline()
        c = getattr(p, "comfy", None)
        if c is not None and hasattr(c, "_build_zimage_workflow"):
            return c
        cc = getattr(c, "_comfy", None) if c is not None else None
        if cc is not None:
            return cc
    import json
    from backend.env import CONFIG_FILE, normalize_config_paths
    from backend.comfy_client import ComfyUIClient
    cfg = json.loads(Path(CONFIG_FILE).read_text(encoding="utf-8-sig"))
    normalize_config_paths(cfg)
    return ComfyUIClient(cfg)


def _fit_dims(w: int, h: int, max_side: int = MAX_SIDE, multiple: int = 8) -> tuple[int, int]:
    w, h = int(w), int(h)
    if w <= 0 or h <= 0:
        raise WorkshopError("图片尺寸无效")
    scale = min(1.0, float(max_side) / max(w, h))
    nw, nh = int(round(w * scale)), int(round(h * scale))
    nw = max(multiple, (nw // multiple) * multiple)
    nh = max(multiple, (nh // multiple) * multiple)
    return nw, nh


def prepare_pair(image_path: str | Path, mask_path: str | Path, *,
                 max_side: int = MAX_SIDE, grow: int = 15,
                 workdir: str | Path | None = None) -> dict:
    """把原图/遮罩整理成 ComfyUI 可用的成对文件：尺寸对齐、8 的倍数、遮罩膨胀。

    返回 {image, mask, width, height, mask_coverage, raw_coverage}（临时文件路径）。
    遮罩：白色=重绘；grow 用 MaxFilter(grow) 膨胀（默认 15≈7px，参考 12/16 实测；不膨胀会残留边）。
    """
    workdir = Path(workdir or Path(image_path).parent)
    workdir.mkdir(parents=True, exist_ok=True)
    stamp = f"{int(time.time())}-{random.randint(1000, 9999)}"
    src = Image.open(image_path).convert("RGB")
    mask = Image.open(mask_path).convert("L")
    if mask.size != src.size:
        mask = mask.resize(src.size, Image.Resampling.NEAREST)
    w, h = _fit_dims(src.width, src.height, max_side=max_side)
    if (w, h) != src.size:
        src = src.resize((w, h), Image.Resampling.LANCZOS)
        mask = mask.resize((w, h), Image.Resampling.NEAREST)
    m = np.asarray(mask, dtype=np.uint8)
    mb = Image.fromarray(((m > 64).astype(np.uint8) * 255), mode="L")
    raw_cov = float((np.asarray(mb) > 128).mean())
    if grow and grow > 1:
        mb = mb.filter(ImageFilter.MaxFilter(int(grow)))
    cov = float((np.asarray(mb) > 128).mean())
    img_p = workdir / f"shop_src_{stamp}.png"
    msk_p = workdir / f"shop_mask_{stamp}.png"
    src.save(img_p, "PNG")
    mb.save(msk_p, "PNG")
    return {"image": str(img_p), "mask": str(msk_p), "width": w, "height": h,
            "mask_coverage": round(cov, 5), "raw_coverage": round(raw_cov, 5)}


# ── 工作流构建（独立函数便于单测，不依赖 GPU）────────────────────
def build_cutout_workflow(image_name: str, model_name: str = "birefnet.safetensors",
                          prefix: str = "ai_workshop_cutout") -> dict:
    return {
        "1": {"class_type": "LoadImage", "inputs": {"image": image_name}},
        "2": {"class_type": "LoadBackgroundRemovalModel", "inputs": {"bg_removal_name": model_name}},
        "3": {"class_type": "RemoveBackground", "inputs": {"bg_removal_model": ["2", 0], "image": ["1", 0]}},
        "4": {"class_type": "InvertMask", "inputs": {"mask": ["3", 0]}},
        "5": {"class_type": "JoinImageWithAlpha", "inputs": {"image": ["1", 0], "alpha": ["4", 0]}},
        "6": {"class_type": "SaveImage", "inputs": {"images": ["5", 0], "filename_prefix": prefix}},
    }


def build_zimage_inpaint_workflow(pipe, src_name: str, mask_name: str, prompt: str, *,
                                  negative: str = "", steps: int = 8, seed: int = -1,
                                  prefix: str = "ai_workshop_inpaint", denoise: float = 1.0) -> dict:
    """Z-Image Turbo + InpaintModelConditioning 的 masked inpaint 工作流。

    背景：`ComfyUIClient.build_workflow('image', params)` 的 z_image 分支只认 reference_image，
    会静默忽略 init_image+mask_file（2026-12-18 实测：10 节点纯文生图，无 LoadImage/mask）。
    这里复用 `_build_zimage_workflow` 的 loader 链，再把 latent 替换成
    LoadImage(src)+LoadImage(mask)+ImageToMask+InpaintModelConditioning，KSampler denoise=1.0。
    实测 8 步 ~18.6s（1024²，V100）。
    """
    client = _client(pipe)
    config = getattr(pipe, "config", None) if pipe is not None and hasattr(pipe, "config") else None
    if not isinstance(config, dict):
        config = getattr(client, "config", {}) or {}
    cfg = copy.deepcopy((config.get("models") or {}).get("image", {}).get("z_image") or {})
    if not cfg.get("checkpoint"):
        raise WorkshopError("config 里没有 z_image 模型配置")
    if seed is None or seed < 0:
        seed = random.randint(0, 2 ** 32 - 1)
    base = client._build_zimage_workflow({
        "model_config": cfg, "model_key": "z_image", "prompt": prompt,
        "negative_prompt": negative or DEFAULT_NEGATIVE, "steps": int(steps or cfg.get("steps", 8)),
        "seed": int(seed), "width": 1024, "height": 1024,
    })
    wf = copy.deepcopy(base["prompt"])
    by_type: dict[str, list[str]] = {}
    for nid, node in wf.items():
        if isinstance(node, dict):
            by_type.setdefault(str(node.get("class_type")), []).append(nid)
    ksamplers = by_type.get("KSampler") or []
    vaes = by_type.get("VAELoader") or []
    empties = by_type.get("EmptySD3LatentImage") or []
    if not ksamplers or not vaes:
        raise WorkshopError("Z-Image 工作流缺少 KSampler/VAELoader，无法改为局部重绘")
    ks = ksamplers[0]
    vae = vaes[0]
    ks_in = wf[ks]["inputs"]
    pos_ref = ks_in.get("positive")
    neg_ref = ks_in.get("negative")
    if not pos_ref or not neg_ref:
        raise WorkshopError("Z-Image 工作流缺少正向/负向条件")
    nid = max([int(k) for k in wf.keys() if str(k).isdigit()] or [0]) + 1

    def add(class_type: str, inputs: dict) -> str:
        nonlocal nid
        key = str(nid)
        wf[key] = {"class_type": class_type, "inputs": inputs}
        nid += 1
        return key

    load_src = add("LoadImage", {"image": src_name})
    load_mask = add("LoadImage", {"image": mask_name})
    to_mask = add("ImageToMask", {"image": [load_mask, 0], "channel": "red"})
    inp = add("InpaintModelConditioning", {
        "positive": pos_ref, "negative": neg_ref, "vae": [vae, 0],
        "pixels": [load_src, 0], "mask": [to_mask, 0], "noise_mask": True,
    })
    ks_in["positive"] = [inp, 0]
    ks_in["negative"] = [inp, 1]
    ks_in["latent_image"] = [inp, 2]
    ks_in["denoise"] = max(0.05, min(1.0, float(denoise)))
    ks_in["seed"] = int(seed)
    ks_in["steps"] = int(steps or cfg.get("steps", 8))
    for e in empties:
        wf.pop(e, None)
    for s in by_type.get("SaveImage") or []:
        wf[s]["inputs"]["filename_prefix"] = prefix
    return wf


# ── ComfyUI 执行 ─────────────────────────────────────────────────
def _submit_and_download(client, workflow: dict, out_path: Path, *, timeout: int = 300,
                         prefix: str = "") -> dict:
    t0 = time.time()
    pid = client.submit_workflow({"prompt": workflow}, stage="image")
    result = client.wait_for_completion(pid, timeout=timeout, thermal_guard=True)
    outputs = (result or {}).get("outputs", {}) or {}
    url = client.get_result_image(outputs, stage="image")
    if not url:
        raise WorkshopError("ComfyUI 未返回图片结果（可能任务失败/超时）")
    import requests
    resp = requests.get(url, timeout=90)
    if resp.status_code != 200:
        raise WorkshopError(f"下载 ComfyUI 结果失败 HTTP {resp.status_code}")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(resp.content)
    return {"path": str(out_path), "elapsed": round(time.time() - t0, 2), "prompt_id": pid}


def cutout(image_path: str | Path, out_path: str | Path, *, pipe=None, timeout: int = 180) -> dict:
    """抠图 → 透明底 PNG。返回 {path, elapsed, alpha_coverage}。"""
    client = _client(pipe)
    out_path = Path(out_path)
    tmp_dir = out_path.parent
    tmp_dir.mkdir(parents=True, exist_ok=True)
    up = client.upload_image(str(image_path), stage="image")
    # 取当前可用的 bg removal 模型名（默认 birefnet.safetensors）
    model_name = "birefnet.safetensors"
    try:
        import requests as _rq
        info = _rq.get(f"{client.comfyui_url}/object_info/LoadBackgroundRemovalModel", timeout=8).json()
        opts = (info.get("LoadBackgroundRemovalModel", {}).get("input", {}).get("required", {})
                .get("bg_removal_name", [None, {}])[1].get("options") or [])
        if opts:
            model_name = opts[0]
    except Exception:
        pass
    wf = build_cutout_workflow(up, model_name=model_name)
    res = _submit_and_download(client, wf, out_path, timeout=timeout, prefix="ai_workshop_cutout")
    try:
        im = Image.open(out_path)
        a = np.asarray(im.convert("RGBA"))[:, :, 3]
        alpha_cov = round(float((a > 128).mean()), 4)
        res.update({"mode": im.mode, "size": list(im.size), "alpha_coverage": alpha_cov})
    except Exception:
        alpha_cov = None
    if alpha_cov is not None and alpha_cov < 0.002:
        raise WorkshopError("抠图失败：几乎没有前景（换一张主体清晰的图）")
    return res


def white_preview(rgba_path: str | Path, out_path: str | Path, bg=(255, 255, 255)) -> str:
    """把透明 PNG 合成到纯色底，供预览/3D 预处理/下载。"""
    rgba = Image.open(rgba_path).convert("RGBA")
    canvas = Image.new("RGBA", rgba.size, tuple(bg) + (255,))
    canvas.alpha_composite(rgba)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    canvas.convert("RGB").save(out, "PNG")
    return str(out)


def replace_background(cutout_path: str | Path, out_path: str | Path, *,
                       color: str = "#f2ede2", bg_image: str | Path | None = None) -> dict:
    """透明抠图 + 纯色/上传背景（cover 裁切）→ RGB PNG。"""
    rgba = Image.open(cutout_path).convert("RGBA")
    w, h = rgba.size
    if bg_image and Path(bg_image).is_file():
        bg = Image.open(bg_image).convert("RGB")
        scale = max(w / bg.width, h / bg.height)
        nw, nh = max(1, int(round(bg.width * scale))), max(1, int(round(bg.height * scale)))
        bg = bg.resize((nw, nh), Image.Resampling.LANCZOS)
        left, top = (nw - w) // 2, (nh - h) // 2
        bg = bg.crop((left, top, left + w, top + h))
        canvas = bg.convert("RGBA")
        source = "image"
    else:
        col = _parse_color(color)
        canvas = Image.new("RGBA", (w, h), col + (255,))
        source = "color"
    canvas.alpha_composite(rgba)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    canvas.convert("RGB").save(out, "PNG")
    return {"path": str(out), "background": source, "size": [w, h]}


def _parse_color(value: str, default=(242, 237, 226)) -> tuple[int, int, int]:
    s = str(value or "").strip()
    if s.startswith("#"):
        s = s[1:]
    if len(s) == 6:
        try:
            return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
        except Exception:
            pass
    return default


def inpaint(image_path: str | Path, mask_path: str | Path, prompt: str, out_path: str | Path, *,
            erase: bool = False, steps: int = 8, seed: int = -1, grow: int = 15,
            max_side: int = MAX_SIDE, pipe=None, timeout: int = 300, denoise: float = 1.0) -> dict:
    """Z-Image masked inpaint（局部重绘/消除）。返回 {path, elapsed, mask_coverage, ...}。"""
    client = _client(pipe)
    out_path = Path(out_path)
    tmp_dir = out_path.parent / "_shop_tmp"
    pair = prepare_pair(image_path, mask_path, max_side=max_side, grow=grow, workdir=tmp_dir)
    if pair["mask_coverage"] < 0.0005:
        raise WorkshopError("遮罩太小：请在图上涂抹要重绘/消除的区域")
    text = str(prompt or "").strip() or (DEFAULT_ERASE_PROMPT if erase else DEFAULT_INPAINT_PROMPT)
    up_src = client.upload_image(pair["image"], stage="image")
    up_mask = client.upload_image(pair["mask"], stage="image")
    wf = build_zimage_inpaint_workflow(client, up_src, up_mask, text, negative=DEFAULT_NEGATIVE,
                                       steps=steps, seed=seed, denoise=denoise)
    res = _submit_and_download(client, wf, out_path, timeout=timeout, prefix="ai_workshop_inpaint")
    res.update({"mask_coverage": pair["mask_coverage"], "raw_coverage": pair["raw_coverage"],
                "width": pair["width"], "height": pair["height"], "steps": steps,
                "denoise": denoise,
                "model": "z_image_turbo_int8_v2", "prompt": text})
    return res


def build_upscale_workflow(client, src_name: str, model_name: str = "RealESRGAN_x4plus.pth") -> dict:
    """ComfyUI 原生放大链：LoadImage → UpscaleModelLoader → ImageUpscaleWithModel → SaveImage。"""
    return {
        "1": {"class_type": "LoadImage", "inputs": {"image": src_name}},
        "2": {"class_type": "UpscaleModelLoader", "inputs": {"model_name": model_name}},
        "3": {"class_type": "ImageUpscaleWithModel",
              "inputs": {"upscale_model": ["2", 0], "image": ["1", 0]}},
        "4": {"class_type": "SaveImage", "inputs": {"images": ["3", 0], "filename_prefix": "ai_workshop_upscale"}},
    }


def upscale(image_path: str | Path, out_path: str | Path, *, max_side: int = 2048,
            model_name: str = "RealESRGAN_x4plus.pth", pipe=None, timeout: int = 420) -> dict:
    """高清放大（RealESRGAN ×4；输出超过 max_side 时 LANCZOS 回缩到 max_side）。"""
    t0 = time.time()
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    client = _client(pipe)
    up = client.upload_image(str(image_path), stage="image")
    wf = build_upscale_workflow(client, up, model_name=model_name)
    res = _submit_and_download(client, wf, out_path, timeout=timeout, prefix="ai_workshop_upscale")
    im = Image.open(out_path)
    src_im = Image.open(image_path)
    sw, sh = src_im.size
    w, h = im.size
    if max_side and max(w, h) > int(max_side):
        r = float(max_side) / float(max(w, h))
        im = im.resize((max(1, int(round(w * r))), max(1, int(round(h * r)))), Image.Resampling.LANCZOS)
        im.save(out_path, "PNG")
        w, h = im.size
    res.update({"source_width": sw, "source_height": sh, "width": w, "height": h,
                "scale": round(max(w / max(sw, 1), h / max(sh, 1)), 2), "model": model_name,
                "max_side": int(max_side or 0), "elapsed": round(time.time() - t0, 2)})
    return res


def make_sticker(image: Any, out_path: Any, border: int = 14, color: str = "#ffffff") -> dict:
    """透明贴纸/表情包：BiRefNet 抠图 + 白色描边 + 透明底 PNG（P0-3 模板用）。

    描边 = alpha 膨胀（MaxFilter），把原图垫在白色描边层之上；裁到 alpha 包围盒（留 2px）。
    """
    t0 = time.time()
    src, out = Path(image), Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    b = max(2, min(64, int(border or 14)))
    tmp = out.parent / f"_sticker_cut_{int(time.time() * 1000)}.png"
    try:
        r = cutout(src, tmp)
        rgba = Image.open(tmp).convert("RGBA")
        pad = b + 2
        canvas = Image.new("RGBA", (rgba.width + 2 * pad, rgba.height + 2 * pad), (0, 0, 0, 0))
        canvas.paste(rgba, (pad, pad))
        alpha = canvas.getchannel("A")
        dil = alpha.filter(ImageFilter.MaxFilter(2 * b + 1))
        c = str(color or "#ffffff").strip()
        try:
            rgb = tuple(int(c[i:i + 2], 16) for i in (1, 3, 5)) if c.startswith("#") and len(c) == 7 else (255, 255, 255)
        except Exception:
            rgb = (255, 255, 255)
        edge = Image.new("RGBA", canvas.size, (*rgb, 0))
        edge.putalpha(dil)
        im = Image.alpha_composite(edge, canvas)
        bb = im.getchannel("A").getbbox()
        if bb:
            im = im.crop((max(0, bb[0] - 2), max(0, bb[1] - 2),
                          min(im.width, bb[2] + 2), min(im.height, bb[3] + 2)))
        im.save(out, "PNG")
        cov = float((np.asarray(im.getchannel("A")) > 8).mean())
        return {"path": str(out), "elapsed": round(time.time() - t0, 2), "border_px": b,
                "width": int(im.width), "height": int(im.height),
                "alpha_coverage": round(cov, 4), "cutout_elapsed": r.get("elapsed")}
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass


def availability() -> dict:
    """给 UI/诊断用：ComfyUI 是否在线、可用能力与硬件门槛（无 GPU 探测）。"""
    out = {"ok": False, "cutout": False, "inpaint": False, "replace_bg": True, "upscale": False,
           "notes": ["局部重绘峰值约 16.7GB 显存 → 仅 V100/≥16GB 服务器；6GB 笔记本不建议"]}
    try:
        from backend.env import COMFYUI_DIR
        from pathlib import Path as _P
        for n in ("background_removal/birefnet.safetensors",):
            out["cutout"] = (_P(COMFYUI_DIR) / "models" / n).is_file()
        out["upscale"] = (_P(COMFYUI_DIR) / "models" / "upscale_models" / "RealESRGAN_x4plus.pth").is_file()
        for n in ("diffusion_models/z_image_turbo_int8_v2.safetensors", "text_encoders/qwen_3_4b_fp8_mixed.safetensors", "vae/ae.safetensors"):
            if not (_P(COMFYUI_DIR) / "models" / n).is_file():
                out["inpaint"] = False
                break
        else:
            out["inpaint"] = True
        import requests
        r = requests.get("http://127.0.0.1:8188/system_stats", timeout=3)
        out["ok"] = r.status_code == 200
    except Exception as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"
    return out


__all__ = ["WorkshopError", "prepare_pair", "build_cutout_workflow", "build_zimage_inpaint_workflow",
           "cutout", "white_preview", "replace_background", "make_sticker", "inpaint", "availability",
           "build_upscale_workflow", "upscale",
           "DEFAULT_ERASE_PROMPT", "DEFAULT_INPAINT_PROMPT"]
