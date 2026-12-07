import sys
import pytest
from backend.studio import Studio, CommandFailed
from backend import torch_doctor, torch_install


def test_command_preserves_process_error_for_repair(tmp_path):
    app = Studio(tmp_path)
    with pytest.raises(CommandFailed) as caught:
        app.command([sys.executable, '-c', "import sys; print('WinError 1114 c10.dll', file=sys.stderr); sys.exit(1)"])
    assert 'c10.dll' in caught.value.output_tail
    assert '退出码' in str(caught.value)


def test_full_cuda_validation_is_retried_after_reinstall(tmp_path, monkeypatch):
    app = Studio(tmp_path)
    calls = []
    def command(argv, **kwargs):
        calls.append(argv)
        if len(calls) == 1:
            raise CommandFailed(1, 'OSError: [WinError 1114] c10.dll')
    monkeypatch.setattr(app, 'command', command)
    monkeypatch.setattr(torch_doctor, 'diagnose', lambda p, **kwargs: {'version':'3', 'torch_dir':'x', 'has_c10':True, 'vcruntime':True, 'msvcp':True})
    monkeypatch.setattr(torch_doctor, 'retry_clean_env', lambda p, **kwargs: False)
    installed = []
    monkeypatch.setattr(torch_install, 'install', lambda *a, **kw: installed.append(True))
    app._verify_torch_runtime()
    assert installed and len(calls) == 2
    assert calls[0] == calls[1] and 'hy3dgen' in calls[1][2] and 'torch.ones' in calls[1][2]


def test_clean_probe_checks_full_cuda_but_does_not_claim_normal_environment_repaired(tmp_path, monkeypatch):
    app = Studio(tmp_path)
    calls = []
    def command(argv, **kwargs):
        calls.append((argv, kwargs))
        if len(calls) == 1:
            raise CommandFailed(1, 'c10.dll WinError 1114')
    monkeypatch.setattr(app, 'command', command)
    monkeypatch.setattr(torch_doctor, 'diagnose', lambda p, **kwargs: {'version':'3', 'torch_dir':'x', 'has_c10':True, 'vcruntime':True, 'msvcp':True})
    monkeypatch.setattr(torch_doctor, 'retry_clean_env', lambda p, **kwargs: True)
    with pytest.raises(RuntimeError, match='PATH'):
        app._verify_torch_runtime()
    assert calls[0][0] == calls[1][0]
    assert calls[1][1]['env_overrides']['PYTHONHOME'] == ''
    assert 'hy3dgen' in calls[1][0][2]


@pytest.mark.parametrize('kind', ['cancel', 'timeout', 'other'])
def test_cancel_timeout_and_unrelated_errors_do_not_repair(tmp_path, monkeypatch, kind):
    app = Studio(tmp_path)
    def fail(argv, **kwargs):
        if kind == 'cancel':
            app.cancelled.set()
            raise CommandFailed(1, 'c10.dll')
        if kind == 'timeout':
            raise RuntimeError('timeout')
        raise CommandFailed(1, 'unrelated error')
    monkeypatch.setattr(app, 'command', fail)
    monkeypatch.setattr(torch_doctor, 'diagnose', lambda p, **kwargs: pytest.fail('unexpected repair'))
    with pytest.raises(RuntimeError):
        app._verify_torch_runtime()


def test_clean_torch_probe_with_failed_full_check_continues_repair(tmp_path, monkeypatch):
    app = Studio(tmp_path)
    calls = []
    def command(argv, **kwargs):
        calls.append((argv, kwargs))
        if len(calls) <= 2:
            raise CommandFailed(1, 'WinError 1114 c10.dll')
    monkeypatch.setattr(app, 'command', command)
    monkeypatch.setattr(torch_doctor, 'diagnose', lambda p, **kwargs: {'version':'3', 'torch_dir':'x', 'has_c10':True, 'vcruntime':True, 'msvcp':True})
    monkeypatch.setattr(torch_doctor, 'retry_clean_env', lambda p, **kwargs: True)
    installed = []
    monkeypatch.setattr(torch_install, 'install', lambda *a, **kw: installed.append(True))
    app._verify_torch_runtime()
    assert installed and len(calls) == 3
    assert calls[1][1]['env_overrides'] and 'env_overrides' not in calls[2][1]
    assert calls[0][0] == calls[1][0] == calls[2][0]


@pytest.mark.parametrize('failure', ['cancel', 'timeout'])
def test_clean_full_check_cancel_or_timeout_does_not_reinstall(tmp_path, monkeypatch, failure):
    app = Studio(tmp_path)
    calls = []
    def command(argv, **kwargs):
        calls.append(argv)
        if len(calls) == 1:
            raise CommandFailed(1, 'c10.dll')
        if failure == 'cancel':
            app.cancelled.set()
            raise CommandFailed(1, 'c10.dll')
        raise RuntimeError('timeout')
    monkeypatch.setattr(app, 'command', command)
    monkeypatch.setattr(torch_doctor, 'diagnose', lambda p, **kwargs: {'version':'3', 'torch_dir':'x', 'has_c10':True, 'vcruntime':True, 'msvcp':True})
    monkeypatch.setattr(torch_doctor, 'retry_clean_env', lambda p, **kwargs: True)
    monkeypatch.setattr(torch_install, 'install', lambda *a, **kw: pytest.fail('unexpected reinstall'))
    with pytest.raises(RuntimeError):
        app._verify_torch_runtime()


def test_real_hung_validation_process_is_stopped(tmp_path):
    import time
    app = Studio(tmp_path)
    started = time.monotonic()
    with pytest.raises(RuntimeError, match='验证超时'):
        app.command([sys.executable, '-u', '-c', 'import time; print("started", flush=True); time.sleep(30)'], timeout=.5)
    assert time.monotonic() - started < 5
    assert not app.children


def test_real_hung_diagnostic_is_cancellable():
    import threading
    import time
    stop = threading.Event()
    threading.Timer(.4, stop.set).start()
    started = time.monotonic()
    with pytest.raises(RuntimeError, match='取消'):
        torch_doctor._run(sys.executable, 'import time; time.sleep(30)', timeout=10, should_abort=stop.is_set)
    assert time.monotonic() - started < 5


def test_real_hung_diagnostic_timeout_does_not_become_repair_result():
    import time
    started = time.monotonic()
    with pytest.raises(TimeoutError):
        torch_doctor._safe_run(sys.executable, 'import time; time.sleep(30)', timeout=.5, should_abort=lambda: False)
    assert time.monotonic() - started < 5
