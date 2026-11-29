# -*- coding: utf-8 -*-
"""阶段机与模型策略的测试（2026-11-29）。"""
import pytest

from backend import phase_machine as P
from backend import model_policy as MP


@pytest.mark.parametrize("raw,expect", [
    ("confirm", "confirm"),
    (" 3D ", "3d"),
    ("selcting", "empty"),      # 拼错 → 收敛，而不是让按钮消失
    (None, "empty"),
    ("", "empty"),
])
def test_normalize(raw, expect):
    assert P.normalize(raw) == expect


def test_all_phases_have_transition_table():
    for ph in P.PHASES:
        assert ph in P.ALLOWED, f"{ph} 缺少转移表"
        assert isinstance(P.ALLOWED[ph], frozenset)


def test_can_transition_basics():
    assert P.can_transition("confirm", "generating")
    assert P.can_transition("generating", "selecting")
    assert P.can_transition("selecting", "3d")
    assert P.can_transition("3d", "stl")
    # 非法：从 empty 直接到 stl
    assert not P.can_transition("empty", "stl")


def test_next_helpers():
    assert P.next_after_image(True) == "selecting"
    assert P.next_after_image(False) == "confirm"
    assert P.next_after_image(True, failed=True) == "confirm"
    assert P.next_after_3d(True) == "stl"
    assert P.next_after_3d(False) == "selecting"


def test_buttons_phase_never_unknown():
    assert P.buttons_visible_phase("weird") == "empty"
    assert P.buttons_visible_phase("selecting") == "selecting"


def test_model_policy_returns_installed_or_explains():
    key, note = MP.pick("image", "no_such_model_xyz")
    installed = MP.available("image")
    if installed:
        assert key in installed
        assert note
    else:
        assert key == "no_such_model_xyz"


def test_pick_image_prefers_requested_when_installed():
    installed = MP.available("image")
    if not installed:
        pytest.skip("本机没有已装出图模型")
    k = installed[0]
    assert MP.pick_image({"image_model": k}) == k
