"""Simulated 16 GB / 6 GB laptop: real Studio HTTP and installation state machine.

Network downloads, environment installs and inference are simulated; this test
does not establish real model compatibility or actual GPU memory consumption.
"""
import json
import shutil
import threading
import time
import urllib.request

from backend.backends import detect, recommend
from backend.studio import Studio, make_server


def wait_for(predicate, seconds=15):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        result = predicate()
        if result:
            return result
        time.sleep(.03)
    raise AssertionError('timed out waiting for simulated workflow')


def test_laptop_scan_parallel_install_pause_restart_resume(tmp_path, monkeypatch):
    (tmp_path / 'VERSION').write_text('test', encoding='utf-8')
    (tmp_path / 'config.example.json').write_text('{}', encoding='utf-8')
    hardware = recommend.Hardware(vram_gb=6, vram_free_gb=5.5, ram_gb=16,
                                  ram_available_gb=12, disk_free_gb=200,
                                  gpu_name='Simulated NVIDIA 6GB', cuda_driver_max='12.6')
    monkeypatch.setattr(recommend, 'probe_hardware', lambda *args, **kw: hardware)
    monkeypatch.setattr(detect, 'probe_all', lambda **kw: [])
    monkeypatch.setattr(detect, 'probe_local_diffusers', lambda *a: detect.Framework('diffusers', 'Diffusers'))
    monkeypatch.setattr(detect, 'guess_comfy_dir', lambda: '')
    monkeypatch.setattr(detect, 'inspect_configured', lambda cfg: [])

    app = Studio(tmp_path)
    server = make_server(app, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f'http://127.0.0.1:{server.server_port}'
    def request(path, data=None):
        req = urllib.request.Request(base + path, data=None if data is None else json.dumps(data).encode(),
            headers={'Content-Type': 'application/json', 'X-Studio-Token': app.token})
        with urllib.request.urlopen(req, timeout=10) as response:
            return json.load(response)

    active = set()
    lock = threading.Lock()
    def simulate_task(name):
        with lock:
            active.add(name)
        while not app.cancelled.wait(.03):
            pass
        raise RuntimeError('paused')
    monkeypatch.setattr(app, 'runtime_install', lambda: simulate_task('environment'))
    monkeypatch.setattr(app, '_install_chat', lambda items: simulate_task('chat'))
    monkeypatch.setattr(app, '_download_models', lambda items: simulate_task('models'))
    try:
        request('/api/scan', {'model_root': str(tmp_path / 'models')})
        wait_for(lambda: app.job['status'] == 'done')
        snapshot = request('/api/status')['snapshot']
        assert snapshot['hardware']['vram_gb'] == 6
        assert snapshot['hardware']['ram_gb'] == 16
        assert snapshot['default'] == 'starter'
        assert not next(p for p in snapshot['profiles'] if p['key'] == 'standard')['fits']
        request('/api/install', {'key': 'starter', 'llm': ''})
        wait_for(lambda: len(active) == 3)
        assert not (tmp_path / 'config.json').exists()
        request('/api/pause', {})
        wait_for(lambda: app.job['status'] == 'paused')
        assert request('/api/status')['install_session']['key'] == 'starter'
    finally:
        server.shutdown()
        server.server_close()
        thread.join()

    # A new Studio instance has no in-memory job; it must reconstruct from disk.
    resumed = Studio(tmp_path)
    assert resumed.status()['install_session']['state'] == 'paused'
    resumed.scan(str(tmp_path / 'models'))
    monkeypatch.setattr(resumed, 'runtime_install', lambda: None)
    monkeypatch.setattr(resumed, '_install_prerequisites', lambda items: None)
    monkeypatch.setattr(resumed, '_install_chat', lambda items: None)
    monkeypatch.setattr(resumed, '_download_models', lambda items: None)
    monkeypatch.setattr(resumed, 'command', lambda argv: None)
    monkeypatch.setattr('subprocess.run', lambda *a, **kw: type('Result', (), {'stdout': ''})())
    resumed.resume_install()
    wait_for(lambda: resumed.job['status'] in ('done', 'failed'))
    assert resumed.job['status'] == 'done', resumed.job['logs']
    config = json.loads((tmp_path / 'config.json').read_text(encoding='utf-8'))
    assert config['runtime']['low_memory']
    assert config['runtime']['max_image_dimension'] == 512
    assert config['runtime']['max_3d_octree'] == 192
    assert resumed.status()['install_session'] is None


def test_laptop_studio_ui_renders_recommendations(tmp_path, monkeypatch):
    import pytest
    from pathlib import Path
    sync_api = pytest.importorskip('playwright.sync_api')
    from backend import firstrun
    (tmp_path / 'VERSION').write_text('test', encoding='utf-8')
    (tmp_path / 'config.example.json').write_text('{}', encoding='utf-8')
    shutil.copytree(Path(__file__).resolve().parents[1] / 'ui', tmp_path / 'ui',
                    ignore=shutil.ignore_patterns('__pycache__'))
    hardware = recommend.Hardware(vram_gb=6, vram_free_gb=5.5, ram_gb=16,
                                  ram_available_gb=12, disk_free_gb=200,
                                  gpu_name='Simulated NVIDIA 6GB', cuda_driver_max='12.6')
    monkeypatch.setattr(recommend, 'probe_hardware', lambda *a, **kw: hardware)
    monkeypatch.setattr(detect, 'probe_all', lambda **kw: [])
    monkeypatch.setattr(detect, 'probe_local_diffusers', lambda *a: detect.Framework('diffusers', 'Diffusers'))
    monkeypatch.setattr(detect, 'guess_comfy_dir', lambda: '')
    monkeypatch.setattr(detect, 'inspect_configured', lambda cfg: [])
    monkeypatch.setattr(firstrun, 'status', lambda: {'stages': {}, 'candidates': [], 'machine': {}})
    app = Studio(tmp_path)
    app.scan()
    monkeypatch.setattr(app, 'hardware', lambda: {'ok': False})
    def waiting_task(*args):
        app.cancelled.wait(15)
        raise RuntimeError('paused')
    monkeypatch.setattr(app, 'runtime_install', waiting_task)
    monkeypatch.setattr(app, '_install_chat', waiting_task)
    monkeypatch.setattr(app, '_download_models', waiting_task)
    server = make_server(app, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with sync_api.sync_playwright() as playwright:
            try:
                browser = playwright.chromium.launch(headless=True)
            except Exception as exc:
                try:
                    browser = playwright.chromium.launch(channel='msedge', headless=True)
                except Exception:
                    pytest.skip(f'Playwright browser unavailable: {exc}')
            page = browser.new_page(viewport={'width': 1360, 'height': 900})
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.goto(f'http://127.0.0.1:{server.server_port}/', wait_until='domcontentloaded')
            page.locator('nav [data-page="setup"]').click()
            page.locator('[data-plan="starter"]').wait_for(timeout=15000)
            assert page.locator('[data-plan="starter"]').is_enabled()
            assert page.locator('[data-plan="standard"]').is_disabled()
            assert '12.6' in page.locator('#hardware').inner_text()
            page.locator('#install').click()
            page.locator('#pause').wait_for(state='visible', timeout=15000)
            page.locator('#pause').click()
            page.locator('#resume').wait_for(state='visible', timeout=15000)
            assert app.status()['install_session']['state'] == 'paused'
            assert not errors, errors
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
