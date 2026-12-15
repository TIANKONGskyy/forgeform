# -*- coding: utf-8 -*-
"""Agent 通道 · 区域能力注册表（2026-12-05，M1）。

设计见 docs/AGENT-CHANNEL.md。要点：
  · UI 绑定与 Agent 调用读**同一份注册表**、走**同一个 dispatch** →
    能力必然一致，且 Agent 只能按"区域 → 按钮"分层调用，不能直接调深层函数；
  · 二级菜单没展开就调叶子动作 → 抛 MenuClosed（HTTP 409），Agent 必须先 open；
  · 所有动作落一条 logs/agent-ops.jsonl，人/Agent 共用一套日志。
"""
from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent.parent.parent
LOG_PATH = ROOT / "logs" / "agent-ops.jsonl"


class MenuClosed(RuntimeError):
    """父级菜单没展开。HTTP 层映射成 409。"""

    def __init__(self, need: list[str]):
        self.need = need
        super().__init__(f"菜单未展开：{', '.join(need)}")


class UnknownAction(KeyError):
    pass


class InvalidArgs(ValueError):
    pass


@dataclass(frozen=True)
class ArgSpec:
    name: str
    type: str = "str"          # str | int | float | bool | enum
    required: bool = False
    choices: tuple = ()
    default: Any = None


@dataclass(frozen=True)
class Action:
    id: str
    region: str
    label: str
    args: tuple[ArgSpec, ...] = ()
    requires_open: tuple[str, ...] = ()
    elem_id: str = ""          # 高亮用的 DOM 元素
    needs_state: bool = False  # 是否要求当前项目存在
    handler: Callable | None = field(default=None, repr=False, compare=False)


@dataclass(frozen=True)
class Region:
    id: str
    label: str
    parent: str | None = None
    # 该区域在哪些 phase 下可见（空 = 始终可见）
    phases: tuple[str, ...] = ()
    elem_ids: tuple[str, ...] = ()
    default_open: bool = False   # 界面上默认就是展开的（如「画质与模型」）


REGIONS: dict[str, Region] = {r.id: r for r in (
    Region("chat", "创作对话", elem_ids=("chatbox", "chat_input", "send_btn")),
    Region("actions", "动作区", elem_ids=("btn_gen", "btn_work", "btn_image_only", "btn_model", "btn_stl", "btn_edit",
                                          "btn_refine", "btn_new")),
    Region("settings", "画质与模型",
                           elem_ids=("quality_radio", "img_model_dd", "model_3d_dd"), default_open=True),
    Region("viewer", "模型预览", phases=("3d", "stl"), elem_ids=("glb_viewer", "stl_file")),
    Region("library", "作品库", elem_ids=("asset_drawer", "asset_gallery", "asset_pick")),
    Region("install", "安装与环境", elem_ids=("setup_hint", "hw_panel")),
)}
