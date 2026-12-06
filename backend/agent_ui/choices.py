# -*- coding: utf-8 -*-
"""把 Agent 的交互收敛成「选择题」（2026-12-06）。

用户的模型：**Agent 只做选择，不做自由发挥**。
  · 每一步界面会把当前可点的按钮列成「选项」；
  · Agent 只能 `choose(choice_id)`，不能自己发明动作/参数；
  · 选项来自**屏幕上真实可见的 UI**（ui-snapshot），不是 phase 猜的；
  · 人做过的选择、设备的输出，Agent 都能从 `/agent/state` + `/agent/activity` 读到。
"""
from __future__ import annotations

from . import dispatch as _d
from . import instance as _instance
from .registry import REGIONS

# 动作 id -> (选项 id, 说明)
_CHOICE_OF = {
    "chat.new": ("start_over", "新建对话（换一个干净的作品）"),
    "chat.send": ("say", "在输入框说一句话并发送"),
    "chat.set_requirement": ("describe", "描述需求（等于在输入框里写需求并发送）"),
    "settings.set_quality": ("quality", "选画质档位"),
    "settings.set_model": ("model", "选出图/建模模型"),
    "actions.generate_image": ("gen_image", "生成图片"),
    "actions.build_3d": ("build_3d", "生成 3D 模型"),
    "actions.export_stl": ("export_stl", "导出 STL"),
    "library.list": ("library", "打开作品库"),
    "library.select": ("pick_image", "选一张候选图"),
    "library.upload": ("upload_image", "上传参考图"),
    "menu.open": ("open_menu", "展开二级菜单"),
    "menu.close": ("close_menu", "收起二级菜单"),
    "viewer.outputs": ("show_outputs", "查看当前产物"),
}


def _visible_ids() -> set[str]:
    snap = _d.ui_snapshot()
    return set(snap.get("elem_ids") or [])


def choices(state: dict | None = None) -> dict:
    """当前界面上，Agent 可以做的**选项**（只列真正看得见的按钮）。"""
    _, st = (None, state) if state is not None else _d._ctx()
    visible = _visible_ids()
    items = []
    for action_id, (cid, label) in _CHOICE_OF.items():
        a = _d.actions().get(action_id)
        if not a:
            continue
        on_screen = a.elem_id in visible if visible else True
        enabled = _d.action_visible(action_id, st or {})
        items.append({
            "id": cid,
            "label": label,
            "action": action_id,
            "elem_id": a.elem_id,
            "args": [{"name": s.name, "type": s.type, "required": s.required,
                      "choices": list(s.choices)} for s in a.args],
            "on_screen": on_screen,
            "enabled": bool(on_screen and enabled),
            "reason": "" if on_screen else f"界面上看不到 {a.elem_id}",
        })
    return {"phase": (st or {}).get("phase", ""), "owner": _instance.owner(),
            "choices": items}


def choose(choice_id: str, payload: dict | None = None, actor: str = "agent") -> dict:
    """Agent 只会这一个动作：选一个当前可用的选项。"""
    payload = payload or {}
    for action_id, (cid, _label) in _CHOICE_OF.items():
        if cid != choice_id:
            continue
        return {"choice": cid, "action": action_id,
                "result": _d.dispatch(action_id, payload, actor=actor)}
    available = [cid for cid, _ in _CHOICE_OF.values()]
    raise ValueError(f"没有这个选项：{choice_id}（可选：{', '.join(available)}）")
