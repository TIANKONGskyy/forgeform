import json
import re

import pytest

from ui import sidebar


@pytest.mark.parametrize('phase,expected', [
    ('empty', ['', '', '', '']),
    ('confirm', ['active', '', '', '']),
    ('refining', ['active', '', '', '']),
    ('generating', ['active', '', '', '']),
    ('selecting', ['done', 'active', '', '']),
    ('editing', ['done', 'active', '', '']),
    ('3d', ['done', 'done', 'active', '']),
    ('stl', ['done', 'done', 'done', 'done']),
    ('done', ['done', 'done', 'done', 'done']),
    ('thinking', ['', '', '', '']),
])
def test_workflow_intermediate_phases_do_not_complete_future_steps(phase, expected, tmp_path, monkeypatch):
    monkeypatch.setattr(sidebar, 'ROOT', tmp_path)
    rendered = sidebar.build_sidebar({'phase': phase})
    actual = re.findall(r'<div class="pipe-step(?: (\w+))?">', rendered)
    assert actual == expected


def test_sidebar_escapes_user_and_model_text_and_encodes_file_url(tmp_path, monkeypatch):
    monkeypatch.setattr(sidebar, 'ROOT', tmp_path)
    (tmp_path / 'config.json').write_text(json.dumps({
        'models': {'image': {'a': {'name': '<img src=x>'}}, 'active': {'image': 'a'}}
    }), encoding='utf-8')
    image = tmp_path / 'a # & b.png'
    image.write_bytes(b'image')
    rendered = sidebar.build_sidebar({
        'folder': '<script>x</script>',
        'phase': '<bad>',
        'auto_params': {'style': '<b>wood</b>', 'color': 'red & blue', 'model': '"evil"'},
        'selected': str(image),
    })
    assert '<script>' not in rendered and '&lt;script&gt;' in rendered
    assert '<bad>' not in rendered and '&lt;bad&gt;' in rendered
    assert '<b>wood</b>' not in rendered and '&lt;b&gt;wood&lt;/b&gt;' in rendered
    assert 'red &amp; blue' in rendered and '&quot;evil&quot;' in rendered
    assert '<img src=x>' not in rendered and '&lt;img src=x&gt;' in rendered
    assert 'a%20%23%20%26%20b.png' in rendered
