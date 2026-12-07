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
    original_snapshot = dispatch.set_ui_snapshot
    def snapshot_with_state(ids, **kwargs):
        project = kwargs.get('project_id', '')
        kwargs.setdefault('state', state if project == state['folder'] else {'folder': project})
        return original_snapshot(ids, **kwargs)
    monkeypatch.setattr(dispatch, 'set_ui_snapshot', snapshot_with_state)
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
    assert 'say' not in {c['id'] for c in options}


def test_external_mutation_is_not_reported_as_executed(scoped):
    dispatch.set_ui_snapshot(['send_btn'], session_id='one', project_id='project-a')
    with pytest.raises(PermissionError, match='尚未接入'):
        dispatch.dispatch('chat.send', {'text': 'hello'}, actor='tester',
                          session_id='one', project_id='project-a')
    with pytest.raises(PermissionError):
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


def test_library_expand_requires_matching_ui_and_real_ack(scoped):
    from backend.agent_ui import ui_queue
    ui_queue._COMMANDS.clear()
    dispatch.set_ui_snapshot(['asset_drawer'], session_id='one', project_id='project-a')
    result = choices.choose('open_menu', {'region': 'library'}, actor='tester',
                            session_id='one', project_id='project-a')['result']
    assert result['status'] == 'queued'
    assert not dispatch.ui_snapshot('one', 'project-a')['open_menus']
    cmd = ui_queue.claim('one', 'project-a')
    assert cmd['action'] == 'menu.open' and cmd['args'] == {'region': 'library'}
    assert ui_queue.complete(cmd['id'], 'other', 'project-a', success=True) is None
    assert ui_queue.status(cmd['id'])['status'] == 'claimed'
    dispatch.set_ui_snapshot(['asset_drawer', 'asset_pick'], session_id='one',
                             project_id='project-a', open_menus=['library'])
    assert ui_queue.complete(cmd['id'], 'one', 'project-a', success=True)['status'] == 'completed'
    assert 'library' in dispatch.ui_snapshot('one', 'project-a')['open_menus']


def test_only_one_claimed_command_per_session():
    from backend.agent_ui import ui_queue
    ui_queue._COMMANDS.clear()
    first = ui_queue.enqueue('ui', 'p', 'menu.open', {'region': 'library'})
    second = ui_queue.enqueue('ui', 'p', 'settings.set_quality', {'quality': '快速'})
    assert ui_queue.claim('ui', 'p')['id'] == first['id']
    assert ui_queue.claim('ui', 'p') is None
    ui_queue.complete(first['id'], 'ui', 'p', success=False)
    assert ui_queue.claim('ui', 'p')['id'] == second['id']


def test_visible_asset_selection_is_opaque_scoped_and_revalidated(scoped):
    from backend.agent_ui import ui_queue, visible_assets as va
    ui_queue._COMMANDS.clear()
    va._ASSETS.clear()
    dispatch.set_ui_snapshot(['asset_drawer', 'asset_gallery'], session_id='one',
                             project_id='project-a', open_menus=['library'])
    entries = [{'index': 0, 'path': 'C:/private/a.png', 'label': '图片 A'}]
    va.set_visible_assets('one', 'project-a', entries)
    options = va.visible_assets('one', 'project-a')
    assert len(options) == 1 and 'path' not in options[0]
    assert va.visible_assets('two', 'project-a') == []
    assert va.visible_assets('one', 'project-b') == []
    option = options[0]['option_id']
    assert va.resolve_visible_asset('one', 'project-a', option, entries) == {'index': 0, 'path': entries[0]['path']}
    assert va.resolve_visible_asset('one', 'project-a', option, [{'index': 0, 'path': 'C:/private/b.png'}]) is None
    result = choices.choose('pick_image', {'option_id': option}, actor='tester',
                            session_id='one', project_id='project-a')['result']
    assert result['status'] == 'queued'
    cmd = ui_queue.claim('one', 'project-a')
    assert cmd['args'] == {'option_id': option} and 'path' not in str(cmd)
    with pytest.raises(PermissionError):
        choices.choose('pick_image', {'option_id': 'C:/private/a.png'}, actor='tester',
                       session_id='one', project_id='project-a')
    dispatch.set_ui_snapshot(['asset_drawer'], session_id='one', project_id='project-a')
    assert va.visible_assets('one', 'project-a') == []
    assert va.resolve_visible_asset('one', 'project-a', option, entries) is None


def test_snapshot_and_choices_reject_wrong_or_missing_scope(scoped, monkeypatch):
    dispatch.set_ui_snapshot(['chatbox'], session_id='one', project_id='project-a')
    assert dispatch.state_snapshot('one', 'project-a')['project']['folder'] == 'project-a'
    for session, project in (('', 'project-a'), ('other', 'project-a'), ('one', 'project-b')):
        with pytest.raises(PermissionError):
            dispatch.state_snapshot(session, project)
        with pytest.raises(PermissionError):
            choices.choices(scoped, session_id=session, project_id=project)
    original = dispatch._UI_SESSIONS['one']['ts']
    dispatch._UI_SESSIONS['one']['ts'] = original - 21
    with pytest.raises(PermissionError):
        dispatch.state_snapshot('one', 'project-a')
    with pytest.raises(PermissionError):
        choices.choices(scoped, session_id='one', project_id='project-a')


def test_two_sessions_use_their_own_server_state(scoped):
    first = {'folder': 'project-a', 'phase': 'confirm', 'user_prompt': 'first'}
    second = {'folder': 'project-b', 'phase': 'empty', 'user_prompt': 'second'}
    dispatch.set_ui_snapshot(['chatbox'], session_id='one', project_id='project-a', state=first)
    dispatch.set_ui_snapshot(['chatbox'], session_id='two', project_id='project-b', state=second)
    assert dispatch.state_snapshot('one', 'project-a')['data']['requirement'] == 'first'
    assert dispatch.state_snapshot('two', 'project-b')['data']['requirement'] == 'second'
    with pytest.raises(PermissionError):
        dispatch.state_snapshot('two', 'project-a')
    first['user_prompt'] = 'mutated later'
    assert dispatch.state_snapshot('one', 'project-a')['data']['requirement'] == 'first'


def test_new_project_transition_requires_bound_result_and_same_session(scoped):
    from backend.agent_ui import ui_queue
    ui_queue._COMMANDS.clear()
    dispatch.set_ui_snapshot(['new_project_top'], session_id='one', project_id='project-a')
    cmd_id = choices.choose('start_over', {}, actor='tester', session_id='one',
                            project_id='project-a')['result']['command_id']
    assert ui_queue.claim('one', 'project-a')['id'] == cmd_id
    assert ui_queue.complete_transition(cmd_id, 'one', 'new', success=True) is None
    assert ui_queue.bind_result_project(cmd_id, 'two', 'project-a', 'new') is None
    assert ui_queue.bind_result_project(cmd_id, 'one', 'project-a', 'project-a') is None
    assert ui_queue.bind_result_project(cmd_id, 'one', 'project-a', 'new')['result_project'] == 'new'
    assert ui_queue.complete_transition(cmd_id, 'one', 'another', success=True) is None
    assert ui_queue.complete_transition(cmd_id, 'two', 'new', success=True) is None
    assert ui_queue.complete_transition(cmd_id, 'one', 'new', success=True)['status'] == 'completed'


def test_claim_is_atomic_and_empty_release_rejected(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from backend.agent_ui import instance
    monkeypatch.setattr(instance, 'publish_state', lambda: None)
    with instance._CLAIM_MUTEX:
        instance._LOCK.update(agent_id='', since='', note='')
    def claim(name):
        try:
            instance.claim(name)
            return True
        except PermissionError:
            return False
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(claim, [f'agent-{i}' for i in range(8)]))
    assert sum(results) == 1
    with pytest.raises(PermissionError):
        instance.release('')
    instance.release(instance.owner()['agent_id'])


def test_session_observation_compatibility_hides_private_state(scoped):
    from backend.agent_ui import screen
    dispatch.set_ui_snapshot(['send_btn'], session_id='one', project_id='project-a')
    sessions = dispatch.get_ui_sessions()
    assert sessions['one']['project_id'] == 'project-a'
    assert '_state' not in sessions['one']
    sessions['one']['elem_ids'].append('mutated')
    assert 'mutated' not in dispatch.ui_snapshot('one', 'project-a')['elem_ids']
    assert any(item['session_id'] == 'one' for item in screen.live_sessions())


def test_unwired_visible_choices_stay_disabled(scoped):
    dispatch.set_ui_snapshot(['send_btn', 'chat_input', 'img_model_dd'],
                             session_id='one', project_id='project-a')
    items = {item['action']: item for item in choices.choices(scoped, session_id='one')['choices']}
    for action in ('chat.send', 'chat.set_requirement', 'settings.set_model'):
        assert action not in items


def test_no_global_project_polling_overwrites_sessions():
    from pathlib import Path
    source = (Path(__file__).resolve().parents[1] / 'app.py').read_text(encoding='utf-8')
    assert "getattr(conv, \"current_project\", None) or {}\n                folder = live" not in source
    assert "tick(_ui_sync" not in source


def test_public_choices_and_state_hide_unwired_actions(scoped):
    dispatch.set_ui_snapshot(['send_btn', 'btn_gen', 'quality_radio'], session_id='one', project_id='project-a')
    public = choices.choices(scoped, session_id='one')['choices']
    assert not {'say', 'gen_image'} & {item['id'] for item in public}
    assert 'quality' in {item['id'] for item in public}
    assert 'chat.send' in dispatch.actions() and 'actions.generate_image' in dispatch.actions()
    with pytest.raises(ValueError):
        choices.choose('say', {'text': 'hello'}, actor='tester', session_id='one', project_id='project-a')
    snap = dispatch.state_snapshot('one', 'project-a')
    exposed = {a['id'] for region in snap['regions'].values() for a in region['actions']}
    assert exposed == set(dispatch.public_actions())


def test_generator_does_not_prune_edited_or_unlisted_files(tmp_path, monkeypatch):
    import hashlib
    import tools.gen_agent_skills as gen
    monkeypatch.setattr(gen, 'OUT', tmp_path)
    obsolete = tmp_path / 'tutorials' / 'chat-send.md'
    obsolete.parent.mkdir(parents=True)
    obsolete.write_text('custom changes', encoding='utf-8')
    unrelated = tmp_path / 'keep.md'
    unrelated.write_text('personal', encoding='utf-8')
    monkeypatch.setattr(gen, 'OBSOLETE_GENERATED', {
        'tutorials/chat-send.md': hashlib.sha256(b'original generated text').hexdigest()})
    gen.write_all()
    assert obsolete.read_text(encoding='utf-8') == 'custom changes'
    assert unrelated.read_text(encoding='utf-8') == 'personal'
