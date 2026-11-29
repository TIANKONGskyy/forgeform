# -*- coding: utf-8 -*-
"""模型选择策略：一个入口决定"这轮用哪个模型"（2026-11-29）。

以前分散在：config.stages.default_model / config.models.active / state.image_model /
各处 if 判断。结果是"配置指向没装的模型"时静默失败（用户看到"生成完成但没有图"）。

现在统一：
- `pick_image(state)` / `pick_3d(state)`：想要 → 校验权重 → 不可用换 usable
- `explain(kind)`：给人看的"为什么换了"
"""
from __future__ import annotations

from pathlib import Path

from . import model_manager as _mm


def _installed(kind: str) -> dict[str, dict]:
    try:
        return {r["key"]: r for r in _mm.list_models() if r.get("kind") == kind}
    except Exception:
        return {}


def pick(kind: str, wanted: str = "") -> tuple[str, str]:
    """返回 (实际使用的 key, 说明)。说明为空表示没换。"""
    rows = _installed(kind)
    if wanted and rows.get(wanted, {}).get("installed"):
        return wanted, ""
    alt = ""
    try:
        alt = _mm.usable(kind)
    except Exception:
        alt = ""
    if not alt:
        return wanted or "", "no usable model"
    if wanted and alt != wanted:
        return alt, f"{wanted} 权重不可用 → 改用 {alt}"
    return alt, ""


def pick_image(state: dict | None = None) -> str:
    key, note = pick("image", (state or {}).get("image_model") or "")
    if note:
        print(f"[DSH] ⚠ image {note}")
    return key


def pick_3d(state: dict | None = None) -> str:
    key, note = pick("3d", (state or {}).get("model_3d") or "")
    if note:
        print(f"[DSH] ⚠ 3d {note}")
    return key


def available(kind: str) -> list[str]:
    return [k for k, v in _installed(kind).items() if v.get("installed")]


def usable_key(kind: str) -> str:
    """本机可用的第一个模型键（没有就返回空串）。"""
    try:
        return _mm.usable(kind)
    except Exception:
        return ""
