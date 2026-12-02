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
    monkeypatch.setattr(fetch, 'list_files', lambda repo, base: [('weights.safetensors', 3)])
    calls = []
    def download(url, dest, size, threads):
        calls.append(url)
        return url.startswith('https://second.invalid')
    monkeypatch.setattr(fetch, 'download_file', download)
    monkeypatch.setattr(sys, 'argv', ['fetch_model.py', '--repo', 'org/model', '--dest', str(tmp_path)])
    assert fetch.main() == 0
    assert len(calls) == 2 and calls[1].startswith('https://second.invalid')
    calls.clear()
    monkeypatch.setattr(sys, 'argv', ['fetch_model.py', '--repo', 'org/model', '--dest', str(tmp_path), '--mirror', 'mirror'])
    assert fetch.main() == 1
    assert len(calls) == 1 and calls[0].startswith('https://first.invalid')
