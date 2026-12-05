# -*- coding: utf-8 -*-
"""安装重试 + 多源兜底（2026-12-05：gh-proxy 失败、github 403，一次就整步失败）。

用户要求：「多路径兜底 + 自动多次重试」。
"""
from __future__ import annotations

import pytest

from backend import install_retry as R


class Fake:
    """默认用“超时”这类可重试错误；传 transient=False 时用 403 这种确定性错误。"""
    def __init__(self, failures, transient=True):
        self.failures = list(failures)
        self.calls = 0
        self.transient = transient

    def __call__(self):
        self.calls += 1
        if self.failures:
            msg = self.failures.pop(0)
            raise (TimeoutError(msg) if self.transient else RuntimeError(msg))
        return f"ok{self.calls}"


def test_retry_succeeds_on_second_attempt():
    fn = Fake(["boom"])
    slept = []
    out = R.retry_call(fn, what="安装", attempts=3, backoff=1, log=lambda *a: None,
                       sleep=slept.append)
    assert out == "ok2" and fn.calls == 2
    assert slept == [1]


def test_retry_gives_up_after_attempts():
    fn = Fake(["a", "b", "c"])
    slept = []
    with pytest.raises((RuntimeError, TimeoutError)):
        R.retry_call(fn, what="安装", attempts=3, backoff=1, log=lambda *a: None,
                     sleep=slept.append)
    assert fn.calls == 3
    assert len(slept) == 2          # 最后一次失败后不再等


def test_backoff_grows_but_is_capped():
    slept = []
    fn = Fake(["x"] * 5)
    with pytest.raises((RuntimeError, TimeoutError)):
        R.retry_call(fn, what="安装", attempts=5, backoff=10, log=lambda *a: None,
                     sleep=slept.append)
    assert slept == [10, 20, 30, 30]     # 10/20/30/30（上限 30）


def test_abort_stops_retrying_immediately():
    fn = Fake(["x"] * 5)
    with pytest.raises(RuntimeError):
        R.retry_call(fn, what="安装", attempts=5, backoff=1, log=lambda *a: None,
                     should_abort=lambda: True, sleep=lambda _s: None)
    assert fn.calls == 0


def test_try_sources_falls_back_to_next_source():
    logs = []
    a = Fake(["403 forbidden"] * 3, transient=False)
    b = Fake([])
    name, out = R.try_sources([("gh-proxy", a), ("PyPI", b)], what="hy3dgen",
                              attempts=3, backoff=0, log=logs.append, sleep=lambda _s: None)
    assert name == "PyPI" and out == "ok1"
    assert a.calls == 1                 # 403 这类确定性错误不重试，直接换源
    assert any("gh-proxy" in line for line in logs)


def test_try_sources_all_fail_reports_each():
    with pytest.raises(RuntimeError) as exc:
        R.try_sources([("a", Fake(["x"])), ("b", Fake(["y"]))], what="安装",
                      attempts=1, backoff=0, log=lambda *a: None, sleep=lambda _s: None)
    msg = str(exc.value)
    assert "a:" in msg and "b:" in msg and "全部来源失败" in msg


def test_retry_config_reads_runtime_and_clamps():
    assert R.retry_config({}) == (3, 5.0)
    assert R.retry_config({"runtime": {"install_retries": 5, "retry_backoff_sec": 2}}) == (5, 2.0)
    assert R.retry_config({"runtime": {"install_retries": 999, "retry_backoff_sec": 999}}) == (10, 60.0)
    assert R.retry_config({"runtime": {"install_retries": 0}}) [0] == 1


def test_deterministic_error_is_not_retried():
    fn = Fake(["403 Client Error: Forbidden"], transient=False)
    with pytest.raises(RuntimeError):
        R.retry_call(fn, what="安装", attempts=3, backoff=0, log=lambda *a: None,
                     sleep=lambda _s: None)
    assert fn.calls == 1          # 403 不重试，立即交给上层换源
