from importlib import import_module
from types import SimpleNamespace

import pytest

from backend import agent_ui

dispatch = import_module('backend.agent_ui.dispatch')
choices = import_module('backend.agent_ui.choices')


@pytest.fixture
def scoped(monkeypatch):
    dispatch._UI_SESSIONS.clear()
    state = {'folder': 'project-a', 'phase': 'empty'}
    dispatch.register_context(lambda: (SimpleNamespace(), state))
    monkeypatch.setattr(dispatch._instance, 'owner', lambda: {'agent_id': 'tester'})
    monkeypatch.setattr(dispatch, '_log', lambda entry: None)
    return state


def test_snapshots_are_bound_to_session_and_project(scoped):
    with pytest.raises(ValueError):
        dispatch.set_ui_snapshot(['asset_pick'])
    dispatch.set_ui_snapshot(['asset_drawer', 'asset_pick'], session_id='one',
                             project_id='project-a', open_menus=['library'])
    dispatch.set_ui_snapshot(['send_btn'], session_id='two', project_id='project-b')
    assert dispatch.ui_snapshot('one', 'project-a')['open_menus'] == ['library']
    assert {'session_id': 'one', 'project_id': 'project-a'} in dispatch.active_ui_sessions()
    assert not dispatch.ui_snapshot('one', 'project-b')['elem_ids']
    assert not dispatch.ui_snapshot('two', 'project-a')['elem_ids']
    dispatch.set_ui_snapshot(['send_btn'], session_id='one', project_id='project-b')
    assert not dispatch.ui_snapshot('one', 'project-a')['elem_ids']


def test_menus_require_real_scoped_observation(scoped):
    with pytest.raises(PermissionError):
        agent_ui.open_menu('library')
    dispatch.set_ui_snapshot(['asset_pick'], session_id='one', project_id='project-a',
                             open_menus=['library'])
    assert dispatch.ui_snapshot('one', 'project-a')['open_menus'] == []
    options = choices.choices(scoped, session_id='one')['choices']
    assert not next(c for c in options if c['id'] == 'library')['enabled']
    dispatch.set_ui_snapshot(['asset_drawer', 'asset_pick'], session_id='one',
                             project_id='project-a', open_menus=['library'])
    options = choices.choices(scoped, session_id='one')['choices']
    assert next(c for c in options if c['id'] == 'library')['enabled']
    assert not next(c for c in options if c['id'] == 'say')['enabled']


def test_external_mutation_is_not_reported_as_executed(scoped):
    dispatch.set_ui_snapshot(['send_btn'], session_id='one', project_id='project-a')
    with pytest.raises(PermissionError, match='尚未接入'):
        dispatch.dispatch('chat.send', {'text': 'hello'}, actor='tester',
                          session_id='one', project_id='project-a')
    with pytest.raises(PermissionError, match='当前界面'):
        dispatch.dispatch('chat.send', {'text': 'hello'}, actor='tester',
                          session_id='one', project_id='project-b')
    assert 'conversation' not in scoped


def test_quality_queue_is_not_completion_and_is_session_scoped(scoped):
    from backend.agent_ui import ui_queue
    ui_queue._COMMANDS.clear()
    scoped['quality'] = '标准'
    dispatch.set_ui_snapshot(['quality_radio'], session_id='one', project_id='project-a')
    out = choices.choose('quality', {'quality': '快速'}, actor='tester',
                         session_id='one', project_id='project-a')['result']
    assert out['status'] == 'queued' and scoped['quality'] == '标准'
    assert ui_queue.claim('two', 'project-a') is None
    assert ui_queue.claim('one', 'other') is None
    cmd = ui_queue.claim('one', 'project-a')
    assert cmd['expected_quality'] == '标准' and cmd['status'] == 'claimed'
    assert ui_queue.claim('one', 'project-a') is None
    assert ui_queue.complete(cmd['id'], 'two', 'project-a', success=True) is None
    assert ui_queue.status(cmd['id'])['status'] == 'claimed'
    assert ui_queue.complete(cmd['id'], 'one', 'project-a', success=True)['status'] == 'completed'


def test_queue_timeout_fails_without_reexecution(monkeypatch):
    from backend.agent_ui import ui_queue
    ui_queue._COMMANDS.clear()
    monkeypatch.setattr(dispatch, '_log', lambda entry: None)
    now = [100.0]
    monkeypatch.setattr(ui_queue.time, 'time', lambda: now[0])
    cmd = ui_queue.enqueue('ui', 'p', 'settings.set_quality', {'quality': '快速'})
    assert ui_queue.claim('ui', 'p')['id'] == cmd['id']
    now[0] += 61
    assert ui_queue.status(cmd['id'])['status'] == 'failed'
    assert ui_queue.complete(cmd['id'], 'ui', 'p', success=True) is None
    assert ui_queue.claim('ui', 'p') is None
