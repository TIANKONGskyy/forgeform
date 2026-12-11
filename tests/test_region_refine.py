# -*- coding: utf-8 -*-
import pytest

from tools.region_refine import parse_box


def test_parse_box():
    assert parse_box("700,420,300,340") == (700, 420, 300, 340)
    assert parse_box("1，2，3，4") == (1, 2, 3, 4)
    with pytest.raises(ValueError):
        parse_box("1,2,3")
    with pytest.raises(ValueError):
        parse_box("1,2,0,4")
