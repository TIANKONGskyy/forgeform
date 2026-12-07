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
import copy
import os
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
# Visibility alone does not mean an Agent action has a matching UI callback.
UI_WIRED_ACTIONS = frozenset({'library.list', 'viewer.outputs', 'settings.set_quality',
                              'menu.open', 'library.select', 'chat.new'})
_OPEN_MENUS: set[str] = set()
_LOCK = threading.Lock()
_context: Callable[[], tuple[Any, dict]] | None = None
# 浏览器上报的「真实可见 elem_id」；Agent 能力以它为准
_UI_SNAPSHOT: dict = {"elem_ids": [], "ts": 0.0}
_UI_SESSIONS: dict[str, dict] = {}
_SNAPSHOT_LOCK = threading.RLock()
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


def public_actions() -> dict[str, Action]:
    return {key: action for key, action in _ACTIONS.items() if key in UI_WIRED_ACTIONS}


# ── 菜单状态（二级菜单必须先展开）───────────────────────────────
def open_menu(region_id: str) -> dict:
    if region_id not in REGIONS:
        raise UnknownAction(f"未知区域：{region_id}")
    raise PermissionError("菜单展开尚未接入真实界面回调，请在界面展开后重试")


def close_menu(region_id: str) -> dict:
    raise PermissionError("菜单收起尚未接入真实界面回调")


def opened_menus() -> list[str]:
    return sorted(_OPEN_MENUS)


# ── 可见性：和 UI 完全一致（同一份 _buttons_for_phase）─────────────
def set_ui_snapshot(elem_ids: list[str], *, session_id: str = '',
                    project_id: str = '', open_menus: list[str] | None = None,
                    state: dict | None = None) -> dict:
    """Record local UI observations scoped to a Gradio session and project.

    The unscoped legacy HTTP endpoint cannot establish a trusted UI context.
    """
    if not session_id:
        raise ValueError('缺少界面会话标识')
    if not isinstance(state, dict) or state.get('folder', '') != project_id:
        raise ValueError('缺少匹配的服务端会话状态')
    session_state = copy.deepcopy(state)
    ids = [str(x) for x in (elem_ids or [])][:4096]
    menus = [x for x in (open_menus or []) if x == 'library' and 'asset_drawer' in ids]
    now = time.time()
    with _SNAPSHOT_LOCK:
        stale = [key for key, value in _UI_SESSIONS.items() if now - value['ts'] > _SNAPSHOT_MAX_AGE]
        for key in stale:
            _UI_SESSIONS.pop(key, None)
        if session_id not in _UI_SESSIONS and len(_UI_SESSIONS) >= 64:
            raise OverflowError('界面会话数超过限制')
        _UI_SESSIONS[session_id] = {'elem_ids': ids, 'ts': now,
                                    'project_id': project_id or '', 'open_menus': menus,
                                    '_state': session_state}
    return {'count': len(ids), 'ts': now}


def get_ui_sessions() -> dict:
    """Compatibility view of session observations, without private state."""
    with _SNAPSHOT_LOCK:
        return {key: {k: copy.deepcopy(v) for k, v in value.items() if k != '_state'}
                for key, value in _UI_SESSIONS.items()}


def ui_snapshot(session_id: str = '', project_id: str | None = None) -> dict:
    with _SNAPSHOT_LOCK:
        snap = dict(_UI_SESSIONS.get(session_id) or {})
    if not snap or (project_id is not None and snap['project_id'] != project_id):
        return {'elem_ids': [], 'open_menus': [], 'ts': 0.0, 'age_s': None}
    age = time.time() - snap['ts']
    if age > _SNAPSHOT_MAX_AGE:
        return {'elem_ids': [], 'open_menus': [], 'ts': snap['ts'], 'age_s': age}
    snap.pop('_state', None)
    return {**snap, 'elem_ids': list(snap['elem_ids']), 'open_menus': list(snap['open_menus']), 'age_s': age}


def scoped_context(session_id: str, project_id: str):
    """Read only the state registered by that live Gradio session."""
    with _SNAPSHOT_LOCK:
        data = _UI_SESSIONS.get(session_id)
        if (not data or data['project_id'] != project_id
                or time.time() - data['ts'] > _SNAPSHOT_MAX_AGE):
            raise PermissionError('界面会话或项目不存在，或已过期')
        state = copy.deepcopy(data['_state'])
    conv, _ = _ctx()
    return conv, state


def active_ui_sessions() -> list[dict]:
    """List live scope identifiers only; caller must enforce Agent authorization."""
    now = time.time()
    with _SNAPSHOT_LOCK:
        return [{'session_id': key, 'project_id': value['project_id']}
                for key, value in _UI_SESSIONS.items()
                if now - value['ts'] <= _SNAPSHOT_MAX_AGE]


def _ui_says_visible(action: "Action", session_id: str = '', project_id: str | None = None) -> bool | None:
    """屏幕上看不看得到：None = 没有新快照（回退到 phase 模型）。"""
    snap = ui_snapshot(session_id, project_id)
    if snap['age_s'] is None or snap['age_s'] > _SNAPSHOT_MAX_AGE:
        return None
    ids = set(snap["elem_ids"])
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


def action_visible(action_id: str, state: dict, session_id: str = '') -> bool:
    a = _ACTIONS.get(action_id)
    if not a:
        return False
    ui = _ui_says_visible(a, session_id, state.get('folder', '')) if session_id else None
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


def _claim_gate(actor: str) -> None:
    """本地实例必须先 claim；人与教程不受限 —— 他们就是界面本身。"""
    if actor in ("human", "tutorial"):
        return
    owner = _instance.owner().get("agent_id") or ""
    if not owner:
        raise PermissionError("实例尚未被任何 Agent claim；先 POST /agent/claim {agent_id}")
    if owner != actor:
        raise PermissionError(f"实例归 {owner} 所有，{actor} 不能操作")


def _choice_gate(action_id: str, state: dict, session_id: str) -> None:
    """选择题强约束：动作必须对应一个当前 enabled 的选项（只能选，不能发挥）。"""
    from .choices import _CHOICE_OF, choices as _choices
    pairs = [(aid, cid) for aid, (cid, _l) in _CHOICE_OF.items() if aid == action_id]
    if not pairs:
        return                      # 非选项动作（如 menu.*）走原有可见性校验
    cid = pairs[0][1]
    cur = {c["id"]: c for c in _choices(state, session_id=session_id)["choices"]}.get(cid)
    if cur is None or not cur["enabled"]:
        raise PermissionError(f"当前没有这个选项：{cid}（{'' if cur is None else cur['reason']}）")


_STEP_DELAY: dict = {"v": None}


def _step_delay() -> float:
    """每步之间停多久（秒）。默认 1 秒，让人跟得上 Agent 的操作。

    配置：config.json → runtime.agent_step_delay；环境变量可临时覆盖。
    """
    if _STEP_DELAY["v"] is not None:
        return _STEP_DELAY["v"]
    val = 1.0
    try:
        env = os.environ.get("FORGEFORM_AGENT_STEP_DELAY")
        if env is not None:
            val = float(env)
        else:
            cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
            val = float(((cfg.get("runtime") or {}).get("agent_step_delay", 1.0)))
    except Exception:
        val = 1.0
    val = max(0.0, min(val, 10.0))
    _STEP_DELAY["v"] = val
    return val


def dispatch(action_id: str, args: dict | None = None, *, actor: str = "agent",
             progress=None, ctx=None, session_id: str = '', project_id: str | None = None) -> dict:
    """执行一个注册表动作。返回结构化结果（含 effects）。"""
    a = _ACTIONS.get(action_id)
    if a is None:
        raise UnknownAction(f"未知动作：{action_id}（只能调用 /agent/state 里列出的动作）")
    if actor == 'human':
        conv, state = ctx if ctx is not None else _ctx()
    else:
        conv, state = scoped_context(session_id, project_id)
    args = _check_args(a, dict(args or {}))
    if actor == 'tutorial':
        raise PermissionError('教程动作尚未接入同会话界面回调')
    _claim_gate(actor)
    if actor not in ("human", "tutorial"):
        if not session_id or project_id is None or state.get('folder', '') != project_id:
            raise PermissionError('需要与当前界面及项目匹配的会话')
        if action_id not in UI_WIRED_ACTIONS:
            raise PermissionError('该操作尚未接入同会话界面回调')

    with _LOCK:
        if actor not in ("human", "tutorial"):
            _choice_gate(action_id, state, session_id)
        for need in a.requires_open:
            menus = ui_snapshot(session_id, project_id).get('open_menus', []) if session_id else []
            if need not in menus:
                raise MenuClosed([need])
        if not action_visible(action_id, state, session_id):
            ui = _ui_says_visible(a, session_id, project_id)
            if ui is False:
                raise PermissionError(
                    f"屏幕上看不到这个按钮：{action_id}（需先让界面出现 {a.elem_id}）")
            raise PermissionError(f"当前阶段这个按钮不可用：{action_id}（phase={state.get('phase')}）")
        if a.needs_state and not state.get("folder"):
            raise RuntimeError("还没有当前项目，先发送一条需求")

        if actor != 'human' and action_id in ('settings.set_quality', 'menu.open', 'library.select', 'chat.new'):
            from . import ui_queue
            if action_id == 'library.select':
                from .visible_assets import visible_assets
                if args.get('option_id') not in {item['option_id'] for item in visible_assets(session_id, project_id)}:
                    raise PermissionError('作品选项已失效或不属于当前界面')
            command = ui_queue.enqueue(session_id, project_id, action_id, args,
                                       expected_quality=state.get('quality'), actor=actor)
            _events.publish('action', phase='queued', actor=actor, region=a.region,
                            action=action_id, elem=a.elem_id, label=a.label,
                            session_id=session_id, project_id=project_id, command_id=command['id'])
            return {'status': 'queued', 'command_id': command['id']}

        started = time.time()
        entry = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "actor": actor,
                 "region": a.region, "action": action_id, "args": args}
        _events.publish("action", phase="before", actor=actor, region=a.region,
                        action=action_id, elem=a.elem_id, label=a.label,
                        session_id=session_id, project_id=state.get('folder', ''),
                        instance=_instance.INSTANCE_ID, agent=_instance.owner().get("agent_id", ""))
        # 2026-12-06：停顿只为「让 Agent 操作时人跟得上」。
        # 人/教程本来就是自己点的，不能再等一秒（实测每点一次多等 1 秒）。
        _delay = _step_delay() if actor not in ("human", "tutorial") else 0.0
        if _delay > 0:
            time.sleep(_delay)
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
                            session_id=session_id, project_id=state.get('folder', ''),
                            error=str(exc)[:200])
            raise
        duration = round(time.time() - started, 2)
        entry.update({"result": "ok", "duration_s": duration,
                      "output": result.get("output") if isinstance(result, dict) else None})
        _log(entry)
        _events.publish("action", phase="after", actor=actor, region=a.region,
                        action=action_id, elem=a.elem_id, label=a.label,
                        session_id=session_id, project_id=state.get('folder', ''),
                        duration_s=duration, ok=True)
        return result


# ── 状态快照（Agent 看到的 = 人看到的）────────────────────────────
def state_snapshot(session_id: str = '', project_id: str | None = None) -> dict:
    if not session_id or project_id is None:
        raise PermissionError('需要界面会话和项目')
    conv, state = scoped_context(session_id, project_id)
    scoped = ui_snapshot(session_id, project_id)
    if scoped.get('age_s') is None or scoped['age_s'] > _SNAPSHOT_MAX_AGE:
        raise PermissionError('界面会话不存在或已过期')
    menus = scoped.get('open_menus', [])
    from ui.pure import _buttons_for_phase
    btns = _buttons_for_phase(state.get("phase", "empty"), state)
    public_button_keys = {_BUTTON_BY_ACTION[aid] for aid in UI_WIRED_ACTIONS if aid in _BUTTON_BY_ACTION}
    visible_buttons = [k for k, v in btns.items() if k in public_button_keys and _vis(v)]
    regions = {}
    for rid, region in REGIONS.items():
        acts = []
        for aid, a in _ACTIONS.items():
            if aid not in UI_WIRED_ACTIONS:
                continue
            if a.region != rid:
                continue
            acts.append({"id": aid, "label": a.label, "visible": action_visible(aid, state, session_id),
                         "requires_open": list(a.requires_open), "elem_id": a.elem_id})
        regions[rid] = {"label": region.label, "parent": region.parent,
                        "opened": rid in menus,
                        "actions": acts}
    return {
        "project": {"folder": state.get("folder", ""), "phase": state.get("phase", "empty")},
        "buttons_visible": visible_buttons,
        "regions": regions,
        "opened_menus": menus,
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
        "ui_snapshot": scoped,
        "instance": _instance.identity(),
        "agent_owner": _instance.owner(),
    }


FOCUS: dict = {"region": "", "action": "", "since": ""}


def set_focus(region: str = "", action: str = "", item: str = "") -> dict:
    FOCUS.update({"region": region, "action": action, "item": item,
                  "since": time.strftime("%Y-%m-%dT%H:%M:%S")})
    _events.publish("focus", region=region, action=action, item=item)
    return dict(FOCUS)
