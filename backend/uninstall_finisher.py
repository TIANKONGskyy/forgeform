# -*- coding: utf-8 -*-
"""卸载收尾：杀掉本安装目录下的所有铸想进程，再彻底删目录（2026-12-07）。

用法：python uninstall_finisher.py <install_root> <studio_pid>
独立运行：不能 import backend 里的任何东西（目录正在被删）。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time

PS_KILL = r"""
$root = $env:FF_ROOT
# 2026-12-07 修「自噬」：原来只排除这个 powershell 自己的 PID，于是会杀掉
# 启动它的那个 python（收尾进程本身）—— 因为收尾进程的命令行里就带着安装路径
# （python <root>\backend\uninstall_finisher.py <root> ...）。实测 rc=-1、目录没删。
# 现在把「自己 + 父 python + 祖先进程链」全部排除，只杀真正占用本目录的进程。
$me      = $PID
$parent  = $env:FF_PARENT
$exclude = @($me)
if ($parent) { $exclude += [int]$parent }

# 把父进程的祖先进程也加进排除表（最多上溯 6 层），避免误杀调用链
$walk = [int]$parent
for ($i = 0; $i -lt 6 -and $walk -gt 0; $i++) {
    try {
        $pp = Get-CimInstance Win32_Process -Filter ("ProcessId=" + $walk) -ErrorAction Stop
        if (-not $pp) { break }
        $walk = [int]$pp.ParentProcessId
        if ($walk -gt 0) { $exclude += $walk }
    } catch { break }
}

Get-CimInstance Win32_Process -Filter "Name='python.exe' or Name='pythonw.exe' or Name='powershell.exe' or Name='cmd.exe' or Name='llama-server.exe' or Name='llama-cli.exe'" |
  Where-Object {
      $_.ProcessId -and
      ($exclude -notcontains [int]$_.ProcessId) -and
      $_.CommandLine -and
      ($_.CommandLine -like ('*' + $root + '*')) -and
      # 不杀正在删目录的「收尾脚本」这类一次性进程
      ($_.CommandLine -notlike '*uninstall_finisher*')
  } |
  ForEach-Object {
      try { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue } catch { }
  }
"""


def kill_tree(root: str) -> None:
    env = dict(os.environ, FF_ROOT=root, FF_PARENT=str(os.getpid()))
    try:
        subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                        "-Command", PS_KILL], env=env, capture_output=True,
                       text=True, errors="replace", timeout=120)
    except (OSError, subprocess.SubprocessError):
        pass


def _alive(pid: int) -> bool:
    """Windows 下 os.kill(pid, 0) 不保证：用 tasklist 判。"""
    if pid <= 0:
        return False
    try:
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                             capture_output=True, text=True, errors="replace", timeout=15)
        return str(pid) in (out.stdout or "")
    except (OSError, subprocess.SubprocessError):
        return False


def main(root: str, pid: int) -> int:
    # ★ 2026-12-08：先把工作目录挪出安装目录。Windows 不允许删除"某个进程的当前目录"，
    #   而收尾进程通常是从安装目录里被拉起来的 —— 不 chdir 的话目录只会被删成空壳，
    #   重试 30 次也删不掉（用户看到"卸载完成，但文件夹还在"）。
    try:
        os.chdir(tempfile.gettempdir())
    except OSError:
        pass
    # 1) 等开发那个 Studio 进程退出（最多 30 秒）
    deadline = time.time() + 30
    while time.time() < deadline and _alive(pid):
        time.sleep(0.5)
    # 2) 不管它还在不在，直接把本安装目录下的进程全杀掉
    for attempt in range(30):
        kill_tree(root)
        shutil.rmtree(root, ignore_errors=True)
        if not os.path.exists(root):
            return 0
        time.sleep(1.0)
    # last resort: rename then delete on next boot
    try:
        dead = root + ".deleted"
        if os.path.exists(dead):
            shutil.rmtree(dead, ignore_errors=True)
        os.rename(root, dead)
        shutil.rmtree(dead, ignore_errors=True)
    except OSError:
        pass
    return 0 if not os.path.exists(root) else 1


if __name__ == "__main__":
    _rc = 1
    try:
        _rc = main(sys.argv[1], int(sys.argv[2]))
    finally:
        # 别在 %TEMP% 里留一个 forgeform-uninstall-*.py（下次会被当成"残留"）
        try:
            os.remove(os.path.abspath(__file__))
        except OSError:
            pass
    raise SystemExit(_rc)
