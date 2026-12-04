# -*- coding: utf-8 -*-
"""创作流程轨（2026-12-04）：让用户随时知道"第几步 / 下一步点哪个"。

真实工作流：需求 → 出图 → 选图 → 建模 → 导出。
"""
from __future__ import annotations

import re

from ui import workflow_rail as wr


def _steps(html: str) -> list[str]:
    return re.findall(r'<li class="([^"]*)">', html)


def test_empty_state_points_at_requirement_step():
    html = wr.render({})
    marks = _steps(html)
    assert len(marks) == 5
    assert marks[0] == "is-now"
    assert all(m != "is-now" for m in marks[1:])
    assert "在下面描述" in html


def test_candidates_move_to_select_step():
    html = wr.render({"phase": "generating", "candidates": ["a.png", "b.png"]})
    marks = _steps(html)
    assert marks[2] == "is-now"
    assert "挑一张" in html


def test_glb_moves_to_model_step_and_marks_earlier_done():
    html = wr.render({"phase": "3d", "glb_path": "m.glb", "candidates": ["a.png"]})
    marks = _steps(html)
    assert marks[:3] == ["is-done"] * 3
    assert marks[3] == "is-now"


def test_stl_is_the_last_step():
    html = wr.render({"phase": "stl", "stl_path": "m.stl", "glb_path": "m.glb"})
    marks = _steps(html)
    assert marks[4] == "is-now"
    assert "导出 STL" in html


def test_auto_modeling_is_announced_with_cancel_hint():
    html = wr.render({"phase": "confirm", "candidates": ["a.png"], "auto_deadline": 1})
    assert "已布防自动建模" in html
    assert "取消" in html


def test_ring_html_is_kept_below_rail():
    html = wr.render({}, "<div id='ring-marker'></div>")
    assert "ring-marker" in html
    assert html.index("wf-rail") < html.index("ring-marker")


def test_unknown_phase_falls_back_to_first_step():
    assert _steps(wr.render({"phase": "weird"}))[0] == "is-now"
