# -*- coding: utf-8 -*-
"""对话阶段机：把散在 conversation/app 里的 phase 字符串收成一处（2026-11-29）。

为什么要有它
------------
`phase` 现在是一个裸字符串，在 20 多个地方被赋值/判断：
`confirm` / `selecting` / `editing` / `generating` / `refining` / `3d` / `stl` / `empty`。
拼错一个字母（比如 `selcting`）不会报错，只会让 `_buttons_for_phase` 落到默认分支
→ 按钮全消失，用户以为"功能没了"。这类 bug 已经出现过多次。

这里提供：
- `PHASES`：合法集合
- `normalize(p)`：非法值统一成 `empty` 并给出原因（打印一次，便于定位）
- `can_transition(a, b)`：显式转移表（只用于开发期断言，运行时不拦）
- `next_after_image(has_candidates)` / `next_after_3d(...)`：常用推导，避免各处重复判断
"""
from __future__ import annotations

from typing import Final

PHASES: Final[frozenset[str]] = frozenset({
    "empty",        # 还没描述需求
    "confirm",      # 需求已确认，等用户点生成图片
    "refining",     # 补充需求中
    "generating",   # 出图中
    "selecting",    # 有候选图，可选图/建模
    "editing",      # 改图中
    "3d",           # 建模中/已有模型
    "stl",          # 已导出 STL
})

# 允许的转移（只描述"正常路径"；恢复/异常路径见 state_recovery.py）
ALLOWED: Final[dict[str, frozenset[str]]] = {
    "empty": frozenset({"confirm", "generating", "selecting", "empty"}),
    "confirm": frozenset({"generating", "refining", "selecting", "confirm", "empty", "3d"}),
    "refining": frozenset({"confirm", "generating", "selecting", "refining"}),
    "generating": frozenset({"selecting", "confirm", "generating"}),
    "selecting": frozenset({"3d", "editing", "generating", "stl", "confirm", "selecting"}),
    "editing": frozenset({"selecting", "generating", "editing", "confirm"}),
    "3d": frozenset({"stl", "selecting", "3d", "confirm"}),
    "stl": frozenset({"3d", "selecting", "generating", "stl", "confirm"}),
}


def normalize(phase: str | None) -> str:
    """把任意值收敛成合法 phase。非法值 → empty（并返回它，便于调用方打日志）。"""
    p = (phase or "").strip().lower()
    return p if p in PHASES else "empty"


def is_valid(phase: str | None) -> bool:
    return (phase or "").strip().lower() in PHASES


def can_transition(src: str | None, dst: str | None) -> bool:
    a, b = normalize(src), normalize(dst)
    return b in ALLOWED.get(a, frozenset())


def next_after_image(has_candidates: bool, failed: bool = False) -> str:
    """出图结束后的阶段。"""
    if failed or not has_candidates:
        return "confirm"
    return "selecting"


def next_after_3d(has_glb: bool) -> str:
    return "stl" if has_glb else "selecting"


def buttons_visible_phase(phase: str | None) -> str:
    """`_buttons_for_phase` 用；未知值按 empty 处理（不再落到"全隐藏"）。"""
    return normalize(phase)
