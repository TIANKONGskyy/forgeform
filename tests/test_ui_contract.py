# -*- coding: utf-8 -*-
"""UI 契约测试：位置参数一漂移就红（2026-11-29）。

回应"修一个冒一堆"：把最难发现的回归（输出元数/顺序错位）变成必红测试。
"""
import re
from pathlib import Path

import pytest

from backend import ui_contract as UC

ROOT = Path(__file__).resolve().parent.parent


def _app_ui_outputs() -> list[str]:
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    m = re.search(r"ui_outputs\s*=\s*\[(.*?)\]", src, flags=re.S)
    assert m, "app.py 里找不到 ui_outputs"
    return [x.strip() for x in m.group(1).replace("\n", " ").split(",") if x.strip()]


def test_contract_unique():
    assert len(set(UC.OUTPUT_FIELDS)) == uc_n() == 14


def uc_n() -> int:
    return len(UC.OUTPUT_FIELDS)


def test_expected_len():
    assert UC.expected_len() == 16          # msg + state + 14
    assert UC.expected_len(with_msg=False) == 15


def test_assert_len_rejects_drift():
    with pytest.raises(AssertionError):
        UC.assert_len([None] * 15)
    UC.assert_len([None] * 16)
    UC.assert_len([None] * 15, with_msg=False)


def test_app_ui_outputs_matches_contract():
    names = _app_ui_outputs()
    assert names == list(UC.OUTPUT_FIELDS), (
        f"app.py 的 ui_outputs 与契约不一致：\n实际 {names}\n应为 {list(UC.OUTPUT_FIELDS)}"
    )


def test_every_update_ui_call_is_complete():
    """app.py 里每个 `*_update_ui(` 的调用点数量不应少于 handler 数（防漏改）。"""
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    for f in (ROOT / "ui").glob("*.py"):
        src += "\n" + f.read_text(encoding="utf-8")
    calls = len(re.findall(r"\*(?:D\.)?_update_ui\(", src))
    assert calls >= 6, f"只找到 {calls} 处 *_update_ui 调用，疑似漏改"


def test_state_recovery_rolls_back_stale_phases():
    from backend.state_recovery import recover_stale_phase

    out, note = recover_stale_phase({"phase": "generating", "candidates": ["a.jpg"]})
    assert out["phase"] == "selecting" and note

    out2, _ = recover_stale_phase({"phase": "3d", "candidates": [], "glb_path": ""})
    assert out2["phase"] == "confirm"

    out3, _ = recover_stale_phase({"phase": "3d", "glb_path": "x.glb"})
    assert out3["phase"] == "stl"

    out4, _ = recover_stale_phase({"phase": "generating"}, running=True)
    assert out4["phase"] == "generating"
