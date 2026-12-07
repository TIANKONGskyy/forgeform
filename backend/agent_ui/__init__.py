"""Agent 通道（区域能力注册表 + 统一执行层）。"""
from . import actions  # noqa: F401  导入即注册动作
from . import instance
from . import screen
from .choices import choices, choose
from .dispatch import (dispatch, state_snapshot, set_focus, open_menu, close_menu, public_actions,
                       set_ui_snapshot, ui_snapshot,
                       actions as list_actions, register_context, MenuClosed,
                       UnknownAction, InvalidArgs)

__all__ = ["dispatch", "state_snapshot", "set_focus", "open_menu", "close_menu",
           "list_actions", "register_context", "MenuClosed", "UnknownAction", "InvalidArgs",
           "set_ui_snapshot", "ui_snapshot",
           "instance", "choices", "choose", "screen", "public_actions"]
