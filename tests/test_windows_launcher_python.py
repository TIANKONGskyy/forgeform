import os
from pathlib import Path
import subprocess

import pytest


@pytest.mark.skipif(os.name != 'nt', reason='Windows PowerShell native command behavior')
def test_missing_py_runtime_continues_to_python_install_path(tmp_path):
    source = (Path(__file__).resolve().parents[1] / 'start.ps1').read_text(encoding='utf-8-sig')
    start = source.index('function Find-SupportedPython {')
    end = source.index('\n$found = Find-SupportedPython', start)
    function = source[start:end]
    script = tmp_path / 'test.ps1'
    script.write_text(r'''
$ErrorActionPreference = 'Stop'
$exe = Join-Path $env:FF_TEST_DIR 'py.exe'
Add-Type -TypeDefinition 'public class Program { public static int Main(string[] args) { System.Console.Error.WriteLine("No suitable Python runtime found"); return 1; } }' -OutputAssembly $exe -OutputType ConsoleApplication
$env:PATH = $env:FF_TEST_DIR + ';' + $env:PATH
function Get-Command { param($Name) if ($Name -eq 'py') { return @{ Source = $exe } } return $null }
function Test-Path { return $false }
''' + function + r'''
$found = Find-SupportedPython
if ($found) { throw 'Unexpected interpreter found' }
Write-Output 'FALLBACK_REACHED'
''', encoding='utf-8-sig')
    env = dict(os.environ, FF_TEST_DIR=str(tmp_path))
    result = subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(script)],
                            capture_output=True, env=env, timeout=30)
    assert result.returncode == 0, result.stderr.decode(errors='replace')
    assert b'FALLBACK_REACHED' in result.stdout


def test_gui_powershell_uses_bom_and_chinese_status():
    root = Path(__file__).resolve().parents[1]
    content = (root / 'launch-gui.ps1').read_bytes()
    assert content.startswith(b'\xef\xbb\xbf')
    text = content.decode('utf-8-sig')
    assert '正在准备创作空间' in text
    assert '启动未完成' in text


@pytest.mark.skipif(os.name != 'nt', reason='Windows batch launch behavior')
def test_batch_starts_launcher_from_unicode_and_apostrophe_path(tmp_path):
    import shutil
    import time
    root = Path(__file__).resolve().parents[1]
    folder = tmp_path / "用户 O'Brien"
    folder.mkdir()
    shutil.copy2(root / '启动.bat', folder / '启动.bat')
    (folder / 'launch-gui.ps1').write_text(
        "[IO.File]::WriteAllText($env:FF_TEST_MARKER, 'started')", encoding='utf-8-sig')
    marker = tmp_path / 'marker.txt'
    env = dict(os.environ, FF_TEST_MARKER=str(marker))
    result = subprocess.run(['cmd', '/d', '/c', 'call', str(folder / '启动.bat')],
                            env=env, capture_output=True, timeout=10)
    assert result.returncode == 0
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline and not marker.exists():
        time.sleep(.1)
    assert marker.read_text() == 'started'


def test_start_window_does_not_wait_for_network_update():
    root = Path(__file__).resolve().parents[1]
    gui = (root / 'launch-gui.ps1').read_text(encoding='utf-8-sig')
    start = (root / 'start.ps1').read_text(encoding='utf-8-sig')
    assert '--auto-update' not in gui
    assert '$window.Add_ContentRendered' in gui
    assert '--quiet --no-update' in start
