# -*- coding: utf-8 -*-
"""并发防护与内置 GitHub 加速的测试（2026-11-28）。"""
from __future__ import annotations

import json
import pathlib


# ── gpu_guard ───────────────────────────────────────────────

def test_guard_serializes_heavy_jobs():
    """同线程嵌套后恢复外层任务，且不隐式释放共享服务。"""
    from backend import gpu_guard

    freed = []

    def releaser():
        freed.append(gpu_guard.status()["holder"])

    # 清空历史注册，避免污染其它测试
    gpu_guard._RELEASERS.clear()
    gpu_guard.register_releaser("fake_comfy", releaser)

    with gpu_guard.hold("image"):
        assert gpu_guard.status()["holder"] == "image"
        with gpu_guard.hold("mesh"):
            assert gpu_guard.status()["holder"] == "mesh"
            assert not freed
        assert gpu_guard.status()["holder"] == "image"
    assert gpu_guard.status()["holder"] is None


def test_guard_rejects_parallel_same_kind_and_preserves_owner():
    import threading
    from backend import gpu_guard

    entered = threading.Event()
    release = threading.Event()
    def first():
        with gpu_guard.hold("image"):
            entered.set()
            assert release.wait(5)
    thread = threading.Thread(target=first)
    thread.start()
    assert entered.wait(5)
    try:
        import pytest
        with pytest.raises(RuntimeError, match="占用"):
            with gpu_guard.hold("image", wait_s=0.05):
                pytest.fail("busy slot must not be shared")
        assert gpu_guard.status()["holder"] == "image"
    finally:
        release.set()
        thread.join(5)
    assert not thread.is_alive()
    assert gpu_guard.status()["holder"] is None


def test_guard_waiting_task_enters_only_after_release():
    import threading
    from backend import gpu_guard

    started, release, second_entered = threading.Event(), threading.Event(), threading.Event()
    def first():
        with gpu_guard.hold("image"):
            started.set()
            assert release.wait(5)
    def second():
        with gpu_guard.hold("mesh", wait_s=3):
            second_entered.set()
    a, b = threading.Thread(target=first), threading.Thread(target=second)
    a.start()
    assert started.wait(5)
    b.start()
    try:
        assert not second_entered.wait(0.1)
        assert gpu_guard.status()["holder"] == "image"
    finally:
        release.set()
        a.join(5)
        b.join(5)
    assert not a.is_alive() and not b.is_alive() and second_entered.is_set()
    assert gpu_guard.status()["holder"] is None


def test_guard_status_and_busy_message():
    from backend import gpu_guard

    gpu_guard._RELEASERS.clear()
    assert gpu_guard.busy_message() == ""
    with gpu_guard.hold("paint"):
        msg = gpu_guard.busy_message()
        assert "paint" in msg and "占着" in msg


def test_pipeline_methods_are_guarded():
    """出图/建模/多视图必须被包上（否则并发时仍会 OOM）。"""
    from backend.pipeline import Pipeline

    for name in ("generate_images", "generate_3d", "generate_3d_multiview"):
        assert getattr(getattr(Pipeline, name), "_ff_guarded", False), name


def test_capability_functions_are_guarded():
    from backend import capability_ui

    for name in ("do_rig", "do_paint", "do_refine", "do_multiview", "do_motion"):
        fn = getattr(capability_ui, name)
        assert getattr(fn, "_ff_guarded", False), name


# ── mirrors（内置 GitHub 加速）────────────────────────────────

def test_mirrors_prefix_only_github():
    from backend import mirrors

    urls = mirrors.gh_urls("https://github.com/a/b.zip")
    # 2026-12-07：实测代理全挂 → 直连排第一；但仍然不会只拼直连
    assert urls[0] == "https://github.com/a/b.zip"
    assert any(u.endswith("https://github.com/a/b.zip") for u in urls)
    out = mirrors.gh_url("https://github.com/a/b.zip")
    assert out.endswith("https://github.com/a/b.zip")
    # 非 github 不改
    assert mirrors.gh_url("https://hf-mirror.com/x/y") == "https://hf-mirror.com/x/y"


def test_mirrors_order_and_direct_fallback():
    from backend import mirrors

    urls = mirrors.gh_urls("https://raw.githubusercontent.com/a/b/c.txt")
    assert any(u.startswith("https://raw.githubusercontent.com/") for u in urls)
    assert len(urls) >= 2
    assert len(set(urls)) == len(urls)


def test_mirrors_config_override(tmp_path, monkeypatch):
    from backend import mirrors

    (tmp_path / "config.json").write_text(
        json.dumps({"network": {"github_mirrors": ["https://example-mirror/"]}}), encoding="utf-8")
    monkeypatch.setattr(mirrors, "ROOT", tmp_path)
    assert mirrors.mirrors() == ["https://example-mirror/"]
    assert mirrors.gh_url("https://github.com/a").startswith("https://example-mirror/")


def test_mirrors_env_override(monkeypatch):
    from backend import mirrors

    monkeypatch.setenv("FORGEFORM_GH_MIRROR", "https://env-mirror")
    assert mirrors.mirrors() == ["https://env-mirror/"]


def test_pip_args_shape():
    from backend import mirrors

    a = mirrors.pip_args()
    assert a[0] == "-i" and a[1].startswith("https://")
    assert "--trusted-host" in a

# ── 提示词扩写兜底 ────────────────────────────────────────

def test_extract_size_mm():
    from backend.prompt_enhance import extract_size_mm

    assert extract_size_mm("做个 90mm 的杯子") == 90.0
    assert extract_size_mm("9 厘米高") == 90.0
    assert extract_size_mm("1.2cm 的扣") == 12.0
    assert extract_size_mm("随便做个东西") is None


def test_offline_enhance_sections():
    from backend.prompt_enhance import offline_enhance

    s = offline_enhance("做个马克杯 90mm")
    assert "single object" in s["image"]
    assert "90mm" not in s["image"]
    assert "90mm" in s["three_d"]  # 制造尺寸仍保留，不能静默丢失
    assert offline_enhance("")["image"] == ""


def test_pipeline_enhance_never_silent(monkeypatch):
    """没有 LLM 时必须走规则兜底，不能静默返回原文。"""
    import backend.pipeline as pl

    monkeypatch.setattr(pl, "llm_enhance", lambda p: p)  # 模拟没有 LLM
    pipe = pl.Pipeline(str(pathlib.Path(__file__).resolve().parents[1] / "config.json"))
    out = pipe.enhance_prompt("做个笔筒")
    assert out != "做个笔筒"
    assert "single object" in out

# ── 稳定性：ComfyUI 掉线要能放弃（2026-11-28）────────────────

def test_comfy_poll_gives_up_when_offline():
    """生成中 ComfyUI 被关掉时，轮询必须有上限，且给可照做的提示。"""
    src = (pathlib.Path(__file__).resolve().parent.parent
           / "backend" / "comfy_client.py").read_text(encoding="utf-8")
    assert "fail_streak >= 18" in src, "缺少掉线放弃阈值（实测会无限轮询 10 分钟以上）"
    assert "ComfyUI 断开了" in src
    assert "重新打开 ComfyUI" in src


def test_pipeline_surfaces_backend_error():
    """「ComfyUI 未返回图片」不能吞掉底层原因（掉线/任务丢失）。"""
    src = (pathlib.Path(__file__).resolve().parent.parent
           / "backend" / "pipeline.py").read_text(encoding="utf-8")
    assert "_detail" in src
    assert "ComfyUI 断开了" not in src  # 文案在 client 里，pipeline 只透传
