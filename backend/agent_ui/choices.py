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


def _visible_ids(session_id: str = '', project_id: str | None = None) -> set[str]:
    snap = _d.ui_snapshot(session_id, project_id)
    return set(snap.get("elem_ids") or [])


def choices(state: dict | None = None, *, session_id: str = '', project_id: str | None = None) -> dict:
    """当前界面上，Agent 可以做的**选项**（只列真正看得见的按钮）。"""
    if state is None:
        if not session_id or project_id is None:
            raise PermissionError('需要界面会话和项目')
        _, st = _d.scoped_context(session_id, project_id)
    else:
        st = state
    current_project = (st or {}).get('folder', '')
    if not session_id or (project_id is not None and project_id != current_project):
        raise PermissionError('需要与当前界面及项目匹配的会话')
    visible = _visible_ids(session_id, current_project)
    snap = _d.ui_snapshot(session_id, current_project)
    if snap.get('age_s') is None or snap['age_s'] > 20.0:
        raise PermissionError('界面会话不存在或已过期')
    fresh = bool(visible) and (snap.get("age_s") is not None) and (snap["age_s"] <= 20.0)
    items = []
    for action_id, (cid, label) in _CHOICE_OF.items():
        if action_id not in _d.UI_WIRED_ACTIONS:
            continue
        a = _d.actions().get(action_id)
        if not a:
            continue
        on_screen = (a.elem_id in visible) if fresh else None
        wired = action_id in _d.UI_WIRED_ACTIONS
        menu_open = all(m in snap.get('open_menus', []) for m in a.requires_open)
        from .visible_assets import visible_assets
        options = visible_assets(session_id, current_project) if action_id == 'library.select' else []
        enabled = bool(fresh and on_screen and wired and menu_open
                       and (action_id != 'library.select' or options)
                       and _d.action_visible(action_id, st or {}, session_id))
        items.append({
            "id": cid,
            "label": label,
            "action": action_id,
            "elem_id": a.elem_id,
            "args": [{"name": s.name, "type": s.type, "required": s.required,
                      "choices": list(s.choices)} for s in a.args],
            "on_screen": on_screen,
            "enabled": bool(on_screen and enabled),
            "reason": ("未接入同会话界面回调" if not wired else
                       "菜单尚未实际展开" if not menu_open else
                       "没有可见图片" if action_id == 'library.select' and not options else
                       "" if on_screen else f"界面上看不到 {a.elem_id}"),
            "options": options,
        })
    return {"phase": (st or {}).get("phase", ""), "owner": _instance.owner(),
            "snapshot_ok": fresh, "snapshot_age_s": snap.get("age_s"), "choices": items}


def choose(choice_id: str, payload: dict | None = None, actor: str = "agent", *,
           session_id: str = '', project_id: str | None = None) -> dict:
    """Agent 只会这一个动作：选一个当前可用的选项。"""
    payload = payload or {}
    for action_id, (cid, _label) in _CHOICE_OF.items():
        if cid != choice_id or action_id not in _d.UI_WIRED_ACTIONS:
            continue
        return {"choice": cid, "action": action_id,
                "result": _d.dispatch(action_id, payload, actor=actor,
                                      session_id=session_id, project_id=project_id)}
    available = [cid for aid, (cid, _) in _CHOICE_OF.items() if aid in _d.UI_WIRED_ACTIONS]
    raise ValueError(f"没有这个选项：{choice_id}（可选：{', '.join(available)}）")
