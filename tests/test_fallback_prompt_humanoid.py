# -*- coding: utf-8 -*-
"""回归：兜底模板把人形/动漫词翻成「零件」（2026-12-18 实测）。

现场：用户说「一个机械风格的动漫人物，卡通风格」，扩写调用 502 走了兜底，
兜底词表里只有「机械」→ mechanical part，没有「动漫人物/卡通」→ 最终提示词是
  three-quarter view ..., mechanical part, clearly defined head, arms, legs, ...
图出来当然不像动漫人物，日志里“实际提交给模型(288字符)”可直接对上。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import backend.describer as de  # noqa: E402


def test_mechanical_anime_character_is_character_not_part():
    zh = "一个机械风格的动漫人物‘，卡通风格"
    out = de._safe_english_template(zh)
    low = out.lower()
    assert "anime character" in low, out
    assert "mechanical part" not in low, out
    assert "cartoon style" in low, out
    assert "mecha style" in low, out


def test_plain_character_words():
    assert "anime character" in de._safe_english_template("动漫人物").lower()
    assert "cartoon character" in de._safe_english_template("卡通人物").lower()
    assert "character" in de._safe_english_template("一个戴帽子的人物").lower()


def test_existing_object_mapping_unchanged():
    # 加了人物词以后，原本的物件词表不能被抢走最长匹配
    assert "mechanical keyboard" in de._safe_english_template("键盘").lower()
    assert "arch bridge" in de._safe_english_template("多孔拱桥").lower()
