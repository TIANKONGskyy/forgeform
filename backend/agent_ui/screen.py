# -*- coding: utf-8 -*-
"""文字屏：把当前界面「翻译成文字」给 Agent 看，并用文字控制（2026-12-06）。

规则（来自宇凯的要求）：
  · Agent 不看图，只看**界面上的所有文字**；看什么、点哪个键，都通过文字表达；
  · 文字与按键一一对应；Agent 发文字 = 用户点/滑/开全屏，**不能绕过现有按键**；
  · 每秒刷新一次，只回变化（增量），页面没变就不发文字；
  · 窗口尺寸/全屏/最小化会改变可见内容，所以也纳入文字屏。

命令（`POST /agent/say {"text": ...}`，一行一条）：
  点击 <elem_id>          等价于点那个按钮（必须当前可见且已 claim）
  输入 <要打的字>          等价于在输入框输入并发送
  选择 <choice_id>        等价于选择题选项
  滚动 <up|down> [n]      等价于滚轮（n 默认 3）
  全屏 / 退出全屏          窗口状态
  最小化 / 还原
任何不认识的行 → 400，并返回当前屏的文字（照抄其中一行即可）。
"""
from __future__ import annotations

import time

from . import dispatch as _d
from . import instance as _instance
from . import ui_queue as _queue
from .choices import choices as _choices

_REV = {"n": 0, "text": "", "ts": 0.0}
_WINDOW: dict = {"width": 0, "height": 0, "fullscreen": False, "minimized": False}
_LINES: list[str] = []
_LAST_SNAPSHOT: dict = {"text": "", "ts": 0.0}


def set_window(width: int = 0, height: int = 0, fullscreen: bool = False, minimized: bool = False) -> dict:
    _WINDOW.update({"width": int(width or 0), "height": int(height or 0),
                    "fullscreen": bool(fullscreen), "minimized": bool(minimized)})
    _bump()
    return dict(_WINDOW)


def screen_text(state: dict, choices: dict, chat: list[str] | None = None) -> str:
    """生成整屏文字（顺序稳定，方便 diff）。"""
    lines: list[str] = []
    win = _WINDOW
    if win["minimized"]:
        lines.append("窗口: 最小化（看不到任何按钮；先发“还原”）")
    else:
        lines.append(f"窗口: {win['width']}x{win['height']}" + (" 全屏" if win["fullscreen"] else ""))
    lines.append(f"阶段: {state.get('phase', 'empty')}")
    lines.append(f"操作者: {(choices.get('owner') or {}).get('agent_id') or '无（先 claim）'}")
    for c in choices.get("choices", []):
        mark = "可点" if c["enabled"] else "不可点"
        lines.append(f"[{c['id']}] {c['label']} — {mark}" + ("" if c["enabled"] else f"（{c['reason']}）"))
    for i, msg in enumerate((chat or [])[-6:]):
        lines.append(f"对话{i + 1}: {msg}")
    data = state.get("selected") and state.get("selected").rsplit("\\", 1)[-1]
    lines.append(f"选中图: {data or '无'}")
    lines.append(f"模型: {'有' if state.get('glb_path') else '无'} / STL: {'有' if state.get('stl_path') else '无'}")
    return "\n".join(lines)


def _bump() -> str:
    text = _REV["text"]
    _REV["n"] += 1
    return text


def live_sessions() -> list[dict]:
    """当前还活着的界面会话。

    2026-12-06：与 Gradio 组件 tick（_ui_observation）用**同一份**存储，
    不再自建一套“页面快照”（两套会导致 sessions 永远是 0）。
    """
    now = time.time()
    out = []
    try:
        store = _d.get_ui_sessions()
    except AttributeError:
        store = {}
    for sid, snap in list(store.items()):
        age = now - snap.get("ts", 0)
        if age <= 60.0:
            out.append({"session_id": sid, "project_id": snap.get("project_id", ""),
                        "age_s": round(age, 1), "count": len(snap.get("elem_ids") or [])})
    return out


def current(chat: list[str] | None = None, session_id: str = "", project_id: str | None = None) -> dict:
    """返回整屏文字 + 相对上次的增量行。

    必须绑定到一个真实的界面会话：没有就直接告诉 Agent “先打开铸想窗口”。
    """
    if not session_id:
        live = live_sessions()
        if not live:
            return {"rev": 0, "text": "界面: 未打开（没有活着的界面会话；请先双击铸想快捷方式）",
                    "diff": [], "changed": False, "window": dict(_WINDOW), "sessions": []}
        session_id = live[0]["session_id"]
        project_id = live[0]["project_id"]
    conv, state = _d.scoped_context(session_id, project_id or "")
    ch = _choices(state, session_id=session_id, project_id=project_id)
    text = screen_text(state, ch, chat)
    old = set(_REV["text"].splitlines())
    diff = [ln for ln in text.splitlines() if ln not in old]
    if text != _REV["text"]:
        _REV.update({"text": text, "n": _REV["n"] + 1, "ts": time.time()})
    return {"rev": _REV["n"], "text": text, "diff": diff,
            "changed": bool(diff), "window": dict(_WINDOW)}


def say(text: str, actor: str = "agent", session_id: str = "", project_id: str | None = None) -> dict:
    """Agent 唯一的控制入口：一行文字 = 一个动作。"""
    text = (text or "").strip()
    if not text:
        raise ValueError("空命令；请照抄屏幕里的一行，例如：点击 btn_gen")
    low = text.lower()
    if not session_id:
        live = live_sessions()
        if not live:
            raise ValueError("界面未打开：先双击铸想快捷方式再下命令")
        session_id, project_id = live[0]["session_id"], live[0]["project_id"]
    cur = _choices(session_id=session_id, project_id=project_id)
    by_id = {c["id"]: c for c in cur["choices"]}

    if low.startswith("点击 ") or low.startswith("点击"):
        target = text.split(maxsplit=1)[1].strip() if " " in text else ""
        for c in cur["choices"]:
            if c["id"] == target or c["elem_id"] == target:
                if not c["enabled"]:
                    raise PermissionError(f"这个按钮现在不可点：{target}（{c['reason']}）")
                # 2026-12-06：不直接调内部函数，而是入队，由**在线界面认领并真正点下去**
                cmd = _queue.enqueue(session_id, project_id or "", c["action"], {},
                                     actor=actor)
                return {"ok": True, "did": "click", "target": target, "queued": cmd}
        raise ValueError(f"屏幕上没有这个按钮：{target}；现有：{', '.join(by_id)}")

    if low.startswith("选择 "):
        cid = text.split(maxsplit=1)[1].strip()
        if cid not in by_id:
            raise ValueError(f"没有这个选项：{cid}")
        from .choices import choose
        return {"ok": True, "did": "choose", **choose(cid, {}, actor=actor)}

    if text.startswith("输入 ") or text.startswith("输入"):
        payload = text.split(maxsplit=1)[1].strip() if " " in text else ""
        if not payload:
            raise ValueError("输入后面要跟文字")
        return {"ok": True, "did": "input", "result": _d.dispatch("chat.send", {"text": payload}, actor=actor)}

    if low.startswith("滚动"):
        parts = text.split()
        direction = parts[1] if len(parts) > 1 else "down"
        ticks = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 3
        if direction not in ("up", "down", "left", "right"):
            raise ValueError("滚动方向只能是 up/down/left/right")
        return {"ok": True, "did": "scroll", "direction": direction, "ticks": ticks}

    if text in ("全屏", "退出全屏", "最小化", "还原"):
        _WINDOW["fullscreen"] = text == "全屏" or (text == "退出全屏" and False)
        if text == "退出全屏":
            _WINDOW["fullscreen"] = False
        _WINDOW["minimized"] = text == "最小化"
        if text == "还原":
            _WINDOW["minimized"] = False
        _bump()
        return {"ok": True, "did": "window", "window": dict(_WINDOW)}

    allowed = "点击 <id> / 选择 <id> / 输入 <文字> / 滚动 down 3 / 全屏 / 最小化 / 还原"
    raise ValueError(f"听不懂：{text}。可用：{allowed}")
