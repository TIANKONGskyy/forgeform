# -*- coding: utf-8 -*-
"""UI 烟雾测试：真驱动 handler，校验每次 yield 的元数（2026-11-29）。

两种形状：
- 发送类（on_submit）：("", state, *14 UI) = 16
- 按钮类（on_btn_*）：(state, *14 UI)   = 15

这些 handler 不需要构建 Gradio Blocks（只调 _update_ui 生成 update 字典），
所以跑得快；能抓到"某个分支多返回一个值"这类只在运行时才炸的错。
"""
import pytest

pytest.importorskip("gradio")

import app as A                       # noqa: E402
from backend import ui_contract as UC  # noqa: E402

N_UI = UC.ui_count()          # 14
WANT_SEND = 2 + N_UI          # 16
WANT_BTN = 1 + N_UI           # 15


def _lens(gen, want, need=1):
    out = []
    for item in gen:
        assert isinstance(item, tuple), f"yield 不是 tuple：{type(item)}"
        out.append(len(item))
        if len(out) >= need and all(n == want for n in out):
            break
    return out


@pytest.fixture()
def st():
    return {"phase": "confirm", "candidates": [], "glb_path": "", "conversation": []}


def test_update_ui_returns_contract_count():
    vals = A._update_ui({"phase": "confirm", "candidates": []})
    assert len(vals) == N_UI, f"_update_ui 返回 {len(vals)} 个，契约要求 {N_UI}"


def test_on_submit_yields_send_shape(monkeypatch, st):
    monkeypatch.setattr(A.conv, "handle_user_input",
                        lambda text, state=None: {"project": state, "reply": "ok", "images": []})
    monkeypatch.setattr(A, "agent_enabled", lambda: False, raising=False)
    lens = _lens(A.on_submit("做一个杯子", st), WANT_SEND, need=2)
    assert lens and all(n == WANT_SEND for n in lens), f"on_submit 长度异常：{lens}，应为 {WANT_SEND}"


def test_on_btn_new_yields_button_shape(monkeypatch, st):
    lens = _lens(A.on_btn_new(st), WANT_BTN, need=1)
    assert all(n == WANT_BTN for n in lens), f"on_btn_new 长度异常：{lens}，应为 {WANT_BTN}"


def test_on_btn_generate_yields_button_shape(monkeypatch, st):
    fake = {"project": {**st, "phase": "selecting", "candidates": ["x.jpg"]},
            "reply": "图好了", "images": ["x.jpg"]}
    monkeypatch.setattr(A.conv, "_do_generate_images", lambda s: fake)
    lens = _lens(A.on_btn_generate(st), WANT_BTN, need=2)
    assert all(n == WANT_BTN for n in lens), f"on_btn_generate 长度异常：{lens}，应为 {WANT_BTN}"
