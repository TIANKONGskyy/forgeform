import hashlib
import json
import re
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from tools import fetch_update


def test_parallel_download_checks_digest_and_reuses_cache(tmp_path, monkeypatch):
    payload = (b'forgeform-download-test' * 200000)
    digest = 'sha256:' + hashlib.sha256(payload).hexdigest()
    ranges = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args): pass
        def do_GET(self):
            match = re.fullmatch(r'bytes=(\d+)-(\d+)', self.headers.get('Range', ''))
            if not match:
                self.send_error(400); return
            start, end = map(int, match.groups()); ranges.append((start, end))
            self.send_response(206)
            self.send_header('Content-Range', f'bytes {start}-{end}/{len(payload)}')
            self.send_header('Content-Length', str(end-start+1)); self.end_headers()
            self.wfile.write(payload[start:end+1])
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    url = f'http://127.0.0.1:{server.server_port}/update'
    monkeypatch.setattr(fetch_update, 'release_metadata', lambda *args: (url, len(payload), digest))
    monkeypatch.setattr(fetch_update, 'gh_urls', lambda url: [url])
    try:
        result = fetch_update.fetch('owner/repo', 'v1.0.0', tmp_path)
        assert result.read_bytes() == payload
        assert len(ranges) == 5  # one speed probe and four download ranges
        assert fetch_update.fetch('owner/repo', 'v1.0.0', tmp_path) == result
        assert len(ranges) == 5
    finally:
        server.shutdown(); server.server_close(); thread.join()


def test_official_release_metadata_requires_digest(monkeypatch):
    class Response:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def read(self, size):
            return json.dumps({'tag_name': 'v1.0.0', 'assets': [{'name':'forgeform-v1.0.0.zip',
                'size':2000000,'browser_download_url':'https://github.com/a/b/releases/download/v1.0.0/forgeform-v1.0.0.zip'}]}).encode()
    monkeypatch.setattr(fetch_update, 'urlopen', lambda *args, **kw: Response())
    with pytest.raises(ValueError, match='校验'):
        fetch_update.release_metadata('a/b', 'v1.0.0')


def test_probe_prioritizes_responding_source(monkeypatch):
    class Response:
        status = 206
        headers = {'Content-Range': 'bytes 0-99/100'}
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def read(self, size): return b'x' * size
    def open_source(req, timeout):
        if 'bad' in req.full_url: raise OSError('offline')
        return Response()
    monkeypatch.setattr(fetch_update, 'urlopen', open_source)
    assert fetch_update.rank_sources(['https://bad', 'https://good'], 100, seconds=.2)[0] == 'https://good'


@pytest.mark.parametrize('name', ['../escape.py', 'dir/../../escape.py', 'C:/escape.py', 'safe/.. /escape.py'])
def test_unsafe_archives_are_rejected_before_extract(tmp_path, name):
    archive = tmp_path / 'package.zip'
    with zipfile.ZipFile(archive, 'w') as z:
        z.writestr('safe/file.txt', 'ok')
        z.writestr(name, 'bad')
    with pytest.raises(ValueError):
        fetch_update.safe_extract(archive, tmp_path / 'out')
    assert not (tmp_path / 'out').exists()
