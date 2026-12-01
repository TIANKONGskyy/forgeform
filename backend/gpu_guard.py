# -*- coding: utf-8 -*-
"""显存/模型并发防护（2026-11-28）。

为什么需要
----------
这台机器只有一张 32G 卡，而铸想会同时用到三类吃显存的东西：

    ComfyUI（出图/贴图/多视图）· hy3dgen 直连（建模）· 对话模型（Strata/Ollama）

用户真实会踩的：先出图（ComfyUI 占 16–24G），接着点建模 → 两头都占着 → OOM，
然后界面只报一句 "CUDA out of memory"。

这个模块做三件事：
1. **同一进程内同一时刻只允许一个"重活"**（hold）
2. 槽位忙时等待或明确拒绝；不自动释放其他服务的模型
3. 记录持有者与等待数量，供 UI/日志展示

不做的事：不主动杀进程、不改 ComfyUI 内部策略 —— 只做顺序与让出。
"""
from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field

# 让出回调：按注册顺序调用（先释放最占显存的）
_RELEASERS: list[tuple[str, callable]] = []
_LOCK = threading.RLock()
_CONDITION = threading.Condition(_LOCK)
_STATE = {"holder": None, "since": 0.0, "waiting": 0, "last_release": ""}
_OWNER: int | None = None
_STACK: list[tuple[object, str, float]] = []


def register_releaser(name: str, fn) -> None:
    """注册"把显存让出来"的回调（例如 pipeline._free_vram）。"""
    with _LOCK:
        if name not in [n for n, _ in _RELEASERS]:
            _RELEASERS.append((name, fn))


def _release_all(keep: str = "") -> list[str]:
    freed = []
    for name, fn in list(_RELEASERS):
        if name == keep:
            continue
        try:
            fn()
            freed.append(name)
        except Exception:
            pass
    return freed


@dataclass
class Guard:
    """重活占用器。用 with gpu_guard.hold("image") 包住生成逻辑。"""

    kind: str
    wait_s: float = 0.0
    released: list[str] = field(default_factory=list)

    def __enter__(self):
        global _OWNER
        owner = threading.get_ident()
        deadline = time.monotonic() + max(0.0, self.wait_s)
        with _CONDITION:
            if _OWNER is not None and _OWNER != owner:
                _STATE["waiting"] += 1
                try:
                    while _OWNER is not None:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise RuntimeError(f"显卡正被「{_STATE['holder']}」占用，请等待当前任务结束")
                        _CONDITION.wait(remaining)
                finally:
                    _STATE["waiting"] -= 1
            _OWNER = owner
            _STACK.append((self, self.kind, time.time()))
            _STATE["holder"] = self.kind
            _STATE["since"] = _STACK[-1][2]
        return self

    def __exit__(self, *exc):
        global _OWNER
        with _CONDITION:
            if not _STACK or _STACK[-1][0] is not self or _OWNER != threading.get_ident():
                raise RuntimeError("GPU 任务槽位退出顺序错误")
            _STACK.pop()
            if _STACK:
                _, _STATE["holder"], _STATE["since"] = _STACK[-1]
            else:
                _STATE["holder"] = None
                _STATE["since"] = 0.0
                _OWNER = None
                _CONDITION.notify_all()
        return False


def hold(kind: str, wait_s: float = 0.0) -> Guard:
    """占用一个"重活"槽位；kind 形如 image / mesh / paint / rig / motion。"""
    return Guard(kind, wait_s)


@contextmanager
def exclusive(kind: str, wait_s: float = 0.0):
    with hold(kind, wait_s):
        yield


def status() -> dict:
    with _LOCK:
        return {
            "holder": _STATE["holder"],
            "busy_s": round(time.time() - _STATE["since"], 1) if _STATE["holder"] else 0,
            "waiting": _STATE["waiting"],
            "last_release": _STATE["last_release"],
            "releasers": [n for n, _ in _RELEASERS],
        }


def busy_message() -> str:
    st = status()
    if not st["holder"]:
        return ""
    return (f"显卡正被「{st['holder']}」占着（已 {st['busy_s']:.0f}s）。"
            f"等它跑完再试；如果卡住了，重启一次铸想会释放。")


def guarded(kind: str, wait_s: float = 0.0):
    """装饰器：把函数体包进 hold(kind)，退出自动释放。"""
    import functools

    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*a, **k):
            with hold(kind, wait_s):
                return fn(*a, **k)

        wrapper._ff_guarded = True
        wrapper._ff_kind = kind
        return wrapper
    return deco
