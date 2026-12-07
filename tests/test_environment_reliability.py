import sys
import threading
import time
from types import SimpleNamespace

import pytest

from backend import studio
from backend.backends.recommend import Download
from backend.studio import Studio


@pytest.mark.parametrize('version,vision,force', [('', '0.20.0+cpu', True),
                                                   ('12.6', '0.20.0+cpu', True),
                                                   ('12.6', '0.21.0+cu126', False)])
def test_existing_torch_build_selects_gpu_repair(tmp_path, monkeypatch, version, vision, force):
    app = Studio(tmp_path)
    commands = []
    monkeypatch.setattr(studio.subprocess, 'run', lambda *a, **k: SimpleNamespace(
        returncode=0, stdout='CUDA_BUILD=' + version + '\nVISION_BUILD=' + vision + '\n'))
    monkeypatch.setattr(app, 'command', lambda argv, **kwargs: commands.append(argv))
    app._install_prerequisites([Download('framework', 'pydeps', 'deps')])
    # torch 装了两次也可能（镜像失败→官方），取第一条装 torch 的命令即可
    install = next(c for c in commands if any('torch' in str(x) for x in c))
    assert ('--force-reinstall' in install) is force
    # 2026-12-03：来源从写死的 TORCH_INDEX 收进 backend/torch_install.py。
    # 本用例里镜像目录取不到（conftest 默认断网），所以应走官方源分支。
    joined = ' '.join(install)
    assert '--index-url' in install
    assert 'download.pytorch.org/whl/' in joined
    assert any('torch.ones(1, device="cuda")' in ' '.join(c) for c in commands)


def test_inference_dependencies_retry_official_mirror_and_honor_cancel(tmp_path, monkeypatch):
    app = Studio(tmp_path)
    calls = []
    monkeypatch.setattr(studio, 'PIP_ARGS', ['-i', 'https://mirror.invalid/simple'])
    def command(argv):
        calls.append(argv)
        if 'https://mirror.invalid/simple' in argv:
            raise RuntimeError('mirror unavailable')
    monkeypatch.setattr(app, 'command', command)
    app._pip_install_with_fallback(['diffusers'])
    # 2026-12-05：每个源内部会重试 N 次（默认 3），所以镜像段会有多次调用。
    # 只锁两件事：先镜像、后官方，且最后一次必须是官方源。
    assert len(calls) >= 2
    assert 'https://pypi.org/simple' in calls[-1]
    assert 'https://mirror.invalid/simple' in calls[0]
    calls.clear()
    app.cancelled.set()
    with pytest.raises(RuntimeError):
        app._pip_install_with_fallback(['diffusers'])
    # 2026-12-05：取消后不再发起任何 pip 调用（之前会先跑一次）
    assert len(calls) == 0


def test_failed_environment_repair_clears_old_success_marker(tmp_path, monkeypatch):
    app = Studio(tmp_path)
    venv = tmp_path / '.venv'
    venv.mkdir()
    marker = venv / '.deps-ok'
    marker.touch()
    def command(argv):
        raise RuntimeError('broken')
    monkeypatch.setattr(app, 'command', command)
    with pytest.raises(RuntimeError):
        app.runtime_install()
    assert not marker.exists()


def test_pip_output_can_be_silent_while_download_io_continues(tmp_path, monkeypatch):
    app = Studio(tmp_path)
    stopped = threading.Event()
    class Output:
        def __iter__(self):
            time.sleep(.5)
            return iter([])
    class Child:
        stdout = Output()
        def wait(self): return 0
    child = Child()
    monkeypatch.setattr(studio, 'PIP_IDLE_TIMEOUT', .2)
    monkeypatch.setattr(studio, '_process_io_bytes', lambda proc: time.monotonic())
    monkeypatch.setattr(studio.subprocess, 'Popen', lambda *a, **kw: child)
    monkeypatch.setattr(app, '_stop_children', lambda children: stopped.set())
    app.command([sys.executable, '-m', 'pip', 'install', 'package'])
    assert not stopped.is_set()


def test_torch_download_active_io_is_not_killed_by_shorter_idle_limit(tmp_path, monkeypatch):
    app = Studio(tmp_path)
    stopped = threading.Event()
    class Output:
        def __iter__(self):
            time.sleep(.45)
            return iter([])
    class Child:
        stdout = Output()
        def wait(self): return 0
    monkeypatch.setattr(studio, 'PIP_TORCH_IDLE_TIMEOUT', .15)
    monkeypatch.setattr(studio, '_process_io_bytes', lambda proc: time.monotonic())
    monkeypatch.setattr(studio, '_pip_progress_mode', lambda *args: 'raw')
    monkeypatch.setattr(studio.subprocess, 'Popen', lambda *a, **kw: Child())
    monkeypatch.setattr(app, '_stop_children', lambda children: stopped.set())
    app.command([sys.executable, '-m', 'pip', 'install', 'torch==2.6.0'])
    assert not stopped.is_set()


@pytest.mark.parametrize('package', ['torchvision==0.21', r'C:\cache\torch-2.6.0+cu126-cp312-cp312-win_amd64.whl'])
def test_silent_torch_download_stops_after_shorter_idle_limit(tmp_path, monkeypatch, package):
    app = Studio(tmp_path)
    stopped = threading.Event()
    class Output:
        def __iter__(self):
            assert stopped.wait(3)
            return iter([])
    class Child:
        stdout = Output()
        def wait(self): return 1
    monkeypatch.setattr(studio, 'PIP_TORCH_IDLE_TIMEOUT', .15)
    monkeypatch.setattr(studio, '_process_io_bytes', lambda proc: None)
    monkeypatch.setattr(studio, '_pip_progress_mode', lambda *args: 'raw')
    monkeypatch.setattr(studio.subprocess, 'Popen', lambda *a, **kw: Child())
    monkeypatch.setattr(app, '_stop_children', lambda children: stopped.set())
    with pytest.raises(RuntimeError, match='无输出且无可观察读写'):
        app.command([sys.executable, '-m', 'pip', 'install', package])
    assert stopped.is_set()


@pytest.mark.parametrize('help_text,expected', [
    ('  --progress-bar <progress_bar>\n     [on, off, raw] (default: on)\n  --other', 'raw'),
    ('  --progress-bar <progress_bar>\n     [on, off] (default: on)\n  --other', 'on'),
])
def test_pip_progress_mode_respects_installed_version(monkeypatch, help_text, expected):
    monkeypatch.setattr(studio.subprocess, 'run', lambda *a, **kw:
                        SimpleNamespace(returncode=0, stdout=help_text))
    assert studio._pip_progress_mode(sys.executable, {}) == expected


def test_pip_raw_progress_is_shown_in_environment_lane(tmp_path, monkeypatch):
    app = Studio(tmp_path)
    app.job['install_tasks'] = [{'key': 'environment', 'detail': '安装应用依赖'}]
    class Child:
        stdout = iter(['Downloading test.whl\n', 'Progress 524288 of 1048576\n',
                       'Progress 1048576 of 1048576\n'])
        def wait(self): return 0
    monkeypatch.setattr(studio, '_pip_progress_mode', lambda *args: 'raw')
    monkeypatch.setattr(studio.subprocess, 'Popen', lambda *a, **kw: Child())
    app.command([sys.executable, '-m', 'pip', 'install', 'test-package'])
    assert '安装应用依赖 · 1.0 / 1.0 MB' == app.job['install_tasks'][0]['detail']
    assert not any(line.startswith('Progress ') for line in app.job['logs'])


def test_pip_idle_notices_restart_after_output(tmp_path, monkeypatch):
    app = Studio(tmp_path)
    class Output:
        def __iter__(self):
            time.sleep(.17)
            yield 'new activity\n'
            time.sleep(.20)
    class Child:
        stdout = Output()
        def wait(self): return 0
    monkeypatch.setattr(studio, 'PIP_IDLE_TIMEOUT', .4)
    monkeypatch.setattr(studio, 'PIP_IDLE_NOTICE', .05)
    monkeypatch.setattr(studio, '_process_io_bytes', lambda proc: None)
    monkeypatch.setattr(studio, '_pip_progress_mode', lambda *args: 'on')
    monkeypatch.setattr(studio.subprocess, 'Popen', lambda *a, **kw: Child())
    app.command([sys.executable, '-m', 'pip', 'install', 'test-package'])
    assert sum('依赖安装仍在处理' in line for line in app.job['logs']) >= 2
