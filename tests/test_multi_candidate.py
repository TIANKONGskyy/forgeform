# -*- coding: utf-8 -*-
"""多候选图（出多张、自己挑一张）的回归测试（2026-12-09）。"""
from __future__ import annotations

import pytest

import backend.project_manager as pm
from backend import conversation as C
from backend.conversation import _cand_label


def _cands(tmp_path, n=4):
    outs = []
    for i in range(n):
        p = tmp_path / f"cand_{i}.jpg"
        p.write_bytes(b"\xff\xd8\xff\xe0" + bytes([i]) * 32)
        outs.append(str(p))
    return outs


def _mgr(tmp_path, candidates, selected=""):
    m = C.ConversationManager.__new__(C.ConversationManager)
    m.current_project = {"folder": "t", "path": str(tmp_path), "phase": "selecting",
                         "candidates": candidates, "selected": selected,
                         "auto_params": {"style": "写实"}}
    m._append_conversation = lambda *a, **k: None
    return m


def test_candidate_labels_do_not_overflow():
    """4 张以上时不能再写 'ABC'[3] —— 那会 IndexError（实测会吞掉整段选图反馈）。"""
    assert _cand_label(0) == "A"
    assert _cand_label(25) == "Z"
    assert _cand_label(26) == "27"
    assert _cand_label(30) == "31"


def test_select_fourth_candidate_works(tmp_path, monkeypatch):
    monkeypatch.setattr(pm, "save_project", lambda st: None)
    monkeypatch.setattr(pm, "save_selected_image", lambda *a, **k: None)
    cands = _cands(tmp_path, 4)
    m = _mgr(tmp_path, cands)
    out = m._do_select_image(m.current_project, 3)
    st = out["project"]
    assert st["selected_idx"] == 3
    assert st["selected"] == cands[3]
    assert "第 4 张" in out["reply"]


def test_3d_refuses_to_guess_when_multiple_candidates(tmp_path, monkeypatch):
    """多张候选且没选：不许静默拿第一张（agent 通道/外部 API 也一样）。"""
    monkeypatch.setattr(pm, "save_project", lambda st: None)
    cands = _cands(tmp_path, 3)
    m = _mgr(tmp_path, cands)
    r = m._do_generate_3d(m.current_project)
    assert "先点一张" in r["reply"]
    assert not (r["project"].get("glb_path") or "")


def test_single_candidate_still_auto_uses_it(tmp_path, monkeypatch):
    """只有一张时行为不变：不用点也能建（这条是老用户的路径）。"""
    import backend.reference_qc as qc

    monkeypatch.setattr(pm, "save_project", lambda st: None)
    monkeypatch.setattr(qc, "check_reference",
                        lambda p: {"ok": False, "severe": ["测试拦截"], "issues": [],
                                   "warnings": ["测试拦截"], "metrics": {}})
    cands = _cands(tmp_path, 1)
    m = _mgr(tmp_path, cands)
    r = m._do_generate_3d(m.current_project)
    # 单张候选不会被"先点一张"拦下，而是走到后面的体检环节（这里被测试桩拦下）
    assert "先点一张" not in r["reply"]
    assert "测试拦截" in r["reply"]
