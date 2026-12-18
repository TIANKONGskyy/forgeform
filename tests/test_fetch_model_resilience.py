# -*- coding: utf-8 -*-
"""模型下载器的重试/换源回归（2026-12-18 笔记本实测）。

现场：SSD-1B 18 个文件下了 24 分钟。日志里成片的
  [segmind/SSD-1B] 中断: HTTPError（第 1 次）…（第 10 次）→ 换源
  [segmind/SSD-1B] unet/config.json：当前源失败，尝试下一来源
根因：
  · _stream_download 对所有异常一律重试 10 次（每次睡 2 秒），404/451/502 也一样；
  · 一个文件在某个源上失败后，后续文件仍会轮转到这个源（hf 直连 21 秒超时、
    hf-api.gitee.com 秒 502，却每个文件都可能排在第一位）；
  · ModelScope 的 GET 不回显 X-Linked-Etag，流式下载却拿 HEAD 的 ETag 去比对 →
    每次必抛「服务器文件标识已变化」，小文件 10 连败。
"""
from __future__ import annotations

import io
import threading
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from tools import fetch_model as fetch


@pytest.fixture
def status_server():
    hits = []
    state = {"status": 404}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_HEAD(self):
            self.send_response(200)
            self.send_header("Content-Length", "10")
            self.send_header("ETag", '"v"')
            self.end_headers()

        def do_GET(self):
            hits.append(1)
            self.send_response(state["status"])
            self.send_header("Content-Length", "0")
            self.end_headers()

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{srv.server_port}/f", state, hits
    srv.shutdown()
    srv.server_close()
    thread.join()


def test_permanent_http_error_does_not_retry(status_server, tmp_path, monkeypatch):
    url, state, hits = status_server
    state["status"] = 404
    monkeypatch.setattr(fetch.time, "sleep", lambda *_: None)
    assert fetch._stream_download(url, tmp_path / "a.bin", 10, retries=5,
                                  part=tmp_path / "a.part") is False
    assert len(hits) == 1


def test_gateway_error_is_capped_at_three_attempts(status_server, tmp_path, monkeypatch):
    url, state, hits = status_server
    state["status"] = 502
    monkeypatch.setattr(fetch.time, "sleep", lambda *_: None)
    assert fetch._stream_download(url, tmp_path / "a.bin", 10, retries=10,
                                  part=tmp_path / "a.part") is False
    assert len(hits) == 3


def test_retry_cap_classifies_errors():
    assert fetch._retry_cap(urllib.error.URLError("timeout")) == 3
    assert fetch._retry_cap(urllib.error.HTTPError("u", 502, "bad", {}, None)) == 3
    assert fetch._retry_cap(urllib.error.HTTPError("u", 404, "nf", {}, None)) == 10 ** 6
    assert fetch._retry_cap(ConnectionResetError("drop")) == 10 ** 6


def test_modelscope_stream_path_does_not_send_if_match(tmp_path, monkeypatch):
    """ModelScope/Gitee：HEAD 给 X-Linked-Etag，GET 不带 ETag → 流式路不能拿它做 If-Match。"""
    seen = {}

    def fake_identity(url):
        return 0, "linked-etag"

    def fake_stream(url, dest, size, retries=10, part=None, etag=""):
        seen["etag"] = etag
        return False

    monkeypatch.setattr(fetch, "_identity", fake_identity)
    monkeypatch.setattr(fetch, "_stream_download", fake_stream)
    url = "https://modelscope.cn/models/AI-ModelScope/SSD-1B/resolve/master/vae/config.json"
    assert fetch.download_file(url, tmp_path / "c.json", 602, threads=1) is False
    assert seen["etag"] == ""


def test_rank_sources_returns_rates_for_dead_source(monkeypatch):
    class Response(io.BytesIO):
        status = 206
        headers = {"Content-Range": "bytes 0-262143/1048576"}

    def open_url(req, timeout):
        if "unavailable" in req.full_url:
            raise OSError("offline")
        if "slow" in req.full_url:
            fetch.time.sleep(.05)
        return Response(b"x" * 262144)

    monkeypatch.setattr(fetch, "_route_open", open_url)
    ranked, rates = fetch.rank_file_sources(
        "org/model", "a" * 40, [("weights", 1048576)],
        ["https://slow", "https://unavailable", "https://fast"], with_rates=True)
    assert ranked == ["https://fast", "https://slow", "https://unavailable"]
    assert rates["https://unavailable"] is None
    assert rates["https://fast"] is not None


def test_probe_failure_and_listing_429_retry(tmp_path, monkeypatch):
    import sys

    monkeypatch.setattr(fetch, "MIRRORS", {"mirror": "https://first.invalid",
                                           "hf": "https://second.invalid"})
    monkeypatch.setattr(fetch, "probe_mirrors", lambda repo: ("", 999.0))
    commit = "a" * 40
    monkeypatch.setattr(fetch, "resolve_revision", lambda repo, base: commit)
    attempts = []

    def listing(repo, base, revision):
        attempts.append(base)
        if base == "https://first.invalid":
            raise urllib.error.HTTPError(base, 429, "rate", {}, None)
        return [("f.bin", 3)]

    monkeypatch.setattr(fetch, "list_files", listing)
    monkeypatch.setattr(fetch.time, "sleep", lambda *_: None)
    monkeypatch.setattr(fetch, "download_file", lambda url, dest, size, threads: True)
    monkeypatch.setattr(sys, "argv", ["fetch_model.py", "--repo", "org/model",
                                      "--dest", str(tmp_path), "--file-workers", "1"])
    assert fetch.main() == 0
    # 探活失败不再直接退出：429 的源重试 3 次后，换下一个源列文件成功
    assert attempts.count("https://first.invalid") == 3
    assert "https://second.invalid" in attempts


def test_failed_source_is_demoted_for_later_files(tmp_path, monkeypatch):
    import sys

    monkeypatch.setattr(fetch, "MIRRORS", {"mirror": "https://first.invalid",
                                           "hf": "https://second.invalid"})
    monkeypatch.setattr(fetch, "probe_mirrors", lambda repo: ("https://first.invalid", 0.1))
    commit = "a" * 40
    monkeypatch.setattr(fetch, "resolve_revision", lambda repo, base: commit)
    monkeypatch.setattr(fetch, "list_files", lambda repo, base, revision:
                        [("a.bin", 3), ("b.bin", 3), ("c.bin", 3)])
    calls = []

    def download(url, dest, size, threads):
        calls.append(url)
        return url.startswith("https://second.invalid")

    monkeypatch.setattr(fetch, "download_file", download)
    monkeypatch.setattr(sys, "argv", ["fetch_model.py", "--repo", "org/model",
                                      "--dest", str(tmp_path), "--file-workers", "1"])
    assert fetch.main() == 0
    # 3 个文件：第一个先试 first（失败）再 second；后两个直接用 second，不再先撞 first
    assert len(calls) == 4
    assert calls[-1].startswith("https://second.invalid")


def test_hf_listing_failure_falls_back_to_modelscope_listing(tmp_path, monkeypatch):
    """#174 续：HF API 429/超时时，已映射 ModelScope 的仓库改用 MS 文件清单。"""
    import sys

    monkeypatch.setattr(fetch, "probe_mirrors", lambda repo: ("", 999.0))
    monkeypatch.setattr(fetch, "resolve_revision", lambda repo, base: "a" * 40)

    def listing(repo, base, revision):
        raise urllib.error.HTTPError(base, 429, "rate", {}, None)

    monkeypatch.setattr(fetch, "list_files", listing)
    monkeypatch.setattr(fetch, "list_files_modelscope",
                        lambda repo: [("vae/config.json", 602), ("unet/w.bin", 3)])
    monkeypatch.setattr(fetch.time, "sleep", lambda *_: None)
    calls = []

    def download(url, dest, size, threads):
        calls.append(url)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"x" * size)
        return True

    monkeypatch.setattr(fetch, "download_file", download)
    monkeypatch.setattr(sys, "argv", ["fetch_model.py", "--repo", "segmind/SSD-1B",
                                      "--dest", str(tmp_path), "--include", r"^vae/",
                                      "--file-workers", "1"])
    assert fetch.main() == 0
    assert len(calls) == 1 and calls[0].startswith("https://modelscope.cn/models/AI-ModelScope/SSD-1B/")
