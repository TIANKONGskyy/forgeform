# -*- coding: utf-8 -*-
"""星枢模型目录：语言/图片/建模的档位与本地资产扫描。"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# 家用电脑/笔记本的经验档位。显存 → 三条能力各自能跑什么。
# 这些是“能跑”的推荐，不是硬编码；实际仍以 config 里装好的模型为准。
TIERS = [
    {"min_gb": 0, "max_gb": 8, "name": "6–8 GB 笔记本",
     "llm": "2B Q4", "image": "SD1.5 512–768", "mesh": "2mini 192–256",
     "llm_gb": 1.7, "image_gb": 3.0, "mesh_gb": 4.0},
    {"min_gb": 8, "max_gb": 12, "name": "8–12 GB 笔记本",
     "llm": "2B/4B Q4", "image": "SD1.5 / Z-Image 768", "mesh": "2mini 256",
     "llm_gb": 2.9, "image_gb": 5.0, "mesh_gb": 4.5},
    {"min_gb": 12, "max_gb": 20, "name": "12–16 GB 笔记本",
     "llm": "4B Q4", "image": "Z-Image 1024", "mesh": "2mini / 2.1 384",
     "llm_gb": 2.9, "image_gb": 6.5, "mesh_gb": 6.0},
    {"min_gb": 20, "max_gb": 10_000, "name": "≥20 GB 台式/工作站",
     "llm": "4B–9B Q4", "image": "FLUX.2 / Z-Image 1024", "mesh": "2.1 512",
     "llm_gb": 5.0, "image_gb": 15.0, "mesh_gb": 8.0},
]


def tier_for(vram_gb: float) -> dict:
    """按显存返回档位；未知显存按 8 GB 笔记本处理。"""
    v = float(vram_gb or 8)
    for t in TIERS:
        if t["min_gb"] <= v < t["max_gb"]:
            return dict(t)
    return dict(TIERS[-1])


def estimate_gb(kind: str, key: str = "") -> float:
    """加载某模型的大致显存；用于账本，不要求精确。"""
    if kind == "chat":
        return 2.0
    if kind == "image":
        return {"sd15": 3.0, "sdxl": 6.0, "z_image": 6.0, "qwen21_ref": 6.0,
                "flux": 12.0, "flux2klein4b": 15.0, "flux2klein": 15.0,
                "flux2_dev": 12.0, "ssd1b": 6.0}.get(key, 6.0)
    if kind == "mesh":
        return {"hunyuan_mini": 4.0, "hunyuan21": 8.0, "hunyuan3d": 8.0,
                "multiview": 6.0, "triposplat": 4.0}.get(key, 6.0)
    return 0.0


def _config() -> dict:
    try:
        return json.loads((ROOT / "config.json").read_text(encoding="utf-8-sig"))
    except Exception:
        return {}


def _exists(path: str, base: Path | None = None) -> bool:
    if not path:
        return False
    p = Path(path)
    if p.is_absolute():
        return p.exists()
    return bool(base and (base / p).exists())


def scan_models(config: dict | None = None) -> dict:
    """扫描语言/图片/建模三类本地资产，只读，不加载。"""
    cfg = config if config is not None else _config()
    models = cfg.get("models") or {}
    comfy = Path((cfg.get("paths") or {}).get("comfyui") or r"D:\ComfyUI-New")

    llm = []
    mdir = ROOT / "models" / "llm"
    if mdir.is_dir():
        for p in sorted(mdir.glob("*.gguf")):
            llm.append({"id": p.stem, "path": str(p),
                        "size_gb": round(p.stat().st_size / 1024 ** 3, 2)})

    image = []
    for key, c in (models.get("image") or {}).items():
        if not isinstance(c, dict):
            continue
        path = c.get("path") or c.get("checkpoint") or c.get("model") or ""
        image.append({"key": key, "path": path,
                      "installed": _exists(path, comfy / "models")})

    mesh = []
    for key, c in (models.get("3d") or {}).items():
        if not isinstance(c, dict):
            continue
        path = c.get("path") or c.get("model") or ""
        mesh.append({"key": key, "path": path,
                     "installed": _exists(path) or bool(c.get("plugin"))})

    vram = _vram_gb()
    return {"llm": llm, "image": image, "mesh": mesh,
            "vram_gb": vram, "tier": tier_for(vram)}


def _vram_gb() -> float:
    try:
        import subprocess
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=3)
        return round(float((out.stdout or "0").strip().splitlines()[0]) / 1024, 1)
    except Exception:
        return 0.0
