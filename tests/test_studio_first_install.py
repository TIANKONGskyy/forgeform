import json
import threading
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from backend.studio import Studio, make_server
from backend.backends.recommend import Download, Profile


def test_runtime_retries_official_index_and_marks_only_after_validation(tmp_path, monkeypatch):
    monkeypatch.setattr('backend.studio.PIP_ARGS', ['--index-url', 'https://mirror.invalid/simple'])
    app = Studio(tmp_path)
    (tmp_path / '.venv').mkdir()
    commands = []
    def command(argv):
        commands.append(argv)
        if '-r' in argv and not any('pypi.org/simple' in str(x) for x in argv):
            raise RuntimeError('mirror unavailable')
    app.command = command
    app.runtime_install()
    installs = [argv for argv in commands if '-r' in argv]
    assert len(installs) == 2
    assert 'https://pypi.org/simple' in installs[1]
    assert (tmp_path / '.venv' / '.deps-ok').is_file()
    assert any('import gradio' in ' '.join(argv) for argv in commands)


def test_runtime_cancel_does_not_retry_or_mark_ready(tmp_path):
    app = Studio(tmp_path)
    (tmp_path / '.venv').mkdir()
    commands = []
    def command(argv):
        commands.append(argv)
        if '-r' in argv:
            app.cancelled.set()
            raise RuntimeError('cancelled')
    app.command = command
    with pytest.raises(RuntimeError, match='cancelled'):
        app.runtime_install()
    assert len([argv for argv in commands if '-r' in argv]) == 1
    assert not (tmp_path / '.venv' / '.deps-ok').exists()


def test_ui_only_missing_setup_returns_actionable_failure_without_writes(tmp_path, monkeypatch):
    from backend import firstrun
    app = Studio(tmp_path)
    monkeypatch.setattr(firstrun, 'auto', lambda: {'ok': True, 'key': 'ui-only', 'need_download': False})
    monkeypatch.setattr(firstrun, 'status', lambda: {})
    launched = []
    monkeypatch.setattr(app, 'launch', lambda: launched.append(True))
    server = make_server(app, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        request = Request(f'http://127.0.0.1:{server.server_port}/api/firstrun',
                          data=b'{"mode":"auto","launch":true}',
                          headers={'X-Studio-Token': app.token, 'Content-Type': 'application/json'})
        with pytest.raises(HTTPError) as error:
            urlopen(request)
        assert error.value.code == 409
        body = json.loads(error.value.read())
        assert not body['ok'] and '尚未启动' in body['error'] and '基础环境' in body['error']
        assert not launched
        assert not (tmp_path / 'config.json').exists()
        assert not (tmp_path / '.venv').exists()
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_download_progress_resets_when_next_step_starts(tmp_path, monkeypatch):
    app = Studio(tmp_path)
    (tmp_path / '.venv').mkdir()
    (tmp_path / '.venv' / '.deps-ok').touch()
    (tmp_path / 'config.json').write_text('{}')
    app.plans['test'] = Profile('test', 'test', '', 'direct', downloads=[
        Download('image', 'first', 'repo-one', str(tmp_path / 'one')),
        Download('image', 'second', 'repo-two', str(tmp_path / 'two')),
    ], config_patch={})
    seen = []
    def command(argv):
        seen.append(dict(app.job))
        if len(seen) == 1:
            app.job.update(file='first.safetensors', percent=100.0, downloaded_mb=10,
                           size_mb=10, speed_mbps=1, eta_sec=5)
        else:
            from types import SimpleNamespace
            monkeypatch.setattr('backend.studio.subprocess.run', lambda *a, **k: SimpleNamespace(stdout=''))
    app.command = command
    app.install('test')
    second = seen[1]
    assert second['file'] == ''
    assert all(second[k] == 0 for k in ('percent', 'downloaded_mb', 'size_mb', 'speed_mbps', 'eta_sec'))
