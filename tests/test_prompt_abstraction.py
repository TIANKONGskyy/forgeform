# -*- coding: utf-8 -*-
"""提示词去“抽象化”（笔记本 #61 A/B 实测：同一 SD1.5，只换提示词就从雕塑变成真猫）。

根因链：
  用户说「简洁造型」→ 扩写模型写成 sleek / minimalist / clean lines /
  no realistic skin or pores / smooth brushed metal surfaces →
  SD1.5 理解成“不要细节” → 输出抽象曲面。

而且清理函数 `_remove_unrequested_abstraction` / `_ensure_subject_framing`
写了却**从没被调用**，等于没有。
"""
from __future__ import annotations

from backend import describer


def _clean(raw: str, zh: str) -> str:
    from backend.prompt_enhance import requests_multiple_subjects
    en = describer._clean_image_prompt(raw, force_single=not requests_multiple_subjects(zh))
    en = describer._remove_unrequested_abstraction(en, zh)
    return describer._ensure_readable_structure(en, zh)


def test_detail_killing_words_are_removed():
    raw = ("sleek modern design, minimalist silhouette, clean lines, "
           "a stainless steel cat figurine, smooth brushed metal surfaces, "
           "no realistic skin or pores, plain white background")
    out = _clean(raw, "一个不锈钢猫咪摆件，简洁造型")
    low = out.lower()
    for bad in ("sleek", "minimalist", "clean lines", "no realistic"):
        assert bad not in low, out
    assert "stainless steel cat" in low
    assert "white background" in low


def test_animal_gets_readable_structure_words():
    out = _clean("a stainless steel cat figurine, plain white background", "一个不锈钢猫咪摆件")
    low = out.lower()
    assert "readable silhouette" in low
    assert "ears" in low and "legs" in low
    assert "readable silhouette" in low


def test_mechanical_subject_gets_no_anatomy_words():
    out = _clean("a brushed aluminium gearbox, plain white background", "一个铝合金齿轮箱")
    low = out.lower()
    assert "readable silhouette" in low
    assert "ears" not in low


def test_explicit_minimalism_request_is_respected():
    """用户真的要求极简时不删（这里只验证清理函数本身不吞词条）。"""
    raw = "minimalist steel vase, plain white background"
    out = describer._remove_unrequested_abstraction(raw, "要极简风格的花瓶")
    assert "minimalist" in out.lower()


def test_structure_guard_is_idempotent():
    once = _clean("a steel duck, plain white background", "一只不锈钢鸭子")
    twice = describer._ensure_readable_structure(once, "一只不锈钢鸭子")
    assert twice.lower().count("clearly readable silhouette") == 1
