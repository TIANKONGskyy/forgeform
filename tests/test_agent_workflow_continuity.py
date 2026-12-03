from pathlib import Path

import pytest

from backend import agent, project_manager as pm
from backend.conversation import ConversationManager


@pytest.fixture
def manager(tmp_path, monkeypatch):
    monkeypatch.setattr(pm, 'PROJECTS_DIR', tmp_path / 'projects')
    return ConversationManager(pm.create_project(), interactive=False)


def plan(*actions, reply='好的'):
    return {'understanding': [], 'reply': reply,
            'actions': [{'name': name, 'args': args} for name, args in actions]}


def test_agent_reply_survives_reload_and_is_in_next_turn_context(manager):
    result = manager._execute_plan(plan(('answer', {}), reply='建议使用蓝色'), '用什么颜色？')
    restored = pm.load_project(result['project']['folder'])
    context = agent.recent_turns(restored)
    assert '用户: 用什么颜色？' in context
    assert 'AI: 建议使用蓝色' in context


def test_switch_then_update_stays_in_selected_conversation(manager):
    first = manager.current_project
    second = manager.new_project()
    result = manager._execute_plan(
        plan(('switch_conversation', {'folder': first['folder']}),
             ('set_requirement', {'text': '蓝色笔筒'})), '蓝色笔筒')
    assert result['project']['folder'] == first['folder']
    assert '蓝色笔筒' in pm.load_project(first['folder'])['base_prompt']
    assert pm.load_project(second['folder']).get('base_prompt', '') == ''


def test_agent_model_result_is_returned_to_viewer(manager, tmp_path, monkeypatch):
    image = tmp_path / 'image.png'
    image.write_bytes(b'image')
    model = tmp_path / 'model.glb'
    model.write_bytes(b'model')
    state = manager.current_project
    state.update(selected=str(image), candidates=[str(image)])
    monkeypatch.setattr(manager, '_do_generate_3d',
                        lambda st: {'project': st, 'reply': '生成成功', 'glb': str(model), 'images': []})
    result = manager._execute_plan(plan(('generate_3d', {})), '生成3D')
    assert result['glb'] == str(model)
    assert pm.load_project(state['folder'])['conversation'][-1]['content'] == '生成3D'


def test_modeling_stops_when_reference_image_generation_fails(manager, monkeypatch):
    called = []
    monkeypatch.setattr(manager, '_do_generate_images',
                        lambda st: {'project': st, 'reply': '图片生成失败', 'images': []})
    monkeypatch.setattr(manager, '_do_generate_3d', lambda st: called.append(st))
    result = manager._execute_plan(plan(('generate_3d', {})), '生成3D')
    assert not called
    assert '没有可用的参考图片' in result['reply']


def test_generated_preview_survives_following_export(manager, tmp_path, monkeypatch):
    image = tmp_path / 'image.png'
    image.write_bytes(b'image')
    model = tmp_path / 'model.glb'
    model.write_bytes(b'model')
    state = manager.current_project
    state.update(selected=str(image), candidates=[str(image)])

    def generate(st):
        st['glb_path'] = str(model)
        return {'project': st, 'reply': '建模成功', 'glb': str(model), 'images': []}

    monkeypatch.setattr(manager, '_do_generate_3d', generate)
    monkeypatch.setattr(manager, '_do_export_stl',
                        lambda st: {'project': st, 'reply': '导出成功', 'images': []})
    result = manager._execute_plan(plan(('generate_3d', {}), ('export_stl', {})), '生成3D并导出')
    assert result['glb'] == str(model)
    assert '导出成功' in result['reply']


def test_switch_after_generation_does_not_display_old_project_assets(manager, tmp_path, monkeypatch):
    image = tmp_path / 'image.png'
    image.write_bytes(b'image')
    model = tmp_path / 'model.glb'
    model.write_bytes(b'model')
    previous = manager.current_project
    target = manager.new_project()
    manager.switch_project(previous['folder'])
    manager.current_project.update(selected=str(image), candidates=[str(image)])

    def generate(st):
        st['glb_path'] = str(model)
        return {'project': st, 'reply': '建模成功', 'glb': str(model), 'images': [str(image)]}

    monkeypatch.setattr(manager, '_do_generate_3d', generate)
    result = manager._execute_plan(
        plan(('generate_3d', {}), ('switch_conversation', {'folder': target['folder']})), '生成3D')
    assert result['project']['folder'] == target['folder']
    assert result['glb'] is None
    assert result['images'] == []
