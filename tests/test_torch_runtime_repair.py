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
    monkeypatch.setattr(torch_doctor, 'diagnose', lambda p: {'version':'3', 'torch_dir':'x', 'has_c10':True, 'vcruntime':True, 'msvcp':True})
    monkeypatch.setattr(torch_doctor, 'retry_clean_env', lambda p: False)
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
    monkeypatch.setattr(torch_doctor, 'diagnose', lambda p: {'version':'3', 'torch_dir':'x', 'has_c10':True, 'vcruntime':True, 'msvcp':True})
    monkeypatch.setattr(torch_doctor, 'retry_clean_env', lambda p: True)
    with pytest.raises(RuntimeError, match='PATH'):
        app._verify_torch_runtime()
    assert calls[0][0] == calls[1][0]
    assert calls[1][1]['env_overrides']['PYTHONHOME'] == ''
    assert 'hy3dgen' in calls[1][0][2]


@pytest.mark.parametrize('kind', ['cancel', 'timeout', 'other'])
def test_cancel_timeout_and_unrelated_errors_do_not_repair(tmp_path, monkeypatch, kind):
    app = Studio(tmp_path)
    def fail(argv):
        if kind == 'cancel':
            app.cancelled.set()
            raise CommandFailed(1, 'c10.dll')
        if kind == 'timeout':
            raise RuntimeError('timeout')
        raise CommandFailed(1, 'unrelated error')
    monkeypatch.setattr(app, 'command', fail)
    monkeypatch.setattr(torch_doctor, 'diagnose', lambda p: pytest.fail('unexpected repair'))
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
    monkeypatch.setattr(torch_doctor, 'diagnose', lambda p: {'version':'3', 'torch_dir':'x', 'has_c10':True, 'vcruntime':True, 'msvcp':True})
    monkeypatch.setattr(torch_doctor, 'retry_clean_env', lambda p: True)
    installed = []
    monkeypatch.setattr(torch_install, 'install', lambda *a, **kw: installed.append(True))
    app._verify_torch_runtime()
    assert installed and len(calls) == 3
    assert calls[1][1]['env_overrides'] and not calls[2][1]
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
    monkeypatch.setattr(torch_doctor, 'diagnose', lambda p: {'version':'3', 'torch_dir':'x', 'has_c10':True, 'vcruntime':True, 'msvcp':True})
    monkeypatch.setattr(torch_doctor, 'retry_clean_env', lambda p: True)
    monkeypatch.setattr(torch_install, 'install', lambda *a, **kw: pytest.fail('unexpected reinstall'))
    with pytest.raises(RuntimeError):
        app._verify_torch_runtime()
