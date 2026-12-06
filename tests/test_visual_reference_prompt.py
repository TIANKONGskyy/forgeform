from backend.prompt_enhance import offline_enhance, recognizable_structure, visual_reference_prompt
from backend import describer


def test_print_settings_are_removed_but_visual_detail_and_count_survive():
    source = '用 PLA 打印两只蓝色陶瓷猫，直径80毫米，层高0.2mm，3个孔'
    result = visual_reference_prompt(source)
    assert 'PLA' not in result and '80毫米' not in result and '0.2mm' not in result
    assert '两只' in result and '蓝色' in result and '陶瓷' in result and '3个孔' in result


def test_print_dimensions_do_not_change_the_stored_requirement():
    source = '一个红色马克杯，直径80mm，不要底座'
    result = offline_enhance(source)
    assert '80mm' not in result['image'] and '80mm' in result['three_d']
    assert '红色马克杯' in result['image'] and '不要底座' in result['image']


def test_multiplicity_is_not_replaced_by_single_object():
    result = offline_enhance('两只猫，并排站立')['image']
    assert '两只猫' in result and 'single object' not in result
    assert 'single object' not in describer._ensure_readable_structure('two cats', '两只猫')


def test_excluded_handle_and_base_are_not_reintroduced():
    result = recognizable_structure('一个不要把手、无底座的杯子')
    assert 'handle' not in result and 'base' not in result


def test_explicit_visible_lettering_is_not_stripped():
    source = '一个红色杯子，杯身写着 80mm'
    assert visual_reference_prompt(source) == source


def test_visible_material_and_relative_geometry_are_preserved():
    source = 'a ceramic cup, twice as tall as wide, three holes, 80mm high'
    result = visual_reference_prompt(source)
    assert 'ceramic' in result and 'twice as tall' in result and 'three holes' in result
    assert '80mm' not in result


def test_enhancer_sends_clean_request_to_llm(monkeypatch):
    monkeypatch.setattr(describer, '_IMG_EN_CACHE', {})
    seen = []
    def chat(prompt, **kwargs):
        seen.append(prompt)
        return 'a red ceramic mug with three holes'
    monkeypatch.setattr(describer, '_chat_call', chat)
    result = describer.enhance_image_prompt('红色陶瓷马克杯，直径80mm，3个孔，打印材料PLA')
    request = seen[0].split('User requirement (Chinese):', 1)[1]
    assert '80mm' not in request and 'PLA' not in request
    assert '3个孔' in request and '陶瓷' in request
    assert 'red ceramic mug' in result
