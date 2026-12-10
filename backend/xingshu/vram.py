# -*- coding: utf-8 -*-
"""星枢显存档本：跨进程记录“谁占了显存”。

语言（tools/ff_llm.py）、图片/建模（backend/pipeline.py）都会写同一份
runtime/xingshu-vram.json。它不是硬隔离（Windows 没有 MIG），
但能在加载前回答“还有多少、该先卸谁”，避免 6 GB 笔记本直接撞墙。
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / "runtime" / "xingshu-vram.json"
EVICT_ORDER = ("chat", "image", "mesh")
# 进程崩溃/测试中断留下的租约不能永久占着账本；超过 6 小时视为失效。
LEASE_TTL_S = 6 * 3600


def _total_gb() -> float:
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=3)
        return float((out.stdout or "0").strip().splitlines()[0]) / 1024
    except Exception:
        return 0.0


def budget_gb() -> float:
    """可用预算 = 总显存 - 预留（默认 0.8 GB，给系统/驱动）。"""
    total = _total_gb()
    if total <= 0:
        return 0.0
    reserve = 0.8
    try:
        cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8-sig"))
        reserve = float(((cfg.get("runtime") or {}).get("vram_reserve_gb", reserve)))
    except Exception:
        pass
    return round(max(total - reserve, 0.0), 2)


def _read() -> dict:
    try:
        data = json.loads(STATE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("leases", {})
            return data
    except Exception:
        pass
    return {"leases": {}}


def _write(data: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, STATE)


def snapshot() -> dict:
    data = _read()
    leases = data.get("leases") or {}
    now = time.time()
    stale = [k for k, v in leases.items()
             if now - float(v.get("at") or 0) > LEASE_TTL_S]
    if stale:
        for k in stale:
            leases.pop(k, None)
        data["leases"] = leases
        _write(data)
    used = round(sum(float(v.get("gb") or 0) for v in leases.values()), 2)
    total = budget_gb()
    return {"budget_gb": total, "used_gb": used,
            "free_gb": round(max(total - used, 0.0), 2),
            "leases": leases,
            "evict_order": list(EVICT_ORDER)}


def lease(kind: str, gb: float, model: str = "") -> dict:
    """登记占用；不负责真正加载/卸载。返回最新快照。"""
    data = _read()
    leases = data.setdefault("leases", {})
    leases[kind] = {"gb": round(float(gb or 0), 2), "model": model or "",
                    "at": round(time.time(), 3)}
    _write(data)
    return snapshot()


def release(kind: str) -> dict:
    data = _read()
    (data.get("leases") or {}).pop(kind, None)
    _write(data)
    return snapshot()


def next_evict(need_gb: float) -> str | None:
    """按 chat → image → mesh 的顺序，返回需要先卸掉的第一个 kind。"""
    s = snapshot()
    if s["free_gb"] >= need_gb:
        return None
    for kind in EVICT_ORDER:
        if kind in s["leases"]:
            return kind
    return None
