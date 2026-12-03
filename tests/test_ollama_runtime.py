import hashlib
import io
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from backend.backends.recommend import Download
from backend.studio import Studio
from tools import fetch_ollama_runtime as runtime


def test_fresh_setup_uses_headless_runtime(tmp_path, monkeypatch):
    app = Studio(tmp_path)
    calls = []
    monkeypatch.setattr(app, '_find_ollama', lambda: '')
    monkeypatch.setattr(app, '_wait_for_ollama_exe', lambda: 'ollama.exe')
    monkeypatch.setattr(app, 'command', lambda argv: calls.append(argv))
    app._install_prerequisites([Download('framework', 'ollama', 'ollama')])
    assert len(calls) == 1 and calls[0][2].endswith('fetch_ollama_runtime.py')
    assert '--cache' in calls[0] and '--dest' in calls[0]


def test_runtime_download_resumes_verified_partial(tmp_path, monkeypatch):
    payload = bytes(range(256)) * 4096
    etag = '"stable-revision"'
    ranges = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args): pass
        def do_HEAD(self):
            self.send_response(200); self.send_header('Content-Length', str(len(payload)))
            self.send_header('ETag', etag); self.end_headers()
        def do_GET(self):
            value = self.headers.get('Range'); ranges.append(value)
            start = int(value.split('=')[1].split('-')[0]) if value else 0
            data = payload[start:]
            self.send_response(206 if value else 200)
            if value: self.send_header('Content-Range', f'bytes {start}-{len(payload)-1}/{len(payload)}')
            self.send_header('ETag', etag); self.send_header('Content-Length', str(len(data)))
            self.end_headers(); self.wfile.write(data)
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    try:
        url = f'http://127.0.0.1:{server.server_port}/runtime.zip'
        digest = hashlib.sha256(payload).hexdigest()
        cache = tmp_path / 'cache'; cache.mkdir()
        archive = cache / f'ollama-{digest}.zip'
        identity = f'{url}\n{etag}\n{len(payload)}\n8'
        part = cache / (archive.name + '.parts-' + hashlib.sha256(identity.encode()).hexdigest()[:24])
        part.mkdir(); (part / 'stream').write_bytes(payload[:65536])
        monkeypatch.setattr(runtime, 'metadata', lambda: (url, len(payload), digest))
        monkeypatch.setattr(runtime, 'gh_urls', lambda url: [url])
        assert runtime.fetch(cache).read_bytes() == payload
        assert any(value and value.startswith('bytes=65536-') for value in ranges)
    finally:
        server.shutdown(); server.server_close(); thread.join()


def test_archive_extracts_cli_and_rejects_traversal(tmp_path):
    good = tmp_path / 'good.zip'
    with zipfile.ZipFile(good, 'w') as z:
        z.writestr('ollama.exe', b'cli'); z.writestr('lib/ollama/cuda.dll', b'library')
    runtime.install(good, tmp_path / 'runtime')
    assert (tmp_path / 'runtime' / 'ollama.exe').read_bytes() == b'cli'
    bad = tmp_path / 'bad.zip'
    with zipfile.ZipFile(bad, 'w') as z:
        z.writestr('../escape', b'bad'); z.writestr('ollama.exe', b'cli')
    with pytest.raises(ValueError): runtime.install(bad, tmp_path / 'other')
    assert not (tmp_path / 'escape').exists()


def test_service_reuses_ready_local_ollama(tmp_path, monkeypatch):
    app = Studio(tmp_path)
    monkeypatch.setattr(app, '_find_ollama', lambda: 'ollama.exe')
    monkeypatch.setattr('urllib.request.urlopen', lambda *a, **kw: io.BytesIO(b'{"models": []}'))
    monkeypatch.setattr('subprocess.Popen', lambda *a, **kw: pytest.fail('existing service must be reused'))
    assert app._ensure_ollama() == 'ollama.exe'


def test_service_failure_reports_diagnostic_log(tmp_path, monkeypatch):
    app = Studio(tmp_path)
    monkeypatch.setattr(app, '_find_ollama', lambda: 'ollama.exe')
    def unavailable(*args, **kwargs): raise OSError('connection refused')
    monkeypatch.setattr('urllib.request.urlopen', unavailable)
    class Failed:
        def poll(self): return 1
    def launch(argv, **kwargs):
        kwargs['stdout'].write(b'address already in use')
        kwargs['stdout'].flush()
        return Failed()
    monkeypatch.setattr('subprocess.Popen', launch)
    with pytest.raises(RuntimeError, match='11434'):
        app._ensure_ollama()
    assert 'address already in use' in '\n'.join(app.job['logs'])
