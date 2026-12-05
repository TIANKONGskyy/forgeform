"""Agent 通道（区域能力注册表 + 统一执行层）。"""
from . import actions  # noqa: F401  导入即注册动作
from . import instance
from .dispatch import (dispatch, state_snapshot, set_focus, open_menu, close_menu,
                       actions as list_actions, register_context, MenuClosed,
                       UnknownAction, InvalidArgs)

__all__ = ["dispatch", "state_snapshot", "set_focus", "open_menu", "close_menu",
           "list_actions", "register_context", "MenuClosed", "UnknownAction", "InvalidArgs",
           "instance"]
