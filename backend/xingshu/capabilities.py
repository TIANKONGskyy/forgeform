# -*- coding: utf-8 -*-
"""星枢能力清单：给铸想/前端一个统一答案。"""
from __future__ import annotations

import time

from .catalog import scan_models
from .vram import snapshot

_CACHE = {"at": 0.0, "data": None}


def collect(force: bool = False) -> dict:
    now = time.time()
    if not force and _CACHE["data"] and now - _CACHE["at"] < 15:
        return _CACHE["data"]
    models = scan_models()
    stage = {}
    try:
        from backend import firstrun
        st = firstrun.status()
        stage = st.get("stages") or {}
        machine = st.get("machine") or {}
    except Exception as e:                              # noqa: BLE001
        machine = {}
        stage = {"chat": {"ready": False, "how": f"firstrun 不可用: {e}"}}
    data = {
        "runtime": "星枢 XingShu",
        "hardware": {"vram_gb": models.get("vram_gb", 0),
                     "gpu": machine.get("gpu", ""),
                     "comfyui": machine.get("comfyui", "")},
        "tier": models["tier"],
        "abilities": {
            "chat": {"ready": bool(stage.get("chat", {}).get("ready")),
                     "how": stage.get("chat", {}).get("how", ""),
                     "models": models["llm"]},
            "image": {"ready": bool(stage.get("image", {}).get("ready")),
                      "how": stage.get("image", {}).get("how", ""),
                      "models": models["image"]},
            "mesh": {"ready": bool(stage.get("mesh", {}).get("ready")),
                     "how": stage.get("mesh", {}).get("how", ""),
                     "models": models["mesh"]},
        },
        "vram": snapshot(),
    }
    _CACHE.update(at=now, data=data)
    return data


def payload() -> dict:
    """HTTP 用：能力可缓存，显存档本始终现读。"""
    data = dict(collect())
    data["vram"] = snapshot()
    return data
