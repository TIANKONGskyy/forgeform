import hashlib
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import pytest

from backend.backends.recommend import Download
from backend.studio import Studio
from tools import prefetch_ollama


def test_blob_prefetch_hash_and_register(tmp_path, monkeypatch):
    payload = b'actual model blob' * 8000
    digest = 'sha256:' + hashlib.sha256(payload).hexdigest()
    uploaded = []; ranges = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args): pass
        def do_HEAD(self):
            if self.path.startswith('/api/blobs/'):
                self.send_response(404); self.end_headers(); return
            self.send_response(200); self.send_header('Content-Length', str(len(payload)))
            self.send_header('ETag', '"v1"'); self.end_headers()
        def do_GET(self):
            value = self.headers.get('Range'); ranges.append(value)
            start, end = map(int, value.removeprefix('bytes=').split('-'))
            part = payload[start:end + 1]
            self.send_response(206); self.send_header('Content-Length', str(len(part)))
            self.send_header('Content-Range', f'bytes {start}-{end}/{len(payload)}')
            self.end_headers(); self.wfile.write(part)
        def do_POST(self):
            uploaded.append((self.path, self.rfile.read(int(self.headers['Content-Length']))))
            self.send_response(201); self.end_headers()
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    try:
        url = f'http://127.0.0.1:{server.server_port}/blob'
        monkeypatch.setattr(prefetch_ollama, '_manifest', lambda name: [
            {'digest': digest, 'size': len(payload), 'url': url}])
        pieces = tmp_path / (digest.replace(':', '-') + '.parts')
        pieces.mkdir(); (pieces / '000').write_bytes(payload[:1024])
        prefetch_ollama.prefetch(['test:latest'], tmp_path)
        assert ranges == [f'bytes=1024-{len(payload)-1}']
        original = prefetch_ollama.http.client.HTTPConnection
        monkeypatch.setattr(prefetch_ollama.http.client, 'HTTPConnection',
                            lambda host, port, timeout: original(host, server.server_port, timeout=timeout))
        prefetch_ollama.register(['test:latest'], tmp_path)
        assert uploaded == [('/api/blobs/' + digest, payload)]
        assert not list(tmp_path.iterdir())
    finally:
        server.shutdown(); server.server_close(); thread.join()


def test_corrupt_prefetch_never_publishes_blob(tmp_path, monkeypatch):
    payload = b'expected data'
    digest = 'sha256:' + hashlib.sha256(payload).hexdigest()
    item = {'digest': digest, 'size': len(payload), 'url': 'https://example.test/blob'}
    def wrong(url, start, end, part, stop, total):
        part.write_bytes(b'x' * (end - start + 1))
    monkeypatch.setattr(prefetch_ollama, '_fetch_range', wrong)
    dest = tmp_path / digest.replace(':', '-')
    with pytest.raises(RuntimeError, match='校验失败'):
        prefetch_ollama._download_blob(item, dest)
    assert not dest.exists()
    assert not (tmp_path / (dest.name + '.parts') / '000').exists()


def test_ollama_runtime_and_dialogue_model_start_together(tmp_path, monkeypatch):
    app = Studio(tmp_path)
    prefetch_started = threading.Event(); runtime_started = threading.Event()
    operations = []
    monkeypatch.setattr(app, '_find_ollama', lambda: '')
    monkeypatch.setattr(app, '_ensure_ollama', lambda: 'ollama')
    monkeypatch.setattr(app, '_verify_ollama_models', lambda models: None)
    def install(items):
        runtime_started.set()
        assert prefetch_started.wait(5)
    def command(argv):
        operations.append(argv)
        if any(str(x).endswith('prefetch_ollama.py') for x in argv) and '--register' not in argv:
            prefetch_started.set()
            assert runtime_started.wait(5)
    monkeypatch.setattr(app, '_install_prerequisites', install)
    monkeypatch.setattr(app, 'command', command)
    app._install_chat([Download('framework', 'ollama', 'runtime'), Download('llm', 'chat', 'model:latest')])
    assert any('--register' in argv for argv in operations)
    assert any(argv[:2] == ['ollama', 'pull'] for argv in operations)


def test_prefetch_failure_uses_native_ollama_pull(tmp_path, monkeypatch):
    app = Studio(tmp_path)
    calls = []
    monkeypatch.setattr(app, '_find_ollama', lambda: '')
    monkeypatch.setattr(app, '_install_prerequisites', lambda items: None)
    monkeypatch.setattr(app, '_ensure_ollama', lambda: 'ollama')
    monkeypatch.setattr(app, '_verify_ollama_models', lambda models: None)
    def command(argv):
        calls.append(argv)
        if any(str(x).endswith('prefetch_ollama.py') for x in argv):
            raise RuntimeError('offline')
    monkeypatch.setattr(app, 'command', command)
    app._install_chat([Download('framework', 'ollama', 'runtime'), Download('llm', 'chat', 'model:latest')])
    assert any(argv[:2] == ['ollama', 'pull'] for argv in calls)


def test_partial_prefetch_is_resumed_after_runtime_is_installed(tmp_path, monkeypatch):
    import json
    app = Studio(tmp_path)
    names = ['model:latest']
    key = hashlib.sha256(json.dumps(names, ensure_ascii=False).encode()).hexdigest()[:16]
    cache = Path(app.model_root) / '.forgeform-ollama-prefetch' / key
    cache.mkdir(parents=True); (cache / 'sha256-part.parts').mkdir()
    calls = []
    monkeypatch.setattr(app, '_find_ollama', lambda: 'ollama.exe')
    monkeypatch.setattr(app, '_install_prerequisites', lambda items: None)
    monkeypatch.setattr(app, '_ensure_ollama', lambda: 'ollama')
    monkeypatch.setattr(app, '_verify_ollama_models', lambda models: None)
    monkeypatch.setattr(app, 'command', lambda argv: calls.append(argv))
    app._install_chat([Download('llm', 'chat', names[0])])
    assert any(any(str(x).endswith('prefetch_ollama.py') for x in argv) and '--register' not in argv for argv in calls)


def test_silent_pip_process_is_stopped_and_reports_timeout(tmp_path, monkeypatch):
    import sys
    from backend import studio
    app = Studio(tmp_path)
    stopped = threading.Event()
    class SilentOutput:
        def __iter__(self):
            assert stopped.wait(3)
            return iter([])
    class Child:
        stdout = SilentOutput()
        def wait(self): return 1
    child = Child()
    monkeypatch.setattr(studio, 'PIP_IDLE_TIMEOUT', .2)
    monkeypatch.setattr(studio.subprocess, 'Popen', lambda *a, **kw: child)
    monkeypatch.setattr(app, '_stop_children', lambda children: stopped.set())
    with pytest.raises(RuntimeError, match='无输出'):
        app.command([sys.executable, '-m', 'pip', 'install', 'test-package'])
    assert child not in app.children
