# -*- coding: utf-8 -*-
"""提交内存预算（2026-12-05 现场：12 GB process-commit 限制 + 0xC0000005）。

真实场景：验证环境用 job object 把进程提交内存限到 12 GB；hy3dgen 加载 3.56 GB 权重时
原生分配失败 → 访问违例，日志没有任何 traceback。
"""
from __future__ import annotations

import pytest

from backend import memory_guard as mg


def test_need_estimate_scales_with_checkpoint():
    assert mg.need_for_checkpoint(0) == 0.0
    small = mg.need_for_checkpoint(0.5)
    big = mg.need_for_checkpoint(3.56)
    assert 0 < small < big
    assert big >= 7.0          # 3.56 GB 的 2mini 权重至少要 7 GB 量级


def test_job_limit_wins_when_tighter():
    system = mg.CommitInfo(limit_gb=135.7, available_gb=90.0, used_gb=45.7)
    info = mg.effective_limit(system, 12.0, 4.0)
    assert info.limit_gb == 12.0
    assert info.used_gb == 4.0
    assert info.available_gb == 8.0


def test_no_job_limit_keeps_system_numbers():
    system = mg.CommitInfo(limit_gb=135.7, available_gb=90.0, used_gb=45.7)
    assert mg.effective_limit(system, None, 4.0) == system


def test_unknown_limit_is_not_a_blocker(monkeypatch):
    monkeypatch.setattr(mg, "_win_commit", lambda: None)
    # 量不到就放行，不能因为量不到拦住用户
    assert mg.ensure_commit(999.0) is None


def test_ensure_commit_blocks_when_close():
    """系统页面文件未必能够增长，不能把不足的提交空间当作可用。"""
    info = mg.CommitInfo(limit_gb=12.0, available_gb=6.0, used_gb=6.0)
    with pytest.raises(RuntimeError):
        mg.ensure_commit(7.6, what="3D 模型", info=info)


def test_ensure_commit_raises_when_far_short():
    """差太多（< 50%）才拒绝，并给出能照做的提示。"""
    info = mg.CommitInfo(limit_gb=12.0, available_gb=2.0, used_gb=10.0)
    with pytest.raises(RuntimeError) as exc:
        mg.ensure_commit(7.6, what="3D 模型", info=info)
    msg = str(exc.value)
    assert "7.6" in msg and "2.0" in msg and "12.0" in msg
    assert "快速" in msg


def test_ensure_commit_passes_when_enough():
    info = mg.CommitInfo(limit_gb=12.0, available_gb=9.0, used_gb=3.0)
    assert mg.ensure_commit(7.6, info=info) is info
