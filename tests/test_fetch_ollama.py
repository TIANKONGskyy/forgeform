import hashlib
import io
import json
from pathlib import Path

import pytest

from tools import fetch_ollama


def test_metadata_rejects_unexpected_installer_url(monkeypatch):
    data = {'tag_name': 'v1.2.3', 'assets': [{'name': 'OllamaSetup.exe', 'size': 1000000,
        'digest': 'sha256:' + 'a' * 64, 'browser_download_url': 'https://evil.example/file.exe'}]}
    monkeypatch.setattr(fetch_ollama, 'gh_urls', lambda url: [url])
    monkeypatch.setattr(fetch_ollama, 'urlopen', lambda *a, **kw: io.BytesIO(json.dumps(data).encode()))
    with pytest.raises(RuntimeError, match='官方版本信息'):
        fetch_ollama.metadata()


def test_download_falls_back_after_hash_mismatch(tmp_path, monkeypatch):
    payload = b'correct binary'
    monkeypatch.setattr(fetch_ollama, 'metadata', lambda: ('https://github.com/ollama/file', len(payload), hashlib.sha256(payload).hexdigest()))
    monkeypatch.setattr(fetch_ollama, 'gh_urls', lambda url: ['https://first.example/file', 'https://second.example/file'])
    monkeypatch.setattr(fetch_ollama, '_head', lambda url: (len(payload), False))
    calls = []
    def download(url, dest, size, ranges, conns):
        calls.append(url)
        dest.write_bytes(b'bad' if len(calls) == 1 else payload)
    monkeypatch.setattr(fetch_ollama, '_download', download)
    dest = tmp_path / 'setup.exe'
    fetch_ollama.fetch(dest)
    assert len(calls) == 2 and dest.read_bytes() == payload


def test_verify_downloaded_model_from_service(tmp_path, monkeypatch):
    from backend.studio import Studio
    app = Studio(tmp_path)
    monkeypatch.setattr('urllib.request.urlopen', lambda *a, **kw: io.BytesIO(
        json.dumps({'models': [{'name': 'qwen3.5:2b-q4_K_M'}]}).encode()))
    app._verify_ollama_models(['qwen3.5:2b-q4_K_M'])
    with pytest.raises(RuntimeError, match='未确认所选模型'):
        app._verify_ollama_models(['other:latest'])


def test_installer_waits_without_inheritable_log_pipes(tmp_path, monkeypatch):
    import subprocess
    from backend.studio import Studio
    app = Studio(tmp_path)
    calls = []
    class Child:
        def wait(self):
            return 0
    def launch(argv, **kw):
        calls.append(kw)
        return Child()
    monkeypatch.setattr('backend.studio.subprocess.Popen', launch)
    app._run_ollama_installer(['fake-installer.exe', '/VERYSILENT'])
    assert calls[0]['stdout'] == subprocess.DEVNULL
    assert calls[0]['stderr'] == subprocess.DEVNULL
    assert not app.children


def test_pull_targets_the_service_used_by_forgeform(tmp_path, monkeypatch):
    from backend.studio import Studio
    app = Studio(tmp_path)
    monkeypatch.setenv('OLLAMA_HOST', 'http://remote.example:11434')
    seen = []
    class Child:
        stdout = []
        def wait(self): return 0
    def launch(argv, **kw):
        seen.append(kw['env']['OLLAMA_HOST'])
        return Child()
    monkeypatch.setattr('backend.studio.subprocess.Popen', launch)
    app.command(['ollama.exe', 'pull', 'qwen3.5:2b-q4_K_M'])
    assert seen == ['127.0.0.1:11434']


@pytest.mark.skipif(__import__('os').name != 'nt', reason='Windows Authenticode')
def test_unsigned_installer_fails_authenticode_check(tmp_path):
    import subprocess
    root = Path(__file__).resolve().parents[1]
    setup = tmp_path / 'OllamaSetup.exe'
    setup.write_bytes(b'not a signed installer')
    result = subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
                             '-File', str(root / 'tools' / 'verify_ollama.ps1'), str(setup)],
                            capture_output=True, timeout=30)
    assert result.returncode != 0
