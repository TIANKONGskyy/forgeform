import pytest

from backend.agent_ui import screen


def test_screen_requires_explicit_session_and_project():
    with pytest.raises(PermissionError):
        screen.current()
    with pytest.raises(PermissionError):
        screen.say('点击 start_over')


def test_screen_choice_goes_through_scoped_dispatch(monkeypatch):
    import importlib
    choices_module = importlib.import_module('backend.agent_ui.choices')
    monkeypatch.setattr(screen, '_choices', lambda **kw: {'choices': [
        {'id': 'start_over', 'elem_id': 'new_project_top', 'enabled': True, 'reason': ''}]})
    calls = []
    monkeypatch.setattr(choices_module, 'choose', lambda *args, **kwargs: calls.append((args, kwargs)) or {})
    screen.say('点击 new_project_top', actor='agent-a', session_id='s1', project_id='p1')
    assert calls == [(('start_over', {}), {'actor': 'agent-a', 'session_id': 's1', 'project_id': 'p1'})]


@pytest.mark.parametrize('command', ['滚动 down 3', '全屏', '最小化'])
def test_unimplemented_window_actions_do_not_report_success(monkeypatch, command):
    monkeypatch.setattr(screen, '_choices', lambda **kw: {'choices': []})
    with pytest.raises(PermissionError):
        screen.say(command, actor='agent-a', session_id='s1', project_id='p1')
