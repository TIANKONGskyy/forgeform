import pytest

from backend import project_manager as pm


def test_delete_conversation_preserves_assets_and_other_projects(tmp_path, monkeypatch):
    monkeypatch.setattr(pm, 'PROJECTS_DIR', tmp_path)
    first = pm.create_project()
    first['conversation'] = [{'role': 'user', 'content': 'private prompt'}]
    first['user_prompt'] = 'private prompt'
    pm.save_project(first)
    asset = tmp_path / first['folder'] / 'model.glb'
    asset.write_bytes(b'3d')
    other = pm.create_project()
    pm.delete_project(first['folder'], confirmed=True)
    assert asset.read_bytes() == b'3d'
    assert [p['folder'] for p in pm.list_projects()] == [other['folder']]
    assert pm._load_conversation(asset.parent) == []
    assert 'private prompt' not in (asset.parent / 'meta.json').read_text(encoding='utf-8')
    with pytest.raises(ValueError):
        pm.save_project(first)


def test_delete_requires_confirmation_and_valid_project(tmp_path, monkeypatch):
    monkeypatch.setattr(pm, 'PROJECTS_DIR', tmp_path)
    state = pm.create_project()
    with pytest.raises(ValueError):
        pm.delete_project(state['folder'])
    assert len(pm.list_projects()) == 1
    with pytest.raises(ValueError):
        pm.delete_project('../outside', confirmed=True)
    with pytest.raises(FileNotFoundError):
        pm.delete_project('missing', confirmed=True)


def test_workspace_delete_confirmation_switches_to_new_conversation(tmp_path, monkeypatch):
    from unittest.mock import patch
    from backend.conversation import ConversationManager
    monkeypatch.setattr(pm, 'PROJECTS_DIR', tmp_path)
    with patch('threading.Thread.start'):
        import app
        project = pm.create_project()
        project['user_prompt'] = 'example'
        project['conversation'] = [{'role': 'user', 'content': 'example'}]
        pm.save_project(project)
        asset = tmp_path / project['folder'] / 'model.glb'
        asset.write_bytes(b'asset')
        manager = ConversationManager(project=project)
        with patch.object(app, 'conv', manager):
            blocks = app.build()
            callbacks = {getattr(v.fn, '__name__', ''): v.fn for v in blocks.fns.values() if v.fn}
            target, panel = callbacks['_ask_delete'](project['folder'], project)
            assert target == project['folder'] and panel['visible'] is True
            result = callbacks['_delete_conversation'](target, project)
        new = result[0]
        assert new['folder'] != project['folder']
        assert manager.current_project['folder'] == project['folder']
        assert project['folder'] not in [p['folder'] for p in pm.list_projects()]
        assert asset.read_bytes() == b'asset'
        assert result[-1]['visible'] is False
