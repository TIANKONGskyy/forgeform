import importlib
import json
from pathlib import Path

import pytest


def test_unsupported_models_are_hidden_but_existing_weights_remain_manageable(monkeypatch):
    from backend import model_manager, model_ui
    rows = [
        {'kind': '3d', 'key': 'trellis2', 'name': 'TRELLIS.2', 'installed': False},
        {'kind': '3d', 'key': 'trellis2_gguf', 'name': 'TRELLIS GGUF', 'installed': True},
        {'kind': '3d', 'key': 'hunyuan_mini', 'name': 'Hunyuan', 'installed': True},
    ]
    monkeypatch.setattr(model_manager, 'list_models', lambda: rows)
    choices = model_ui.choices()
    assert not any('3d/trellis2 ·' in choice for choice in choices)
    assert any('trellis2_gguf' in choice and '可删除' in choice for choice in choices)
    assert any('hunyuan_mini' in choice for choice in choices)
    with pytest.raises(RuntimeError, match='尚未接入'):
        model_manager.switch('3d', 'trellis2_gguf')


def test_creative_model_selector_omits_unsupported_and_motion_toggle_is_hidden(tmp_path, monkeypatch):
    from backend import project_manager as pm
    from ui import layout
    monkeypatch.setattr(pm, 'PROJECTS_DIR', tmp_path / 'projects')
    monkeypatch.setattr(layout, 'ROOT', tmp_path)
    (tmp_path / 'config.json').write_text(json.dumps({
        'models': {'image': {}, '3d': {'trellis2': {'name': 'TRELLIS'},
                                      'hunyuan_mini': {'name': 'Hunyuan'}}},
        'stages': {'3d': {'default_model': 'trellis2'}}
    }), encoding='utf-8')
    app = importlib.import_module('app')
    blocks = app.build()
    by_id = {getattr(c, 'elem_id', None): c for c in blocks.blocks.values()}
    assert all(value != 'trellis2' for _, value in by_id['model_3d_dd'].choices)
    assert any(value == 'hunyuan_mini' for _, value in by_id['model_3d_dd'].choices)
    assert by_id['motion_more_frames'].visible is False
