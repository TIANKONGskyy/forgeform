import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

import pytest

from backend.backends.recommend import Download, Profile
from backend.studio import Studio, _installation_lock


def test_cancel_blocks_new_job_until_worker_exits(tmp_path):
    app = Studio(tmp_path)
    entered = threading.Event()
    release = threading.Event()
    def slow():
        entered.set()
        assert release.wait(5)
    app.start_job('first', slow)
    assert entered.wait(5)
    app.cancel()
    assert app.job['status'] == 'cancelling'
    with pytest.raises(ValueError):
        app.start_job('second', lambda: None)
    assert app.cancelled.is_set()
    release.set()
    for _ in range(100):
        if app.job['status'] == 'cancelled':
            break
        time.sleep(.02)
    assert app.job['status'] == 'cancelled'
    app.start_job('second', lambda: None)


def test_cancel_stops_all_parallel_owned_processes(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    app = Studio(tmp_path)
    def work():
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(app.command, [sys.executable, '-u', '-c',
                                                 'import time; print("started",flush=True); time.sleep(60)'])
                       for _ in range(2)]
            for future in futures:
                future.result()
    app.start_job('parallel', work)
    for _ in range(200):
        with app.lock:
            children = list(app.children)
        if len(children) == 2:
            break
        time.sleep(.02)
    assert len(children) == 2
    app.cancel()
    for _ in range(300):
        if app.job['status'] == 'cancelled':
            break
        time.sleep(.02)
    assert app.job['status'] == 'cancelled'
    assert all(child.poll() is not None for child in children)


def test_cancel_before_commit_preserves_config(tmp_path):
    app = Studio(tmp_path)
    (tmp_path / '.venv').mkdir()
    (tmp_path / '.venv' / '.deps-ok').touch()
    config = tmp_path / 'config.json'
    config.write_text('{"original":true}')
    app.plans['test'] = Profile('test', 'test', '', 'direct',
        downloads=[Download('image', 'image', 'repo', str(tmp_path / 'model'))],
        config_patch={'backend': {'mode': 'direct'}})
    app.command = lambda argv: app.cancelled.set()
    with pytest.raises(RuntimeError, match='配置未保存'):
        app.install('test')
    assert json.loads(config.read_text()) == {'original': True}


def test_installation_lock_contends_across_processes_and_releases(tmp_path):
    repo = Path(__file__).resolve().parents[1]
    code = ('import sys; from backend.studio import _installation_lock; '
            'root=sys.argv[1]; '
            'exec("with _installation_lock(root):\\n print(\\\"acquired\\\")")')
    env = dict(os.environ, PYTHONPATH=str(repo), PYTHONUTF8='1')
    with _installation_lock(tmp_path):
        result = subprocess.run([sys.executable, '-c', code, str(tmp_path)], env=env,
                                capture_output=True, text=True, encoding='utf-8', timeout=20)
        assert result.returncode != 0
        assert '另一窗口' in result.stderr
    result = subprocess.run([sys.executable, '-c', code, str(tmp_path)], env=env,
                            capture_output=True, text=True, encoding='utf-8', timeout=20)
    assert result.returncode == 0 and 'acquired' in result.stdout


def test_aggregate_progress_validates_and_ignores_bad_payload(tmp_path):
    app = Studio(tmp_path)
    app._parse_progress('FF_PROGRESS_JSON {"completed":2,"total":10,"failed":1,"preparing":1,"active":["a","b"]}')
    assert (app.job['download_completed'], app.job['download_total'], app.job['download_files'],
            app.job['download_failed'], app.job['download_preparing']) == (2, 10, 2, 1, 1)
    before = dict(app.job)
    app._parse_progress('FF_PROGRESS_JSON {"completed":100,"total":1,"failed":0,"active":[]}')
    assert app.job['download_completed'] == before['download_completed']
