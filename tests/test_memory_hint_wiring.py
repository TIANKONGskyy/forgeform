# -*- coding: utf-8 -*-
"""内存不足时的提示必须真的出现在用户看到的那句话里（2026-12-07 用户要求）。

用户原话：「建模出问题是因为建模那就加上提示，当用户因为内存太满而无法用大模型时
就提示用户清理内存再试」。

这里不测 memory_guard 单独的函数（那个另有覆盖），而是把
`ConversationManager._do_generate_3d` 整条失败路径跑一遍，检查**回复文本**。
"""
from types import SimpleNamespace

from PIL import Image

from backend import conversation as conv
from backend import pipeline as pl


def _state(tmp_path):
    img = tmp_path / "cand.png"
    Image.new("RGB", (8, 8), (255, 255, 255)).save(img)
    return {
        "folder": tmp_path.name,
        "path": str(tmp_path),
        "phase": "selecting",
        "selected": str(img),
        "candidates": [str(img)],
        "conversation": [],
        "auto_params": {},
    }


def _manager(monkeypatch, state, img):
    mgr = conv.ConversationManager.__new__(conv.ConversationManager)
    mgr.current_project = state
    mgr._interactive = False
    monkeypatch.setattr(conv.pm, "save_project", lambda s: None)
    monkeypatch.setattr(conv, "_free_tuned_for_gpu_work", lambda *a, **k: None)
    monkeypatch.setattr(conv, "_build_prompt", lambda s: "x")
    monkeypatch.setattr(mgr, "cancel_autopilot", lambda *a, **k: None)
    monkeypatch.setattr(mgr, "_enhance_selected", lambda s, p=None: img)
    return mgr


def test_3d_memory_failure_replies_with_actionable_hint(tmp_path, monkeypatch):
    state = _state(tmp_path)
    img = state["selected"]
    err = ("3D 模型 hunyuan_mini 需要约 7.6 GB 提交内存，当前只剩 3.0 GB"
           "（上限 19.1 GB，本进程已用 16.1 GB）")

    class Pipe:
        config = {"stages": {"3d": {"default_model": "mini"}}}
        state = SimpleNamespace()

        def generate_3d(self, **kwargs):
            raise RuntimeError(err)

    monkeypatch.setattr(pl, "Pipeline", Pipe)
    out = _manager(monkeypatch, state, img)._do_generate_3d(state)
    reply = out["reply"]

    assert "内存不够" in reply
    assert "7.6" in reply and "3.0" in reply
    for step in ("①", "②", "③", "④"):
        assert step in reply
    assert "虚拟内存" in reply
    # 技术原文不该顶在最前面 —— 用户看不懂
    assert not reply.startswith("3D 建模失败")


def test_3d_non_memory_failure_keeps_raw_error(tmp_path, monkeypatch):
    state = _state(tmp_path)
    img = state["selected"]

    class Pipe:
        config = {"stages": {"3d": {"default_model": "mini"}}}
        state = SimpleNamespace()

        def generate_3d(self, **kwargs):
            raise RuntimeError("输入图片不存在")

    monkeypatch.setattr(pl, "Pipeline", Pipe)
    reply = _manager(monkeypatch, state, img)._do_generate_3d(state)["reply"]
    assert "输入图片不存在" in reply
    assert "内存不够" not in reply


def test_3d_failed_result_with_memory_error_shows_hint(tmp_path, monkeypatch):
    """result.success=False 且 error 里写了内存不足 —— 也要走提示。"""
    state = _state(tmp_path)
    img = state["selected"]

    class Pipe:
        config = {"stages": {"3d": {"default_model": "mini"}}}
        state = SimpleNamespace()

        def generate_3d(self, **kwargs):
            return SimpleNamespace(
                success=False,
                error="加载模型失败：内存不足，需要约 7.6 GB 提交内存",
                output_path="",
            )

    monkeypatch.setattr(pl, "Pipeline", Pipe)
    reply = _manager(monkeypatch, state, img)._do_generate_3d(state)["reply"]
    assert "内存不够" in reply
    assert "①" in reply
