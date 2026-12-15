import pytest
from backend.conversation import _extract_size_mm, _auto_style

@pytest.mark.parametrize('text,expected', [
 ('可用于3D建模的小狐狸，最终尺寸 80 毫米',80),
 ('8厘米高',80),('高度8.5cm',85),('壁厚2毫米，高80毫米',80),
 ('壁厚0.2cm，高8cm',80),('最终尺寸80mm',80)])
def test_dialogue_dimensions(text,expected):
 assert _extract_size_mm(text)==expected

def test_simple_style():
 assert _auto_style('圆润简洁的小狐狸')=='简约'
