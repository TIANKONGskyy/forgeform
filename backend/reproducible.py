# -*- coding: utf-8 -*-
"""可复现生成：同一提示词 + 同一参数 → 同一个模型（2026-12-02）。

借鉴 DeepInfer 的「确定性采样」：扩散/3D 本来默认随机种子，同一句话两次结果不同，
答辩演示、bug 复现、批量出图都吃亏。这里给一个开关：

    config.json → "reproducible": {"enabled": true, "seed": 42}

打开后：
- `Pipeline.generate_images(seed=-1)` 且未显式给 seed → 用配置种子（并跳过缓存命中，
  保证"看到的就是新跑的"）
- `Pipeline.generate_3d(seed=-1)` 同理
- 结果里记录 seed，便于复现
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def config() -> dict:
    try:
        c = json.loads((ROOT / "config.json").read_text(encoding="utf-8-sig"))
        return c.get("reproducible") or {}
    except Exception:
        return {}


def enabled() -> bool:
    return bool(config().get("enabled", False))


def seed() -> int:
    """配置的固定种子（默认 42）。"""
    try:
        return int(config().get("seed", 42))
    except Exception:
        return 42


def apply(seed_in: int) -> int:
    """未显式指定 seed（<=0）且开了可复现 → 返回固定种子。"""
    if seed_in and seed_in > 0:
        return seed_in
    return seed() if enabled() else seed_in
