# -*- coding: utf-8 -*-
from tools.xingshu_doctor import _tier


def test_laptop_tiers_are_serial_and_have_all_three_capabilities():
    t = _tier(6)
    assert "2B" in t["llm"]
    assert "SD1.5" in t["image"]
    assert "2mini" in t["mesh"]
    assert "聊天" in t["order"] and "建模" in t["order"]
    assert "4B" in _tier(12)["llm"]
