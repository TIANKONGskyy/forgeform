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


def test_ollama_signature_verification_is_required_before_install(tmp_path, monkeypatch):
    from backend.studio import Studio
    from backend.backends.recommend import Download
    from unittest.mock import patch
    app = Studio(tmp_path)
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    calls = []
    def command(argv):
        calls.append(argv)
        if any(str(v).endswith('verify_ollama.ps1') for v in argv):
            raise RuntimeError('invalid signature')
    app.command = command
    with patch('backend.studio.shutil.which', return_value=None):
        with pytest.raises(RuntimeError, match='invalid signature'):
            app._install_prerequisites([Download('framework', 'ollama', 'Ollama')])
    assert not any('/VERYSILENT' in cmd for cmd in calls)


def test_winget_network_failure_uses_verified_fallback(tmp_path, monkeypatch):
    from backend.studio import Studio
    from backend.backends.recommend import Download
    from unittest.mock import patch
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    app = Studio(tmp_path)
    calls = []
    def command(argv):
        calls.append(argv)
        if argv[0] == 'winget':
            raise RuntimeError('0x80072efd')
    app.command = command
    with patch('backend.studio.shutil.which', side_effect=lambda name: 'winget' if name == 'winget' else None):
        app._install_prerequisites([Download('framework', 'ollama', 'Ollama')])
    assert len(calls) == 4
    assert calls[0][0] == 'winget'
    assert any(str(x).endswith('fetch_ollama.py') for x in calls[1])
    assert any(str(x).endswith('verify_ollama.ps1') for x in calls[2])
    assert '/VERYSILENT' in calls[3]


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
