import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.studio import Studio


def _wait(app, statuses, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if app.job['status'] in statuses:
            return app.job['status']
        time.sleep(.02)
    raise AssertionError(f"task did not finish: {app.job['status']}")


def test_pause_persists_and_new_studio_can_resume(tmp_path, monkeypatch):
    app = Studio(tmp_path)
    session = {'version': 1, 'key': 'starter', 'llm': '', 'model_root': str(tmp_path / 'models'), 'state': 'running'}
    def install():
        app._write_install_session(session)
        app.command([sys.executable, '-u', '-c', 'import time; time.sleep(60)'])
    app.start_job('install', install, kind='install')
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and not app.children:
        time.sleep(.02)
    assert app.children
    app.pause()
    assert _wait(app, {'paused', 'failed'}) == 'paused'
    assert app._read_install_session()['state'] == 'paused'
    reopened = Studio(tmp_path)
    seen = []
    monkeypatch.setattr(reopened, 'restore_scan', lambda **kw: False)
    def scan(root):
        seen.append(('scan', root))
        reopened.model_root = root
    monkeypatch.setattr(reopened, 'scan', scan)
    monkeypatch.setattr(reopened, 'install', lambda key, llm: seen.append(('install', key, llm)))
    reopened.resume_install()
    assert _wait(reopened, {'done', 'failed'}) == 'done'
    assert seen[-1] == ('install', 'starter', '')
    assert not reopened._install_session_path().exists()


def test_interrupted_session_is_available_after_restart(tmp_path):
    app = Studio(tmp_path)
    app._write_install_session({'version': 1, 'key': 'starter', 'llm': '',
                                'model_root': str(tmp_path / 'models'), 'state': 'running'})
    assert Studio(tmp_path).status()['install_session']['key'] == 'starter'


def test_restore_scan_refreshes_hardware_without_full_model_scan(tmp_path, monkeypatch):
    from backend.backends import detect, recommend
    (tmp_path / 'VERSION').write_text('test', encoding='utf-8')
    (tmp_path / 'config.example.json').write_text('{}', encoding='utf-8')
    first = Studio(tmp_path)
    first.snapshot = {'model_root': str(tmp_path / 'models'), 'frameworks': [],
                      'hardware': {'cuda_driver_max': '12.6', 'driver_version': '560.1', 'cuda_toolkit': ''},
                      'scanned_at': 42}
    first._save_scan_cache()
    monkeypatch.setattr(detect, 'probe_all', lambda **kw: pytest.fail('must not run full scan'))
    monkeypatch.setattr(detect, 'probe_local_diffusers', lambda *a: pytest.fail('must not scan models'))
    monkeypatch.setattr(detect, 'inspect_configured', lambda cfg: [])
    monkeypatch.setattr(recommend, 'probe_hardware', lambda root, include_cuda: recommend.Hardware(
        vram_gb=6, vram_free_gb=4, ram_gb=16, ram_available_gb=10, disk_free_gb=100, gpu_name='GPU'))
    reopened = Studio(tmp_path)
    assert reopened.restore_scan()
    assert reopened.snapshot['cached']
    assert reopened.snapshot['hardware']['vram_free_gb'] == 4
    assert reopened.snapshot['hardware']['cuda_driver_max'] == '12.6'
    assert reopened.snapshot['full_scanned_at'] == 42


def test_cuda_driver_and_toolkit_versions_are_distinguished(monkeypatch):
    from backend.backends import quant, recommend
    monkeypatch.setattr(quant, 'probe_vram', lambda: (6, 5, 'GPU'))
    def run(argv, **kw):
        text = {'nvidia-smi': 'CUDA Version: 12.6', 'nvcc': 'Cuda compilation tools, release 12.4, V12.4.1'}[argv[0]]
        if '--query-gpu=driver_version' in argv:
            text = '560.10'
        return SimpleNamespace(returncode=0, stdout=text)
    monkeypatch.setattr('subprocess.run', run)
    hardware = recommend.probe_hardware('.')
    assert (hardware.cuda_driver_max, hardware.cuda_toolkit, hardware.driver_version) == ('12.6', '12.4', '560.10')


def test_cached_quick_profile_does_not_run_full_scan(tmp_path, monkeypatch):
    from backend import firstrun
    monkeypatch.setattr(firstrun, 'ROOT', tmp_path)
    (tmp_path / 'runtime').mkdir()
    (tmp_path / 'VERSION').write_text('test', encoding='utf-8')
    (tmp_path / 'runtime' / 'scan-cache.json').write_text(json.dumps({
        'schema': 1, 'version': 'test', 'snapshot': {'profiles': [
            {'key': 'starter', 'name': 'Starter', 'fits': True, 'download_gb': 8.5}]}},
        ensure_ascii=False), encoding='utf-8')
    assert firstrun._cached_starter_profile() == {'key': 'starter', 'name': 'Starter', 'gb': 8.5}
    (tmp_path / 'VERSION').write_text('new', encoding='utf-8')
    assert firstrun._cached_starter_profile() is None


def test_prefer_matching_partial_mirror(tmp_path, monkeypatch):
    import hashlib
    from tools import fetch_model
    bases = ['https://fast.example', 'https://previous.example']
    repo, revision, path, size, threads = 'org/model', 'abc', 'weight.bin', 1234, 4
    url = f'{bases[1]}/{repo}/resolve/{revision}/{path}'
    suffix = hashlib.sha256(f'{url}\n"etag"\n{size}\n{threads}'.encode()).hexdigest()[:24]
    part = tmp_path / ('weight.bin.parts-' + suffix)
    part.mkdir()
    (part / '0').write_bytes(b'partial')
    monkeypatch.setattr(fetch_model, '_identity', lambda url: (size, '"etag"'))
    assert fetch_model.prioritize_partial_sources(bases, repo, revision, path,
                                                  tmp_path / path, size, threads)[0] == bases[1]
    monkeypatch.setattr(fetch_model, '_identity', lambda url: (size, '"changed"'))
    assert fetch_model.prioritize_partial_sources(bases, repo, revision, path,
                                                  tmp_path / path, size, threads) == bases
