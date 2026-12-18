# -*- coding: utf-8 -*-
"""ComfyUI 工作流 JSON（P1，2026-12-18）：导出本机模板工作流 + 运行导入的 API 格式工作流。

参考 ComfyUI 的「模板即 JSON」：
  · 导出：抠图（BiRefNet）/ 高清放大（RealESRGAN ×4）/ Z-Image 文生图 → ComfyUI API 格式 JSON（可直接拖进 ComfyUI）；
  · 运行：导入 ComfyUI API 格式 JSON（UI 格式请先在 ComfyUI 里 Save (API Format)）；把第一个 LoadImage 换成输入图，
    提交本机 8188，取回图片输出。当前只支持图片输出工作流；只运行你信任的本地工作流。
"""
from __future__ import annotations

import copy
import json
import time
from pathlib import Path

import requests

from . import image_workshop as iw


class WorkflowError(RuntimeError):
    """ComfyUI 工作流业务错误（UI 可读）。"""


def normalize_workflow(obj) -> dict:
    """接受原始节点 dict 或 {"prompt": {...}}；返回节点 dict。"""
    if isinstance(obj, str):
        try:
            obj = json.loads(obj)
        except Exception as exc:
            raise WorkflowError(f"工作流 JSON 解析失败：{exc}")
    if not isinstance(obj, dict):
        raise WorkflowError("工作流需为 JSON 对象（API 格式：{节点id: {class_type, inputs}}）")
    wf = obj.get("prompt") if isinstance(obj.get("prompt"), dict) else obj
    nodes = {k: v for k, v in wf.items() if isinstance(v, dict) and v.get("class_type")}
    if not nodes:
        raise WorkflowError("不是 ComfyUI API 格式工作流（缺少 class_type 节点）；"
                            "请在 ComfyUI 用 Save (API Format) 导出")
    return copy.deepcopy(nodes)


def export_workflow(kind: str, prompt: str = "") -> dict:
    """导出工作流（ComfyUI API 格式节点 dict）。kind: cutout / upscale / image。"""
    kind = str(kind or "").strip().lower()
    if kind == "cutout":
        return iw.build_cutout_workflow("input.png")
    if kind == "upscale":
        return iw.build_upscale_workflow(None, "input.png")
    if kind == "image":
        client = iw._client()
        cfg = copy.deepcopy(((getattr(client, "config", {}) or {}).get("models") or {}).get("image", {}).get("z_image") or {})
        if not cfg.get("checkpoint"):
            raise WorkflowError("config 里没有 z_image 模型配置，无法导出文生图工作流")
        base = client._build_zimage_workflow({
            "model_config": cfg, "model_key": "z_image",
            "prompt": (prompt or "a cute ceramic mug on a light table, soft studio lighting, clean background, high detail").strip(),
            "negative_prompt": iw.DEFAULT_NEGATIVE, "steps": int(cfg.get("steps", 8)),
            "seed": 1, "width": 1024, "height": 1024,
        })
        return normalize_workflow(base)
    raise WorkflowError(f"未知导出类型：{kind}（可选 cutout / upscale / image）")


def save_workflow(kind: str, out_dir: str | Path, *, prompt: str = "", name: str = "") -> dict:
    wf = export_workflow(kind, prompt=prompt)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    safe = name or f"comfy_{kind}_{time.strftime('%Y%m%d-%H%M%S')}.json"
    if not safe.endswith(".json"):
        safe += ".json"
    p = out / safe
    p.write_text(json.dumps(wf, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"kind": kind, "path": str(p), "nodes": len(wf), "classes": sorted({n.get("class_type") for n in wf.values()})}


def run_workflow(workflow, *, image_path: str | Path | None = None, out_path: str | Path,
                 timeout: int = 420, prefix: str = "") -> dict:
    """运行 ComfyUI API 工作流：第一个 LoadImage 换成输入图；取回 SaveImage 的图片输出。"""
    t0 = time.time()
    wf = normalize_workflow(workflow)
    load_ids = [k for k, n in wf.items() if n.get("class_type") == "LoadImage"]
    client = iw._client()
    replaced = None
    if load_ids:
        if not image_path or not Path(str(image_path)).is_file():
            raise WorkflowError("该工作流含 LoadImage，需要提供输入图片")
        up = client.upload_image(str(image_path), stage="image")
        first = load_ids[0]
        wf[first].setdefault("inputs", {})["image"] = up
        replaced = first
    if prefix:
        for n in wf.values():
            if n.get("class_type") == "SaveImage":
                n.setdefault("inputs", {})["filename_prefix"] = prefix
    pid = client.submit_workflow({"prompt": wf}, stage="image")
    result = client.wait_for_completion(pid, timeout=timeout, thermal_guard=True)
    outputs = (result or {}).get("outputs", {}) or {}
    url = client.get_result_image(outputs, stage="image")
    if not url:
        raise WorkflowError("工作流没有图片输出（当前仅支持图片工作流；3D/视频输出未接）")
    resp = requests.get(url, timeout=90)
    if resp.status_code != 200:
        raise WorkflowError(f"下载 ComfyUI 输出失败 HTTP {resp.status_code}")
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(resp.content)
    return {"path": str(out), "elapsed": round(time.time() - t0, 2), "prompt_id": pid,
            "nodes": len(wf), "load_image": load_ids[0] if load_ids else "",
            "replaced_load_image": replaced or "", "classes": sorted({n.get("class_type") for n in wf.values()})}


def run_workflow_file(path: str | Path, *, image_path: str | Path | None = None,
                      out_dir: str | Path | None = None, name: str = "", **kw) -> dict:
    p = Path(str(path))
    if not p.is_file():
        raise WorkflowError(f"工作流文件不存在：{path}")
    try:
        obj = json.loads(p.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        raise WorkflowError(f"工作流 JSON 解析失败：{exc}")
    root = Path(out_dir) if out_dir else (Path(__file__).resolve().parents[1] / "outputs" / "workflows" / "runs")
    root.mkdir(parents=True, exist_ok=True)
    safe = name or f"wf_{p.stem}_{time.strftime('%H%M%S')}"
    out = root / (safe if safe.lower().endswith((".png", ".jpg", ".webp")) else safe + ".png")
    return run_workflow(obj, image_path=image_path, out_path=out, **kw)


__all__ = ["WorkflowError", "normalize_workflow", "export_workflow", "save_workflow",
           "run_workflow", "run_workflow_file"]
