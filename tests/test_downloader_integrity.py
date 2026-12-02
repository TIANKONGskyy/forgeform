import hashlib
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from backend import downloader


@pytest.fixture
def source():
    payload = (bytes(range(251)) * 140000)[:33 * 1024 * 1024]
    state = {'bad_range': False, 'ranges': []}
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args): pass
        def do_HEAD(self):
            self.send_response(200)
            self.send_header('Content-Length', str(len(payload)))
            self.send_header('Accept-Ranges', 'bytes')
            self.send_header('ETag', '"v1"')
            self.end_headers()
        def do_GET(self):
            rng = self.headers.get('Range')
            state['ranges'].append(rng)
            if rng and not state['bad_range']:
                a,b = rng.removeprefix('bytes=').split('-')
                start = int(a); end = int(b) if b else len(payload)-1
                data = payload[start:end+1]
                self.send_response(206)
                self.send_header('Content-Range', f'bytes {start}-{end}/{len(payload)}')
            else:
                data = payload
                self.send_response(200)
            self.send_header('Content-Length', str(len(data)))
            self.send_header('ETag', '"v1"')
            self.end_headers()
            try: self.wfile.write(data)
            except (ConnectionResetError, BrokenPipeError, OSError): pass
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    yield f'http://127.0.0.1:{server.server_port}/file', payload, state
    server.shutdown(); server.server_close(); thread.join()


def test_parallel_rejects_ignored_range_and_preserves_existing_partial(source, tmp_path, monkeypatch):
    url, payload, state = source
    monkeypatch.setattr(downloader, 'RETRIES', 1)
    old = tmp_path / 'file.bin.part'; old.write_bytes(b'prior user data')
    state['bad_range'] = True
    result = downloader.download({'url': url, 'dest': str(tmp_path/'file.bin'), 'size': len(payload)}, downloader.Meter(), conns=4)
    assert not result['ok']
    assert not (tmp_path/'file.bin').exists()
    assert old.read_bytes() == b'prior user data'
    assert any(state['ranges'])


def test_parallel_download_integrity_and_existing_sha(source, tmp_path):
    url, payload, state = source
    path = tmp_path/'file.bin'
    digest = hashlib.sha256(payload).hexdigest()
    item = {'url': url, 'dest': str(path), 'size': len(payload), 'sha256': digest}
    result = downloader.download(item, downloader.Meter(), conns=4)
    assert result['ok'] and hashlib.sha256(path.read_bytes()).hexdigest() == digest
    assert len([x for x in state['ranges'] if x]) == 4
    item['sha256'] = '0'*64
    result = downloader.download(item, downloader.Meter(), conns=4)
    assert not result['ok'] and 'sha256' in result['error']
    assert hashlib.sha256(path.read_bytes()).hexdigest() == digest


def test_publication_never_replaces_a_racing_file(tmp_path):
    staged = tmp_path / 'stage.part'; staged.write_bytes(b'new')
    final = tmp_path / 'final'; final.write_bytes(b'existing')
    with pytest.raises(FileExistsError):
        downloader._safe_replace(staged, final, tries=1)
    assert final.read_bytes() == b'existing'
    assert staged.read_bytes() == b'new'


def test_duplicate_destinations_refused_before_any_download(tmp_path):
    path = str(tmp_path / 'file.bin')
    with pytest.raises(ValueError, match='重复目标路径'):
        downloader.download_all([{'url': 'http://invalid/a', 'dest': path},
                                 {'url': 'http://invalid/b', 'dest': path}], workers=2)
    assert not (tmp_path / 'file.bin').exists()


def test_existing_file_without_integrity_information_is_preserved(tmp_path):
    path = tmp_path / 'existing.bin'; path.write_bytes(b'user data')
    result = downloader.download({'url': 'http://invalid/file', 'dest': str(path)}, downloader.Meter())
    assert not result['ok'] and '无法验证' in result['error']
    assert path.read_bytes() == b'user data'
