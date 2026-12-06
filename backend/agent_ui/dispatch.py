# -*- coding: utf-8 -*-
"""Agent 通道 · 统一执行层（2026-12-05，M1）。

所有 Agent 动作都在这里注册并执行；UI 按钮的 handler 与 Agent 调用指向同一个函数。
分层规则：
  · 动作必须属于某个区域，且当前 phase 下该按钮**真的可见**，否则 403；
  · 二级菜单未展开 → MenuClosed（409）；
  · 动作只能通过 dispatch 调用，注册表之外的函数一律不认。
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any, Callable

from . import events as _events
from . import instance as _instance
from .registry import (Action, ArgSpec, MenuClosed, REGIONS, ROOT, UnknownAction,
                       InvalidArgs, LOG_PATH)

# 按钮 key（对应 ui/pure.py::_buttons_for_phase 的返回值）
_BUTTON_BY_ACTION = {
    "actions.generate_image": "gen",
    "actions.build_3d": "model",
    "actions.export_stl": "stl",
    "actions.revise_image": "edit",
    "actions.refine": "refine",
    "actions.new_project": "new",
}

_ACTIONS: dict[str, Action] = {}
_OPEN_MENUS: set[str] = set()
_LOCK = threading.Lock()
_context: Callable[[], tuple[Any, dict]] | None = None
# 浏览器上报的「真实可见 elem_id」；Agent 能力以它为准
_UI_SNAPSHOT: dict = {"elem_ids": [], "ts": 0.0}
_SNAPSHOT_MAX_AGE = 20.0


def register_context(provider: Callable[[], tuple[Any, dict]]) -> None:
    """app.py 启动时注入：返回 (conversation_manager, current_state)。

    同时把「界面默认展开」的区域标记为已打开（settings 就是这种），
    否则 Agent 一上手调画质就会被 409 挡住。
    """
    global _context
    _context = provider
    for rid, region in REGIONS.items():
        if region.default_open:
            _OPEN_MENUS.add(rid)


def _ctx() -> tuple[Any, dict]:
    if _context is None:
        raise RuntimeError("Agent 通道未初始化（app.py 没注册 context）")
    return _context()


def action(action_id: str, *, region: str, label: str, args: tuple[ArgSpec, ...] = (),
           requires_open: tuple[str, ...] = (), elem_id: str = "",
           needs_state: bool = False):
    def deco(fn: Callable[..., Any]):
        _ACTIONS[action_id] = Action(id=action_id, region=region, label=label, args=args,
                                     requires_open=requires_open, elem_id=elem_id or action_id,
                                     needs_state=needs_state, handler=fn)
        return fn
    return deco


def actions() -> dict[str, Action]:
    return dict(_ACTIONS)


# ── 菜单状态（二级菜单必须先展开）───────────────────────────────
def open_menu(region_id: str) -> dict:
    if region_id not in REGIONS:
        raise UnknownAction(f"未知区域：{region_id}")
    _OPEN_MENUS.add(region_id)
    _events.publish("menu", region=region_id, opened=True)
    return {"region": region_id, "opened": True}


def close_menu(region_id: str) -> dict:
    _OPEN_MENUS.discard(region_id)
    return {"region": region_id, "opened": False}


def opened_menus() -> list[str]:
    return sorted(_OPEN_MENUS)


# ── 可见性：和 UI 完全一致（同一份 _buttons_for_phase）─────────────
def set_ui_snapshot(elem_ids: list[str]) -> dict:
    """浏览器 POST 过来的「屏幕上真实可见」元素。"""
    _UI_SNAPSHOT["elem_ids"] = [str(x) for x in (elem_ids or [])]
    _UI_SNAPSHOT["ts"] = time.time()
    return {"count": len(_UI_SNAPSHOT["elem_ids"]), "ts": _UI_SNAPSHOT["ts"]}


def ui_snapshot() -> dict:
    return {"elem_ids": list(_UI_SNAPSHOT["elem_ids"]), "ts": _UI_SNAPSHOT["ts"],
            "age_s": round(time.time() - _UI_SNAPSHOT["ts"], 1) if _UI_SNAPSHOT["ts"] else None}


def _ui_says_visible(action: "Action") -> bool | None:
    """屏幕上看不看得到：None = 没有新快照（回退到 phase 模型）。"""
    age = time.time() - _UI_SNAPSHOT["ts"]
    if not _UI_SNAPSHOT["ts"] or age > _SNAPSHOT_MAX_AGE:
        return None
    ids = set(_UI_SNAPSHOT["elem_ids"])
    if not ids:
        return None
    if not action.elem_id:
        return None
    return action.elem_id in ids


def _vis(value) -> bool:
    """gr.update(...) 返回的是 dict；兼容 dict 与对象两种形态。"""
    if isinstance(value, dict):
        return bool(value.get("visible"))
    return bool(getattr(value, "visible", False))


def _button_visible(button_key: str, state: dict) -> bool:
    from ui.pure import _buttons_for_phase
    btns = _buttons_for_phase(state.get("phase", "empty"), state)
    return _vis(btns.get(button_key))


def action_visible(action_id: str, state: dict) -> bool:
    a = _ACTIONS.get(action_id)
    if not a:
        return False
    ui = _ui_says_visible(a)
    if ui is not None and ui is False:
        return False
    key = _BUTTON_BY_ACTION.get(action_id)
    if key is not None:
        return _button_visible(key, state)
    if a.region == "settings":
        return True
    region = REGIONS.get(a.region)
    if region and region.phases:
        return state.get("phase") in region.phases
    return True


def _check_args(a: Action, args: dict) -> dict:
    out: dict = {}
    for spec in a.args:
        if spec.name in args:
            val = args[spec.name]
        elif spec.required:
            raise InvalidArgs(f"缺少参数 {spec.name}")
        else:
            val = spec.default
        if val is None:
            continue
        if spec.type == "int":
            try:
                val = int(val)
            except (TypeError, ValueError):
                raise InvalidArgs(f"{spec.name} 必须是整数")
        elif spec.type == "float":
            try:
                val = float(val)
            except (TypeError, ValueError):
                raise InvalidArgs(f"{spec.name} 必须是数字")
        elif spec.type == "bool":
            val = bool(val)
        elif spec.choices and val not in spec.choices:
            raise InvalidArgs(f"{spec.name} 只能是 {list(spec.choices)}")
        out[spec.name] = val
    return out


def _log(entry: dict) -> None:
    """同时写全局流水与**本实例**流水（多个铸想并跑时分得清）。"""
    entry = {"instance": _instance.INSTANCE_ID, **entry}
    for path in (LOG_PATH, LOG_PATH.parent / f"agent-ops-{_instance._port()}.jsonl"):
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError:
            pass


def dispatch(action_id: str, args: dict | None = None, *, actor: str = "agent",
             progress=None, ctx=None) -> dict:
    """执行一个注册表动作。返回结构化结果（含 effects）。"""
    a = _ACTIONS.get(action_id)
    if a is None:
        raise UnknownAction(f"未知动作：{action_id}（只能调用 /agent/state 里列出的动作）")
    conv, state = ctx if ctx is not None else _ctx()
    args = _check_args(a, dict(args or {}))

    with _LOCK:
        for need in a.requires_open:
            if need not in _OPEN_MENUS:
                raise MenuClosed([need])
        if not action_visible(action_id, state):
            ui = _ui_says_visible(a)
            if ui is False:
                raise PermissionError(
                    f"屏幕上看不到这个按钮：{action_id}（需先让界面出现 {a.elem_id}）")
            raise PermissionError(f"当前阶段这个按钮不可用：{action_id}（phase={state.get('phase')}）")
        if a.needs_state and not state.get("folder"):
            raise RuntimeError("还没有当前项目，先发送一条需求")

        started = time.time()
        entry = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "actor": actor,
                 "region": a.region, "action": action_id, "args": args}
        _events.publish("action", phase="before", actor=actor, region=a.region,
                        action=action_id, elem=a.elem_id, label=a.label,
                        instance=_instance.INSTANCE_ID, agent=_instance.owner().get("agent_id", ""))
        try:
            import inspect
            kwargs = dict(args)
            if progress is not None and "progress" in inspect.signature(a.handler).parameters:
                kwargs["progress"] = progress
            result = a.handler(conv, state, **kwargs) or {}
        except Exception as exc:
            entry.update({"result": "error", "error": f"{type(exc).__name__}: {exc}",
                          "duration_s": round(time.time() - started, 2)})
            _log(entry)
            _events.publish("action", phase="after", actor=actor, region=a.region,
                            action=action_id, elem=a.elem_id, label=a.label, ok=False,
                            error=str(exc)[:200])
            raise
        duration = round(time.time() - started, 2)
        entry.update({"result": "ok", "duration_s": duration,
                      "output": result.get("output") if isinstance(result, dict) else None})
        _log(entry)
        _events.publish("action", phase="after", actor=actor, region=a.region,
                        action=action_id, elem=a.elem_id, label=a.label,
                        duration_s=duration, ok=True)
        return result


# ── 状态快照（Agent 看到的 = 人看到的）────────────────────────────
def state_snapshot() -> dict:
    conv, state = _ctx()
    from ui.pure import _buttons_for_phase
    btns = _buttons_for_phase(state.get("phase", "empty"), state)
    visible_buttons = [k for k, v in btns.items() if _vis(v)]
    regions = {}
    for rid, region in REGIONS.items():
        acts = []
        for aid, a in _ACTIONS.items():
            if a.region != rid:
                continue
            acts.append({"id": aid, "label": a.label, "visible": action_visible(aid, state),
                         "requires_open": list(a.requires_open), "elem_id": a.elem_id})
        regions[rid] = {"label": region.label, "parent": region.parent,
                        "opened": (region.parent is None) or (rid in _OPEN_MENUS),
                        "actions": acts}
    return {
        "project": {"folder": state.get("folder", ""), "phase": state.get("phase", "empty")},
        "buttons_visible": visible_buttons,
        "regions": regions,
        "opened_menus": opened_menus(),
        "data": {
            "candidates": state.get("candidates") or [],
            "selected": state.get("selected") or "",
            "glb": state.get("glb_path") or "",
            "stl": state.get("stl_path") or "",
            "quality": state.get("quality") or "",
            "image_model": state.get("image_model") or "",
            "model_3d": state.get("model_3d") or "",
            "requirement": state.get("base_prompt") or state.get("user_prompt") or "",
        },
        "focus": FOCUS.copy(),
        "ui_snapshot": ui_snapshot(),
        "instance": _instance.identity(),
        "agent_owner": _instance.owner(),
    }


FOCUS: dict = {"region": "", "action": "", "since": ""}


def set_focus(region: str = "", action: str = "", item: str = "") -> dict:
    FOCUS.update({"region": region, "action": action, "item": item,
                  "since": time.strftime("%Y-%m-%dT%H:%M:%S")})
    _events.publish("focus", region=region, action=action, item=item)
    return dict(FOCUS)
