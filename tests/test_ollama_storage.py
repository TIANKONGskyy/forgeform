import json
import os
from pathlib import Path
from unittest.mock import Mock

import pytest

from backend import ollama_storage
from backend.startup import StartupChecker
from backend.studio import Studio


def test_valid_user_model_directory_is_preserved(tmp_path):
    existing = tmp_path / 'user-models'; existing.mkdir()
    env = ollama_storage.service_environment(tmp_path, tmp_path / 'selected',
        environ={'OLLAMA_MODELS': str(existing)})
    assert env['OLLAMA_MODELS'] == str(existing)
    assert not (tmp_path / 'runtime' / 'ollama-model-dir.json').exists()


def test_unset_user_model_directory_keeps_ollama_default(tmp_path):
    env = ollama_storage.service_environment(tmp_path, environ={})
    assert 'OLLAMA_MODELS' not in env


def test_invalid_directory_falls_back_and_survives_restart(tmp_path, monkeypatch):
    invalid = tmp_path / 'inaccessible'; invalid.write_text('user data')
    monkeypatch.setenv('OLLAMA_MODELS', str(invalid))
    selected = tmp_path / 'selected-models'
    messages = []
    first = ollama_storage.service_environment(tmp_path, selected, log=messages.append)
    expected = selected / 'ollama'
    assert first['OLLAMA_MODELS'] == str(expected)
    assert expected.is_dir()
    assert invalid.read_text() == 'user data'
    assert os.environ['OLLAMA_MODELS'] == str(invalid)
    assert '不可用' in messages[0] and str(expected) in messages[0]
    second = ollama_storage.service_environment(tmp_path)
    assert second['OLLAMA_MODELS'] == str(expected)
    assert json.loads((tmp_path / 'runtime' / 'ollama-model-dir.json').read_text(encoding='utf-8'))['source'] == str(invalid)


def test_unwritable_fallback_reports_error(tmp_path, monkeypatch):
    monkeypatch.setattr(ollama_storage, '_writable_directory', lambda path: False)
    with pytest.raises(RuntimeError, match='回退目录无法写入'):
        ollama_storage.service_environment(tmp_path, environ={'OLLAMA_MODELS': str(tmp_path / 'bad')})


def test_background_start_uses_same_saved_fallback(tmp_path, monkeypatch):
    from backend import startup, studio
    invalid = tmp_path / 'bad'; invalid.write_text('existing file')
    monkeypatch.setenv('OLLAMA_MODELS', str(invalid))
    selected = tmp_path / 'custom'
    ollama_storage.service_environment(tmp_path, selected)
    executable = tmp_path / 'runtime' / 'ollama' / 'ollama.exe'
    executable.parent.mkdir(parents=True, exist_ok=True); executable.touch()
    monkeypatch.setattr(startup, 'APP_DIR', tmp_path)
    monkeypatch.setattr(studio.shutil, 'which', lambda name: None)
    monkeypatch.setattr(startup.time, 'sleep', lambda _: None)
    checker = StartupChecker()
    monkeypatch.setattr(checker, '_ollama_online', lambda: True)
    process = Mock(); monkeypatch.setattr(startup.subprocess, 'Popen', process)
    assert checker._start_ollama()
    assert process.call_args.kwargs['env']['OLLAMA_MODELS'] == str(selected / 'ollama')


def test_studio_service_passes_fallback_to_ollama(tmp_path, monkeypatch):
    import io
    app = Studio(tmp_path)
    invalid = tmp_path / 'bad'; invalid.write_text('not a directory')
    monkeypatch.setenv('OLLAMA_MODELS', str(invalid))
    monkeypatch.setattr(app, '_find_ollama', lambda: 'ollama.exe')
    checks = iter([OSError('not running'), io.BytesIO(b'{"models": []}')])
    def request(*a, **kw):
        item = next(checks)
        if isinstance(item, Exception): raise item
        return item
    monkeypatch.setattr('urllib.request.urlopen', request)
    child = Mock(); child.poll.return_value = None
    launch = Mock(return_value=child)
    monkeypatch.setattr('subprocess.Popen', launch)
    assert app._ensure_ollama() == 'ollama.exe'
    assert launch.call_args.kwargs['env']['OLLAMA_MODELS'] == str(tmp_path / 'models' / 'ollama')


def test_broken_default_model_folder_uses_app_fallback(tmp_path, monkeypatch):
    from backend import ollama_storage as storage
    default = tmp_path / 'user' / '.ollama' / 'models'
    monkeypatch.setattr(storage.os.path, 'lexists', lambda p: str(p) == str(default))
    original = storage._writable_directory
    monkeypatch.setattr(storage, '_writable_directory', lambda p: False if p == default else original(p))
    result = storage.service_environment(tmp_path / 'app', environ={'USERPROFILE': str(tmp_path / 'user')})
    assert result['OLLAMA_MODELS'] == str((tmp_path / 'app' / 'models' / 'ollama').resolve())
