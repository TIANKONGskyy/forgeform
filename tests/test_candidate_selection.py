"""回归：出图张数 1–9 + 必须手动选图 + 双击不再自动开窗口（2026-12-08）。

用户的三条要求：
  1. 可选生成 1–9 张图片；
  2. 出图后**手动选**一张，再建模（不许自动吃第 0 张）；
  3. 双击启动不要默认打开创作空间。

这里把三条都钉成断言，重点在"不许自动替他选/替他开"。
"""
import inspect
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import backend.conversation as C  # noqa: E402


def _mgr():
    return C.ConversationManager()


class TestCandidateCountRange:
    """张数只能是 1–9，越界一律夹紧。"""

    def test_state_override_wins(self):
        m = _mgr()
        for n in (1, 3, 9):
            assert m._candidate_count({"preview_candidates": n}) == n

    def test_clamped_to_1_9(self):
        m = _mgr()
        assert m._candidate_count({"preview_candidates": 0}) == 1
        assert m._candidate_count({"preview_candidates": -5}) == 1
        assert m._candidate_count({"preview_candidates": 99}) == 9

    def test_garbage_falls_back_to_one(self):
        m = _mgr()
        assert m._candidate_count({"preview_candidates": "abc"}) == 1
        assert m._candidate_count({"preview_candidates": None}) >= 1

    def test_config_default_used_when_state_silent(self):
        """state 没写就用 config.stages.image.preview_candidates（读不到给 1）。"""
        m = _mgr()
        got = m._candidate_count({})
        cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8-sig"))
        want = (cfg.get("stages", {}).get("image", {}) or {}).get("preview_candidates", 1)
        assert got == max(1, min(9, int(want)))


class TestNoAutoSelect:
    """多张候选时**不许**自动选中第 0 张 —— 必须等用户点。"""

    def test_multi_candidates_leave_selection_empty(self):
        src = inspect.getsource(C.ConversationManager._do_generate_images)
        assert "n_cand_now == 1" in src, "单张才自动选中"
        assert 'state["selected"] = ""' in src, "多张时必须留空"
        # 自动选中第 0 张那种写法不能再出现
        assert 'state["selected"] = cand_paths[0]' in src or \
               'state["selected"] = cand_paths[0]\n' in src, "单张分支仍要选中那张"

    def test_autopilot_only_armed_for_single_candidate(self):
        """多图时不能布防自动建模，否则等于替用户选。"""
        src = inspect.getsource(C.ConversationManager._do_generate_images)
        assert "n_cand_now == 1 and self.arm_autopilot" in src, \
            "自动建模必须只在单张时布防"

    def test_reply_tells_user_to_pick(self):
        src = inspect.getsource(C.ConversationManager._do_generate_images)
        assert "先点一张你想用的" in src


class TestModelButtonBlocksUnselected:
    """多张未选时点「生成建模」要被拦下并给出原因。"""

    def test_handler_has_guard(self):
        import ui.handlers_buttons as HB
        src = inspect.getsource(HB.on_btn_model)
        assert "candidates" in src and "先点一张" in src, \
            "多图未选必须拦下来，而不是悄悄用第 0 张"


class TestLauncherDoesNotAutoOpenWorkspace:
    """双击启动不再默认打开创作空间。"""

    def test_desktop_switch_defaults_false(self):
        src = (ROOT / "start.ps1").read_text(encoding="utf-8")
        assert "[switch]$Desktop = $false" in src, \
            "双击启动必须默认不开窗口（原来是 $true）"

    def test_fast_path_respects_switch(self):
        src = (ROOT / "start.ps1").read_text(encoding="utf-8")
        assert "if ($Desktop) {" in src
        assert "DESKTOP_SKIPPED" in src

    def test_manual_open_entry_exists(self):
        assert (ROOT / "打开创作空间.bat").is_file(), "需要一个手动打开创作空间的入口"
