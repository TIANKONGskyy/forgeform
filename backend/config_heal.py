# -*- coding: utf-8 -*-
"""配置自愈：默认模型没装就自动换成本机有的（2026-11-30）。

真机踩到：老配置里 `stages.3d.default_model = hunyuan21`，但 2.1 权重没装 →
3D 落到 ComfyUI 节点 → `400 Bad Request ... /prompt`，用户看到"建模失败"。

这里在启动时做一次：
- image/3d 的 default_model 不可用 → 换成 `model_policy.usable()`
- 只改这一处，其它配置不动；改完写回 config.json
"""
from __future__ import annotations

import json
from pathlib import Path

from . import model_policy


def heal(config_path: Path) -> list[str]:
    """返回做了哪些修改（空表示无需处理）。"""
    try:
        cfg = json.loads(Path(config_path).read_text(encoding="utf-8-sig"))
    except Exception:
        return []
    stages = cfg.setdefault("stages", {})
    changed: list[str] = []

    for kind, stage in (("image", "image"), ("3d", "3d")):
        node = stages.setdefault(stage, {})
        cur = (node.get("default_model") or "").strip()
        _inst = model_policy._installed(kind)   # noqa: SLF001
        rows = _inst if isinstance(_inst, dict) else {r["key"]: r for r in _inst}
        if cur and rows.get(cur, {}).get("installed"):
            continue
        # 2026-12-02：按 quality_rank 选"最强的可用模型"，而不是字典里第一个
        rank = ((cfg.get("quality_rank") or {}).get(kind) or [])
        alt = ""
        for cand in rank:
            if rows.get(cand, {}).get("installed"):
                alt = cand
                break
        alt = alt or model_policy.usable_key(kind)
        if alt and alt != cur:
            node["default_model"] = alt
            changed.append(f"{stage}: {cur or '未设置'} → {alt}")

    if changed:
        try:
            Path(config_path).write_text(
                json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass
    return changed
