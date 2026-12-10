# -*- coding: utf-8 -*-
"""3D 建模的"提交内存"保护（2026-12-10 星枢实测崩过一次后加的）。

现场：台灯那张图，出图刚结束、系统还没回收干净，可用提交内存只剩 3.0 GB，
hunyuan 3D 需要约 7.6 GB → python311.dll 0xc0000005 崩溃，日志停在"3D 生成…"，
用户看到的是"建模没反应/闪退"。

保护策略：可用提交内存低就自动降八叉树（768 面那档没必要为了一张预览图崩进程）：
    < 7.0 GB → 256
    < 5.5 GB → 192
显存封顶（_octree_cap_by_vram）仍然独立生效，两者取小。
"""
import backend.pipeline as P


def _patch(monkeypatch, vram_gb: float, free_gb: float):
    monkeypatch.setattr(P, "_vram_gb", lambda: vram_gb)
    monkeypatch.setattr(P, "_commit_free_gb", lambda: free_gb)


def test_提交内存不足时降到256(monkeypatch):
    _patch(monkeypatch, 6.0, 6.0)
    eff, cap = P._limit_3d_octree(384, {"runtime": {"max_3d_octree": 384}})
    assert eff == 256, (eff, cap)
    assert cap == 256


def test_提交内存很紧时降到192(monkeypatch):
    _patch(monkeypatch, 6.0, 3.0)
    eff, cap = P._limit_3d_octree(384, {"runtime": {"max_3d_octree": 384}})
    assert eff == 192, (eff, cap)


def test_内存充足时不动(monkeypatch):
    _patch(monkeypatch, 6.0, 12.0)
    eff, cap = P._limit_3d_octree(384, {"runtime": {"max_3d_octree": 384}})
    assert eff == 384 and cap == 384, (eff, cap)


def test_读不到数值时不擅自降档(monkeypatch):
    _patch(monkeypatch, 6.0, 0.0)
    eff, cap = P._limit_3d_octree(256, {"runtime": {"max_3d_octree": 384}})
    assert eff == 256 and cap == 384, (eff, cap)


def test_显存与提交内存两个上限取小(monkeypatch):
    # 显存 6 GB → 384；提交 6 GB → 256；结果必须取 256
    _patch(monkeypatch, 6.0, 6.0)
    eff, _cap = P._limit_3d_octree(512, {})
    assert eff == 256, eff
