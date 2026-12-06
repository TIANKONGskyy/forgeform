from pathlib import Path
from types import SimpleNamespace
import subprocess

import pytest

from backend import torch_doctor as doctor


def result(code=0, out='', err=''):
    return SimpleNamespace(returncode=code, stdout=out, stderr=err)


def test_diagnose_uses_actual_target_torch_spec_and_handles_empty_stderr(tmp_path, monkeypatch):
    torch_dir = tmp_path / 'different-site' / 'torch'
    (torch_dir / 'lib').mkdir(parents=True)
    (torch_dir / 'lib' / 'c10.dll').touch()
    calls = []
    def run(python, code, env=None, timeout=120):
        calls.append((python, code))
        if 'sys.version' in code:
            return result(out='3.12.5\n')
        if 'find_spec' in code:
            return result(out=str(torch_dir) + '\n')
        return result(code=1)
    monkeypatch.setattr(doctor, '_run', run)
    info = doctor.diagnose('target-python')
    assert info['torch_dir'] == str(torch_dir) and info['has_c10']
    assert not info['import_ok'] and '退出码 1' in info['error']
    assert all(c[0] == 'target-python' for c in calls)


@pytest.mark.parametrize('exc', [OSError('missing'), subprocess.TimeoutExpired('python', 120)])
def test_diagnose_and_clean_probe_survive_process_failure(monkeypatch, exc):
    def failing(*args, **kwargs):
        raise exc
    monkeypatch.setattr(doctor, '_run', failing)
    info = doctor.diagnose('missing')
    assert not info['import_ok'] and type(exc).__name__ in info['error']
    assert doctor.retry_clean_env('missing') is False


def test_unverified_installers_are_never_executed(tmp_path, monkeypatch):
    (tmp_path / 'vc_redist.x64.exe').write_bytes(b'untrusted')
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('TEMP', str(tmp_path))
    calls = []
    monkeypatch.setattr(doctor.subprocess, 'run', lambda *a, **k: calls.append((a, k)))
    logs = []
    assert doctor.try_vcruntime_repair(logs.append) is False
    assert calls == [] and '微软官方' in logs[0]
