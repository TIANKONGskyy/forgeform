# -*- coding: utf-8 -*-
"""UI 输出契约（2026-11-29）：名字与 app.py 实际组件变量一致，测试直接对照。"""
from __future__ import annotations

from typing import Final

# 顺序 = app.py 中 ui_outputs 的顺序（测试会逐项比对）
OUTPUT_FIELDS: Final[tuple[str, ...]] = (
    "chatbot",
    "hero",
    "viewer",
    "btn_refine",
    "btn_gen",
    "btn_edit",
    "btn_model",
    "btn_new",
    "btn_stl",
    "btn_adopt",
    "sidebar",
    "history_dd",
    "progress",
    "stl_file",
)

# handler 的前两个位置（发送类）：输入框置空 + state
LEADING: Final[tuple[str, ...]] = ("msg", "state")


def ui_count() -> int:
    return len(OUTPUT_FIELDS)


def expected_len(with_msg: bool = True) -> int:
    """handler yield 的元数：msg + state + N 个 UI 值。"""
    return (2 if with_msg else 1) + ui_count()


def assert_len(values, *, with_msg: bool = True) -> None:
    n = len(values) if hasattr(values, "__len__") else -1
    want = expected_len(with_msg)
    if n != want:
        raise AssertionError(f"UI 输出数量漂移：实际 {n}，应为 {want}（契约 {ui_count()} 个 UI 值）")
