import threading
from types import SimpleNamespace

import pytest

from backend.studio import Studio
from backend.backends import direct


def test_memory_cleanup_setting_is_opt_in_and_persisted(tmp_path):
    (tmp_path / 'config.example.json').write_text('{}', encoding='utf-8')
    app = Studio(tmp_path)
    assert not app.memory_cleanup_status()['enabled']
    with pytest.raises(ValueError):
        app.set_memory_cleanup({'enabled': 'yes'})
    app.set_memory_cleanup({'enabled': True})
    assert app.memory_cleanup_status()['enabled']
    app.set_memory_cleanup({'enabled': False})
    assert not app.memory_cleanup_status()['enabled']


def test_auto_cleanup_runs_after_inference_even_with_model_retention(monkeypatch):
    calls = []
    app = direct.DirectBackend.__new__(direct.DirectBackend)
    app.config = {'runtime': {'keep_models': True, 'auto_cleanup': True}}
    app._keeper = SimpleNamespace(unload=lambda: calls.append('unload'))
    app._run_image = lambda params: calls.append('inference') or []
    app._lock = threading.Lock()
    app._jobs = {}
    app._job_metadata = {}
    monkeypatch.setattr(direct, 'low_memory_mode', lambda: False)
    monkeypatch.setattr(direct, 'purge', lambda *args: calls.append('purge'))
    app.submit_workflow({'stage': 'image', 'params': {}})
    assert calls == ['inference', 'unload', 'purge']
