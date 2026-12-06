from types import SimpleNamespace
from importlib import import_module

import pytest

from backend.agent_ui import events
audit_dispatch = import_module('backend.agent_ui.dispatch')
from ui import handlers_chat as chat


@pytest.fixture
def records(monkeypatch):
    logged, emitted = [], []
    monkeypatch.setattr(audit_dispatch, '_log', lambda entry: logged.append(entry))
    monkeypatch.setattr(events, 'publish', lambda kind, **data: emitted.append((kind, data)))
    return logged, emitted


def test_model_switch_audits_real_callback_and_final_reply(records, monkeypatch):
    from backend import model_manager, project_manager
    state = {'folder': 'one', 'conversation': []}
    class Conversation:
        current_project = state
        def _append_conversation(self, current, role, text, reply=''):
            current['conversation'].append({'role': role, 'content': text, 'ai_reply': reply})
    monkeypatch.setattr(model_manager, 'list_models', lambda: [
        {'kind': 'image', 'key': 'flux', 'name': 'FLUX', 'installed': True}])
    monkeypatch.setattr(project_manager, 'save_project', lambda current: None)
    deps = SimpleNamespace(conv=Conversation(), _update_ui=lambda current: ('updated',),
                           _update_ui_with_note=lambda *a, **k: ('pending',))
    stream = chat.submit('切换到 FLUX', state, deps)
    assert records[0] == []
    assert next(stream)[-1] == 'pending'
    assert [e['result'] for e in records[0]] == ['started']
    assert list(stream)[-1][-1] == 'updated'
    assert [e['result'] for e in records[0]] == ['started', 'ok']
    assert '已切换' in records[0][-1]['output']['reply']
    assert records[0][0]['turn_id'] == records[0][-1]['turn_id']
    assert [e[1]['phase'] for e in records[1]] == ['started', 'ok']


def test_stream_failure_and_cancellation_never_report_success(records, monkeypatch):
    def failing(text, state, deps, outcome):
        yield '', state, 'partial'
        raise RuntimeError('failed')
    monkeypatch.setattr(chat, '_submit_impl', failing)
    stream = chat.submit('hello', {'folder': 'one', 'conversation': []}, None)
    assert next(stream)[-1] == 'partial'
    with pytest.raises(RuntimeError):
        next(stream)
    assert [e['result'] for e in records[0]] == ['started', 'error']
    records[0].clear()
    stream = chat.submit('hello', {'folder': 'one', 'conversation': []}, None)
    next(stream)
    stream.close()
    assert [e['result'] for e in records[0]] == ['started', 'cancelled']


def test_handled_failure_and_telemetry_failure_preserve_stream(records, monkeypatch):
    def handled(text, state, deps, outcome):
        yield '', state, 'partial'
        outcome['error'] = 'model unavailable'
        yield '', state, 'error displayed'
    monkeypatch.setattr(chat, '_submit_impl', handled)
    rows = list(chat.submit('hello', {}, None))
    assert [r[-1] for r in rows] == ['partial', 'error displayed']
    assert records[0][-1]['result'] == 'error'
    monkeypatch.setattr(audit_dispatch, '_log', lambda entry: 1 / 0)
    assert [r[-1] for r in chat.submit('hello', {}, None)] == ['partial', 'error displayed']


def test_old_reply_is_not_attributed_to_new_turn():
    state = {'folder': 'one', 'conversation': [
        {'role': 'user', 'content': 'hello', 'ai_reply': 'old'}]}
    assert chat._turn_reply(state, 'hello', 1, 'one') is None


def test_turn_without_recorded_reply_is_unconfirmed(records, monkeypatch):
    def no_reply(text, state, deps, outcome):
        state['conversation'].append({'role': 'user', 'content': text})
        yield '', state, 'finished'
    monkeypatch.setattr(chat, '_submit_impl', no_reply)
    state = {'folder': 'one', 'conversation': []}
    assert list(chat.submit('hello', state, None))[-1][-1] == 'finished'
    assert [item['result'] for item in records[0]] == ['started', 'unconfirmed']
    assert records[0][-1]['output'] == {'reply': None, 'reply_recorded': False}
    assert records[1][-1][1]['phase'] == 'unconfirmed'


def test_later_turn_reply_not_attributed_to_prior_turn():
    state = {'folder': 'one', 'conversation': [
        {'role': 'user', 'content': 'first'},
        {'role': 'user', 'content': 'second'},
        {'role': 'assistant', 'ai_reply': 'second reply'}]}
    assert chat._turn_reply(state, 'first', 0, 'one') is None
    assert chat._turn_reply(state, 'second', 0, 'one') == 'second reply'
