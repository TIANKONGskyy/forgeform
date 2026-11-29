# -*- coding: utf-8 -*-
"""状态恢复：服务重启后，卡在「生成中 / 建模中」的项目要能重试（2026-11-29）。

背景：用户点生成 → 我重启服务 → 项目 phase 停在 generating/3d，
界面永远显示"正在…"，按钮也不再出现。这是"修一个冒一堆"的另一类。

规则：
- generating / 3d 且**没有正在跑的任务** → 回退到可重试状态
  （有候选图 → selecting；否则 confirm）
- 不动用户其它字段
"""
from __future__ import annotations


def recover_stale_phase(state: dict, running: bool = False) -> tuple[dict, str]:
    """返回 (state, 说明)。running=True 时不处理（真有任务在跑）。"""
    if running or not state:
        return state, ""
    phase = (state.get("phase") or "").lower()
    if phase not in ("generating", "refining"):
        if phase != "3d":
            return state, ""
    cands = [p for p in (state.get("candidates") or []) if p]
    if phase in ("generating", "refining"):
        state["phase"] = "selecting" if cands else "confirm"
        note = "上次出图被打断了，已回到可重试状态"
    else:  # 3d
        if state.get("glb_path"):
            state["phase"] = "stl"
        else:
            state["phase"] = "selecting" if cands else "confirm"
        note = "上次建模被打断了，可以再点一次「生成 3D」"
    state["recovered_from"] = phase
    return state, note
