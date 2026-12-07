# -*- coding: utf-8 -*-
"""卸载收尾：等铸想的所有进程退出后，把安装目录彻底删掉（2026-12-07）。

单独成文件、不依赖 backend 包里的其它东西：它会在安装目录被删的过程中运行。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time


def _pids_using(root: str) -> int:
    try:
        cmd = ("Get-CimInstance Win32_Process -Filter \"Name='python.exe' or Name='pythonw.exe'\" | "
               "Where-Object { $_.CommandLine -like '*" + root.replace('\\', '\\\\') + "*' } | "
               "Measure-Object | Select-Object -ExpandProperty Count")
        out = subprocess.run(["powershell", "-NoProfile", "-Command", cmd],
                             capture_output=True, text=True, errors="replace", timeout=20)
        return int((out.stdout or "0").strip() or 0)
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0


def main(root: str, pid: int) -> int:
    deadline = time.time() + 180
    while time.time() < deadline:
        try:
            os.kill(pid, 0)
        except OSError:
            break
        time.sleep(0.5)
    for _ in range(60):
        if _pids_using(root) == 0:
            break
        time.sleep(1.0)
    for _ in range(30):
        shutil.rmtree(root, ignore_errors=True)
        if not os.path.exists(root):
            return 0
        time.sleep(1.0)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1], int(sys.argv[2])))
