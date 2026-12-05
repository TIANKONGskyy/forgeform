import hashlib
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from tools import fetch_model as fetch


@pytest.fixture
def server():
    payload = bytes(range(256)) * 65537  # slightly above the multirange threshold
    state = {"etag": '"rev-a"', "bad_range": False, "requests": []}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_HEAD(self):
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("ETag", state["etag"])
            self.end_headers()

        def do_GET(self):
            rng = self.headers.get("Range")
            state["requests"].append(rng)
            if rng:
                first, last = rng.removeprefix("bytes=").split("-")
                start = int(first)
                end = int(last) if last else len(payload) - 1
                self.send_response(206)
                shown = start + 1 if state["bad_range"] else start
                self.send_header("Content-Range", f"bytes {shown}-{end}/{len(payload)}")
                data = payload[start:end + 1]
            else:
                self.send_response(200)
                data = payload
            self.send_header("Content-Length", str(len(data)))
            self.send_header("ETag", state["etag"])
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=http.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{http.server_port}/model", payload, state
    http.shutdown()
    http.server_close()
    thread.join()


def _part_dir(dest, url, etag, size, threads):
    identity = f"{url}\n{etag}\n{size}\n{threads}"
    key = hashlib.sha256(identity.encode()).hexdigest()[:24]
    return dest.parent / (dest.name + ".parts-" + key)


def test_multirange_resume_and_streaming_assembly(server, tmp_path, monkeypatch):
    url, payload, state = server
    dest = tmp_path / "model.bin"
    partial = _part_dir(dest, url, state["etag"], len(payload), 2)
    partial.mkdir()
    (partial / "000").write_bytes(payload[:1024])
    legacy = tmp_path / "model.bin.parts"
    legacy.mkdir()
    (legacy / "000").write_bytes(b"preserve")
    monkeypatch.setattr(fetch.Path, "read_bytes", lambda p: pytest.fail("must not read full segment into memory"))
    assert fetch.download_file(url, dest, len(payload), threads=2)
    assert dest.open("rb").read() == payload
    assert any(r and r.startswith("bytes=1024-") for r in state["requests"])
    assert (legacy / "000").open("rb").read() == b"preserve"


def test_stream_resume_rejects_wrong_content_range(server, tmp_path):
    url, payload, state = server
    part = tmp_path / "partial"
    part.write_bytes(payload[:1024])
    state["bad_range"] = True
    assert not fetch._stream_download(url, tmp_path / "out", len(payload), retries=1,
                                      part=part, etag=state["etag"])
    assert part.read_bytes() == payload[:1024]
    assert not (tmp_path / "out").exists()


def test_changed_etag_does_not_reuse_old_part(server, tmp_path):
    url, payload, state = server
    dest = tmp_path / "out.bin"
    old = _part_dir(dest, url, state["etag"], len(payload), 2)
    old.mkdir()
    (old / "000").write_bytes(b"old-part")
    state["etag"] = '"rev-b"'
    assert fetch.download_file(url, dest, len(payload), threads=2)
    assert dest.read_bytes() == payload
    assert (old / "000").read_bytes() == b"old-part"


def test_auto_mirror_falls_back_per_file_without_changing_explicit_choice(tmp_path, monkeypatch):
    import sys
    from tools import fetch_model as fetch
    monkeypatch.setattr(fetch, 'MIRRORS', {'mirror': 'https://first.invalid', 'hf': 'https://second.invalid'})
    monkeypatch.setattr(fetch, 'probe_mirrors', lambda repo: ('https://first.invalid', 0.1))
    commit = 'a' * 40
    monkeypatch.setattr(fetch, 'resolve_revision', lambda repo, base: commit)
    monkeypatch.setattr(fetch, 'list_files', lambda repo, base, revision: [('weights.safetensors', 3)])
    calls = []
    def download(url, dest, size, threads):
        calls.append(url)
        return url.startswith('https://second.invalid')
    monkeypatch.setattr(fetch, 'download_file', download)
    monkeypatch.setattr(sys, 'argv', ['fetch_model.py', '--repo', 'org/model', '--dest', str(tmp_path)])
    assert fetch.main() == 0
    assert len(calls) == 2 and calls[1].startswith('https://second.invalid')
    assert all('/resolve/' + commit + '/' in url for url in calls)
    calls.clear()
    monkeypatch.setattr(sys, 'argv', ['fetch_model.py', '--repo', 'org/model', '--dest', str(tmp_path), '--mirror', 'mirror'])
    assert fetch.main() == 1
    assert len(calls) == 1 and calls[0].startswith('https://first.invalid')


def test_unknown_commit_does_not_fall_back_to_another_mirror(tmp_path, monkeypatch):
    import sys
    monkeypatch.setattr(fetch, "MIRRORS", {"mirror": "https://one.invalid", "hf": "https://two.invalid"})
    monkeypatch.setattr(fetch, "probe_mirrors", lambda repo: ("https://one.invalid", 0.1))
    monkeypatch.setattr(fetch, "resolve_revision", lambda repo, base: "")
    monkeypatch.setattr(fetch, "list_files", lambda repo, base, revision: [("file", 3)])
    calls = []
    monkeypatch.setattr(fetch, "download_file", lambda url, *args, **kwargs: calls.append(url) or False)
    monkeypatch.setattr(sys, "argv", ["fetch_model.py", "--repo", "org/model", "--dest", str(tmp_path)])
    assert fetch.main() == 1
    assert len(calls) == 1 and calls[0].startswith("https://one.invalid")


def test_rank_sources_measures_real_ranges_and_keeps_fallbacks(monkeypatch):
    import io
    import time
    class Response(io.BytesIO):
        status = 206
        headers = {'Content-Range': 'bytes 0-262143/1048576'}
    def open_url(req, timeout):
        assert req.get_header('Range') == 'bytes=0-262143'
        assert '/resolve/' + 'a' * 40 + '/' in req.full_url
        if 'unavailable' in req.full_url:
            raise OSError('offline')
        if 'slow' in req.full_url:
            time.sleep(.08)
        return Response(b'x' * 262144)
    monkeypatch.setattr(fetch, '_route_open', open_url)
    ranked = fetch.rank_file_sources('org/model', 'a' * 40, [('weights', 1048576)],
                                     ['https://slow', 'https://unavailable', 'https://fast'])
    assert ranked == ['https://fast', 'https://slow', 'https://unavailable']


def test_source_ranking_skips_unpinned_revision(monkeypatch):
    monkeypatch.setattr(fetch, '_route_open', lambda *a, **kw: pytest.fail('must not sample unpinned sources'))
    assert fetch.rank_file_sources('org/model', '', [('weights', 1048576)], ['a', 'b']) == ['a', 'b']


def test_multiple_files_run_in_parallel_and_emit_progress(tmp_path, monkeypatch, capsys):
    import json
    import sys
    barrier = threading.Barrier(2)
    monkeypatch.setattr(fetch, "resolve_revision", lambda repo, base: "a" * 40)
    monkeypatch.setattr(fetch, "list_files", lambda repo, base, revision: [("a.bin", 1), ("b.bin", 1)])
    def run(url, dest, size, threads):
        barrier.wait(timeout=5)
        dest.write_bytes(b"x")
        return True
    monkeypatch.setattr(fetch, "download_file", run)
    monkeypatch.setattr(sys, "argv", ["fetch_model.py", "--repo", "org/model", "--dest", str(tmp_path),
                                      "--mirror", "hf", "--file-workers", "2"])
    assert fetch.main() == 0
    lines = [line.removeprefix("FF_PROGRESS_JSON ") for line in capsys.readouterr().out.splitlines()
             if line.startswith("FF_PROGRESS_JSON ")]
    rows = [json.loads(line) for line in lines]
    assert any(len(row["active"]) == 2 for row in rows)
    assert rows[-1] == {"completed": 2, "total": 2, "active": [], "failed": 0}


def test_cancelled_process_keeps_original_and_does_not_publish_partial(tmp_path):
    import subprocess
    import sys
    started = threading.Event()
    release = threading.Event()
    payload = b"test" * (5 * 1024 * 1024)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_HEAD(self):
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("ETag", '"cancel-test"')
            self.end_headers()
        def do_GET(self):
            started.set()
            release.wait(timeout=10)
            self.send_error(503)

    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=http.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{http.server_port}/file"
    dest = tmp_path / "model.bin"
    original = tmp_path / "original.bin"
    original.write_bytes(b"preserve")
    script = "import sys; from pathlib import Path; from tools.fetch_model import download_file; download_file(sys.argv[1], Path(sys.argv[2]), int(sys.argv[3]), threads=2)"
    proc = subprocess.Popen([sys.executable, "-c", script, url, str(dest), str(len(payload))],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        assert started.wait(timeout=15)
        proc.terminate()
        proc.wait(timeout=10)
        assert not dest.exists()
        assert original.read_bytes() == b"preserve"
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)
        release.set()
        http.shutdown()
        http.server_close()
        thread.join()


def test_real_http_mirror_fallback_keeps_pinned_revision_and_downloads_parallel(tmp_path, monkeypatch):
    import json
    import sys
    import time
    from tools import fetch_model as fetch
    commit = 'a' * 40
    payloads = {'a.bin': b'a' * (128 * 1024), 'b.bin': b'b' * (128 * 1024)}
    calls = []; active = set(); lock = threading.Lock(); overlapped = threading.Event()
    servers = []
    def make_handler(bad):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def do_HEAD(self):
                name = self.path.rsplit('/', 1)[-1]
                if name not in payloads: self.send_error(404); return
                self.send_response(200)
                self.send_header('Content-Length', str(len(payloads[name]) + (1 if bad else 0)))
                self.send_header('ETag', '"stable"'); self.end_headers()
            def do_GET(self):
                with lock: calls.append((bad, self.path))
                if self.path.startswith('/api/models/org/repo/tree/'):
                    data = json.dumps([{'type':'file','path':p,'size':len(v)} for p,v in payloads.items()]).encode()
                elif self.path == '/api/models/org/repo':
                    data = json.dumps({'sha': commit}).encode()
                elif self.path.startswith('/org/repo/resolve/'):
                    name = self.path.rsplit('/', 1)[-1]
                    data = payloads[name]
                    with lock:
                        active.add(name)
                        if len(active) == 2: overlapped.set()
                    time.sleep(.2)
                    with lock: active.discard(name)
                else: self.send_error(404); return
                self.send_response(200); self.send_header('Content-Length',str(len(data)))
                self.send_header('ETag','"stable"'); self.end_headers()
                self.wfile.write(data)
        return Handler
    for bad in (True, False):
        server = ThreadingHTTPServer(('127.0.0.1',0),make_handler(bad))
        thread = threading.Thread(target=server.serve_forever,daemon=True); thread.start()
        servers.append((server,thread))
    try:
        first, second = [f'http://127.0.0.1:{s.server_port}' for s,_ in servers]
        monkeypatch.setattr(fetch, 'MIRRORS', {'mirror':first,'hf':second})
        monkeypatch.setattr(sys, 'argv',['fetch_model.py','--repo','org/repo','--dest',str(tmp_path),
                                         '--file-workers','2','--threads','1'])
        assert fetch.main() == 0
        assert overlapped.is_set()
        assert all((tmp_path/name).read_bytes()==data for name,data in payloads.items())
        assert all('/resolve/'+commit+'/' in path for bad,path in calls if not bad and '/resolve/' in path)
    finally:
        for server,thread in servers: server.shutdown(); server.server_close(); thread.join()


def test_completed_download_with_unknown_size_is_reused(monkeypatch, tmp_path):
    from tools import fetch_model
    dest = tmp_path / 'cached.whl'
    dest.write_bytes(b'complete')
    monkeypatch.setattr(fetch_model, '_identity', lambda url: (8, '"etag"'))
    assert fetch_model.download_file('https://example.test/cached.whl', dest, 0)
    assert dest.read_bytes() == b'complete'
