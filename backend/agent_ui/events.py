# -*- coding: utf-8 -*-
"""Agent 通道 · 事件总线（2026-12-05，M2）。

用途：Agent/人在做什么，前端要能实时看到（焦点跳转 + 按钮高亮）。
实现：进程内环形队列 + Condition；`/agent/events` 用 SSE 推，SSE 断开时前端降级轮询。
"""
from __future__ import annotations

import itertools
import threading
import time
from collections import deque

_MAX = 200
_events: deque = deque(maxlen=_MAX)
_lock = threading.Condition()
_seq = itertools.count(1)


def publish(kind: str, **payload) -> dict:
    """kind: focus | action | menu | log"""
    evt = {"seq": next(_seq), "ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "kind": kind}
    evt.update(payload)
    with _lock:
        _events.append(evt)
        _lock.notify_all()
    return evt


def since(seq: int = 0) -> list[dict]:
    with _lock:
        return [e for e in _events if e["seq"] > seq]


def wait_for(seq: int = 0, timeout: float = 20.0) -> list[dict]:
    """等新事件（SSE 用）；超时返回空列表。"""
    deadline = time.monotonic() + max(0.0, timeout)
    with _lock:
        while True:
            fresh = [e for e in _events if e["seq"] > seq]
            if fresh:
                return fresh
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return []
            _lock.wait(remaining)


def clear() -> None:
    with _lock:
        _events.clear()
