from unittest.mock import patch
from pathlib import Path


def test_submit_uses_current_session_not_shared_manager(tmp_path, monkeypatch):
    from backend import project_manager as pm
    monkeypatch.setattr(pm, 'PROJECTS_DIR', tmp_path)
    with patch('threading.Thread.start'):
        import app
        a, b = pm.create_project(), pm.create_project()
        a['base_prompt'] = 'blue chair'
        b['base_prompt'] = 'red robot'
        seen = []
        def capture(text, state, deps):
            seen.append((text, deps.conv.current_project['folder'], deps.conv.current_project['base_prompt']))
            yield ('ok',)
        with patch.object(app, '_chat_submit', capture):
            list(app.on_submit('first', a))
            list(app.on_submit('second', b))
            list(app.on_submit('again', a))
        assert seen == [('first', a['folder'], 'blue chair'),
                        ('second', b['folder'], 'red robot'),
                        ('again', a['folder'], 'blue chair')]


def test_generation_buttons_remain_visible_when_empty():
    from ui.pure import _buttons_for_phase
    updates = _buttons_for_phase('empty', {})
    # 空态仍要能出图；没有参考图时不显示“生成 3D”，避免制造无输入的死按钮。
    assert updates['gen']['visible'] is True
    assert updates['model']['visible'] is False


def test_interleaved_real_chat_handlers_preserve_project_context(tmp_path, monkeypatch):
    from backend import project_manager as pm
    from backend.conversation import ConversationManager
    monkeypatch.setattr(pm, 'PROJECTS_DIR', tmp_path)
    with patch('threading.Thread.start'):
        import app
        a, b = pm.create_project(), pm.create_project()
        a.update(base_prompt='blue chair', user_prompt='blue chair', phase='confirm')
        b.update(base_prompt='red robot', user_prompt='red robot', phase='confirm')
        pm.save_project(a); pm.save_project(b)
        seen = []
        def simulate(self, text):
            seen.append((text, self.current_project['folder'], self.current_project['base_prompt']))
            yield {'result': {'project': self.current_project, 'reply': 'ok', 'actions': []}}
        monkeypatch.setattr(ConversationManager, 'handle_agent_turn_stream', simulate)
        monkeypatch.setattr(app, 'agent_enabled', lambda: True)
        monkeypatch.setattr(app.agent, 'is_ready', lambda: True)
        list(app.on_submit('first', a))
        list(app.on_submit('second', b))
        list(app.on_submit('again', a))
        assert seen == [('first', a['folder'], 'blue chair'),
                        ('second', b['folder'], 'red robot'),
                        ('again', a['folder'], 'blue chair')]
