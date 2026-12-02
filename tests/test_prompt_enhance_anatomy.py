# -*- coding: utf-8 -*-
"""提示词扩写（解剖约束 + 正向/负向）的测试（2026-12-02）。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend import prompt_enhance as P


def test_biped_character_gets_two_legs():
    c = P.anatomy_clause("一只卡通狐狸，站立")
    assert "two legs" in c and "two arms" in c
    # 明确"站立/卡通"优先于四足
    assert "four legs" not in c


def test_quadruped_gets_four_legs():
    c = P.anatomy_clause("一只猫")
    assert "four legs" in c


def test_object_gets_no_anatomy_clause():
    assert P.anatomy_clause("一个手机支架") == ""
    assert P.anatomy_clause("一个六边形笔筒") == ""


def test_negative_mentions_extra_limbs():
    neg = P.negative_for("一只卡通狐狸")
    for kw in ("extra limbs", "three legs", "deformed"):
        assert kw in neg


def test_offline_enhance_returns_negative_and_clause():
    d = P.offline_enhance("一只站立的卡通狐狸")
    assert d["negative"]
    assert "two legs" in d["image"]
    assert d["three_d"]


def test_enhance_with_fallback_adds_clause_when_llm_forgets():
    def fake_llm(_p):
        return "a cartoon fox standing"

    sections, how = P.enhance_with_fallback("一只卡通狐狸，站立", fake_llm)
    assert how == "llm"
    assert "two legs" in sections["image"]
    assert sections["negative"]


def test_size_extraction_unchanged():
    assert P.extract_size_mm("做一个 90mm 的笔筒") == 90
    assert P.extract_size_mm("直径 9 厘米") == 90
