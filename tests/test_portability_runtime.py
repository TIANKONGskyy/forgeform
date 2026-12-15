import io
import json
from unittest.mock import Mock

from backend.startup import StartupChecker
from backend.studio import Studio


def test_startup_finds_bundled_ollama_without_path(monkeypatch, tmp_path):
    from backend import startup, studio
    monkeypatch.setattr(startup, 'APP_DIR', tmp_path)
    executable = tmp_path / 'runtime' / 'ollama' / 'ollama.exe'
    executable.parent.mkdir(parents=True); executable.touch()
    monkeypatch.setattr(studio.shutil, 'which', lambda name: None)
    monkeypatch.setattr(startup.time, 'sleep', lambda _: None)
    checker = StartupChecker()
    monkeypatch.setattr(checker, '_ollama_online', lambda: True)
    launch = Mock()
    monkeypatch.setattr(startup.subprocess, 'Popen', launch)
    assert checker._start_ollama()
    assert launch.call_args.args[0] == [str(executable), 'serve']
    assert launch.call_args.kwargs['env']['OLLAMA_HOST'] == '127.0.0.1:11434'
    assert launch.call_args.kwargs['env']['OLLAMA_NOPRUNE'] == '1'


def test_launch_retries_when_selected_port_taken_during_start(tmp_path, monkeypatch):
    from backend import ports
    (tmp_path / '.venv').mkdir(); (tmp_path / '.venv' / '.deps-ok').touch()
    (tmp_path / 'config.json').write_text('{}', encoding='utf-8')
    app = Studio(tmp_path, app_port=7860)
    checks = iter([{'busy': False}, {'busy': False}, {'busy': False},
                   {'busy': True, 'hint': 'race'}, {'busy': True, 'hint': 'race'},
                   {'busy': True, 'hint': 'race'}])
    monkeypatch.setattr(ports, 'who_is', lambda port: next(checks))
    monkeypatch.setattr(ports, 'pick_free', lambda *a, **kw: 7870)
    first = Mock(); first.poll.return_value = 1
    second = Mock(); second.poll.return_value = None
    launches = Mock(side_effect=[first, second])
    monkeypatch.setattr('backend.studio.subprocess.Popen', launches)
    monkeypatch.setattr('backend.studio.urllib.request.urlopen', lambda *a, **kw:
        io.BytesIO(json.dumps({'kind': 'app', 'root': str(tmp_path)}).encode()))
    app.launch()
    assert launches.call_count == 2
    assert app.app_port == 7870
    assert app.status()['app_url'] == 'http://127.0.0.1:7870'


def test_real_local_port_conflict_starts_on_another_port(tmp_path):
    import socket
    import urllib.request
    from pathlib import Path
    listener = socket.socket()
    listener.bind(('127.0.0.1', 0)); listener.listen()
    port = listener.getsockname()[1]
    if port > 65490:
        listener.close()
        import pytest
        pytest.skip('not enough port numbers above selected ephemeral port')
    (tmp_path / '.venv').mkdir(); (tmp_path / '.venv' / '.deps-ok').touch()
    (tmp_path / 'config.json').write_text('{}', encoding='utf-8')
    (tmp_path / 'app.py').write_text('''import json, os\nfrom http.server import BaseHTTPRequestHandler, HTTPServer\nclass Handler(BaseHTTPRequestHandler):\n def do_GET(self):\n  body=json.dumps({"kind":"app","root":os.getcwd()}).encode(); self.send_response(200); self.end_headers(); self.wfile.write(body)\nHTTPServer(("127.0.0.1",int(os.environ["FOUNDRY_PORT"])),Handler).serve_forever()\n''', encoding='utf-8')
    app = Studio(tmp_path, app_port=port)
    try:
        app.launch()
        assert app.app_port != port
        with urllib.request.urlopen(app.status()['app_url'] + '/__forgeform_id', timeout=2) as response:
            assert json.load(response)['root'] == str(tmp_path)
    finally:
        if app.app and app.app.poll() is None:
            app.app.terminate(); app.app.wait(timeout=10)
        listener.close()
