from backend.describer import _force_single_object


def test_recognized_single_object_gets_explicit_count():
    assert _force_single_object('a red ceramic mug on a wooden table, simple background') == (
        'a single red ceramic mug on a wooden table, simple background')
    assert _force_single_object('a single red mug, white background') == (
        'a single red mug, white background')


def test_explicit_group_is_not_rewritten():
    assert _force_single_object('a pair of shoes, on a table') == 'a pair of shoes, on a table'
    assert _force_single_object('a group of mugs, on a table') == 'a group of mugs, on a table'
