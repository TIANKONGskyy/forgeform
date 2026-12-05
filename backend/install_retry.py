# -*- coding: utf-8 -*-
"""安装步骤的重试 + 多源兜底（2026-12-05）。

现场：gh-proxy 失败、github 直接 403，装 Hunyuan3D 一次就整步失败。
用户要求：**多路径兜底 + 自动多次重试**。

设计原则
--------
1. 每个"来源"内部先重试 N 次（同一源偶发 403/超时很常见，隔几秒就好）；
2. 一个源 N 次都失败，才换下一个源；
3. 每次尝试都留日志（第几次、哪个源、什么错），失败后能看出是哪一环；
4. 可配：`runtime.install_retries`（默认 3）、`runtime.retry_backoff_sec`（默认 5，指数增长上限 30）；
5. 取消（用户按停止）立即中断，不重试。
"""
from __future__ import annotations

import time
from typing import Callable, Iterable

DEFAULT_ATTEMPTS = 3
DEFAULT_BACKOFF = 5.0
MAX_BACKOFF = 30.0



# 哪些错误值得重试：超时/连接断/限流/5xx。
# 403/404/“No matching distribution”这类**确定性**失败重试只会白等，应立即换源。
_TRANSIENT_KEYWORDS = (
    "timeout", "timed out", "connection", "reset by peer", "remote disconnected",
    "temporarily", "temporary failure", "unreachable", "network", "ssl",
    "502", "503", "504", "429", "reader", "incomplete read", "broken pipe",
)

_TRANSIENT_TYPES = (TimeoutError, ConnectionError)


def is_transient(exc: BaseException) -> bool:
    if isinstance(exc, _TRANSIENT_TYPES):
        return True
    text = f"{type(exc).__name__}: {exc}".lower()
    return any(k in text for k in _TRANSIENT_KEYWORDS)


def retry_config(config: dict | None = None) -> tuple[int, float]:
    """从 config.json 的 runtime 段读重试参数。

    兼容传进来的是 Studio 的 `self.config`（可调用/方法）或 None。
    """
    if callable(config):
        try:
            config = config()
        except Exception:
            config = None
    if not isinstance(config, dict):
        config = {}
    runtime = (config or {}).get("runtime") or {}
    raw_attempts = runtime.get("install_retries")
    try:
        attempts = int(raw_attempts) if raw_attempts is not None else DEFAULT_ATTEMPTS
    except (TypeError, ValueError):
        attempts = DEFAULT_ATTEMPTS
    raw_backoff = runtime.get("retry_backoff_sec")
    try:
        backoff = float(raw_backoff) if raw_backoff is not None else DEFAULT_BACKOFF
    except (TypeError, ValueError):
        backoff = DEFAULT_BACKOFF
    return max(1, min(attempts, 10)), max(0.0, min(backoff, 60.0))


def retry_call(fn: Callable[[], object], *, what: str, attempts: int = DEFAULT_ATTEMPTS,
               backoff: float = DEFAULT_BACKOFF, log=print,
               should_abort: Callable[[], bool] | None = None,
               sleep: Callable[[float], None] = time.sleep,
               retry_if: Callable[[BaseException], bool] | None = None):
    """把 fn 重试 attempts 次；全失败则抛最后一次的异常。"""
    attempts = max(1, int(attempts))
    last: Exception | None = None
    for i in range(1, attempts + 1):
        if should_abort and should_abort():
            raise RuntimeError("任务已取消，可重试续传")
        try:
            return fn()
        except Exception as exc:          # noqa: BLE001 —— 安装步骤什么错都可能有
            last = exc
            if not (retry_if or is_transient)(exc):
                # 确定性失败（如 403）：不重试，立即交给上层换源
                raise
            if i >= attempts:
                break
            wait = min(MAX_BACKOFF, max(0.0, backoff) * (2 ** (i - 1)))
            log(f"{what} 第 {i}/{attempts} 次失败（{type(exc).__name__}: {str(exc)[:120]}），"
                f"{wait:.0f} 秒后重试")
            if wait:
                sleep(wait)
    assert last is not None
    raise last


def try_sources(sources: Iterable[tuple[str, Callable[[], object]]], *,
                what: str, attempts: int = DEFAULT_ATTEMPTS,
                backoff: float = DEFAULT_BACKOFF, log=print,
                should_abort: Callable[[], bool] | None = None,
                sleep: Callable[[float], None] = time.sleep) -> tuple[str, object]:
    """按顺序试多个来源；每个来源内部重试 attempts 次。

    返回 (成功的来源名, 结果)；全失败抛 RuntimeError，错误信息里带每个来源的失败原因。
    """
    errors: list[str] = []
    for name, fn in sources:
        if should_abort and should_abort():
            raise RuntimeError("任务已取消，可重试续传")
        try:
            result = retry_call(fn, what=f"{what}（{name}）", attempts=attempts,
                                backoff=backoff, log=log, should_abort=should_abort,
                                sleep=sleep)
            log(f"{what} 成功：{name}")
            return name, result
        except Exception as exc:          # noqa: BLE001 —— 单源失败就换下一个
            if should_abort and should_abort():
                raise RuntimeError("任务已取消，可重试续传")
            errors.append(f"{name}: {type(exc).__name__}: {str(exc)[:120]}")
            log(f"{what} 在 {name} 上失败，换下一个来源")
    raise RuntimeError(f"{what} 全部来源失败（{len(errors)} 个）：" + "；".join(errors[-4:]))
