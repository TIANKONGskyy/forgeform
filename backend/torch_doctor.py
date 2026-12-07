# -*- coding: utf-8 -*-
"""c10.dll / WinError 1114 自愈（2026-12-06）。

现场：装完 torch 后验证 `import torch` 报
    OSError: [WinError 1114] 动态链接库(DLL)初始化例程失败
    Error loading "...\\torch\\lib\\c10.dll" or one of its dependencies.
原因不止「torch 坏了」：VC++ 运行库缺失、PATH 上有另一份 torch/MKL 抢先加载、
装了 CPU 版 torch 也会这样。这里按**代价从低到高**逐个排除，每一步都写清楚。
"""
from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace


def _run(python: str, code: str, env: dict | None = None, timeout: int = 120, should_abort=None):
    e = dict(os.environ)
    e.pop("PYTHONPATH", None)
    e.update(env or {})
    if should_abort is None:
        return subprocess.run([python, "-c", code], capture_output=True, text=True,
                              errors="replace", timeout=timeout, env=e)
    proc = subprocess.Popen([python, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, errors="replace", env=e,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    deadline = time.monotonic() + timeout
    try:
        while True:
            if should_abort():
                raise RuntimeError('任务已取消，可重试续传')
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f'PyTorch 诊断超时（{timeout} 秒）')
            try:
                stdout, stderr = proc.communicate(timeout=min(.25, remaining))
                return SimpleNamespace(returncode=proc.returncode, stdout=stdout, stderr=stderr)
            except subprocess.TimeoutExpired:
                continue
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.communicate()


def _safe_run(python: str, code: str, env: dict | None = None, timeout: int = 120, should_abort=None):
    """Keep diagnostics usable when the interpreter is absent or hangs."""
    try:
        if should_abort is not None:
            return _run(python, code, env=env, timeout=timeout, should_abort=should_abort)
        return _run(python, code, env=env, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        if should_abort is not None and isinstance(exc, TimeoutError):
            raise
        return SimpleNamespace(returncode=-1, stdout='', stderr=f'{type(exc).__name__}: {exc}')


def diagnose(python: str, should_abort=None) -> dict:
    out = {"python": python, "version": "", "torch_dir": "", "has_c10": False,
           "vcruntime": False, "msvcp": False, "import_ok": False, "error": ""}
    run = lambda code: _safe_run(python, code, timeout=30, should_abort=should_abort) if should_abort is not None else _safe_run(python, code)
    r = run("import sys; print(sys.version.split()[0])")
    out["version"] = (r.stdout or "").strip()
    r = run("import importlib.util; s=importlib.util.find_spec('torch'); "
                          "print(next(iter(s.submodule_search_locations), '') if s and s.submodule_search_locations else '')")
    location = (r.stdout or "").strip()
    torch_dir = Path(location) if location else None
    if torch_dir and torch_dir.is_dir():
        out["torch_dir"] = str(torch_dir)
        out["has_c10"] = (torch_dir / "lib" / "c10.dll").is_file()
    system32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    out["vcruntime"] = (system32 / "vcruntime140.dll").is_file()
    out["msvcp"] = (system32 / "msvcp140.dll").is_file()
    r = run("import torch; print(torch.__version__)")
    out["import_ok"] = r.returncode == 0
    lines = (r.stderr or "").strip().splitlines()
    out["error"] = (lines[-1] if lines else f"进程退出码 {r.returncode}，无错误输出") if not out["import_ok"] else ""
    return out


def retry_clean_env(python: str, should_abort=None) -> bool:
    """① 干净环境再 import 一次：排除 PATH 上另一份 torch/MKL 抢先加载。"""
    clean = {"PATH": os.environ.get("SystemRoot", r"C:\Windows") + r"\System32",
             "PYTHONPATH": "", "PYTHONHOME": ""}
    r = _safe_run(python, "import torch; print(torch.__version__)", env=clean,
                  **({"timeout": 30, "should_abort": should_abort} if should_abort is not None else {}))
    return r.returncode == 0


def try_vcruntime_repair(log) -> bool:
    """Do not execute unverified installers found in writable directories/PATH."""
    log('未找到所需运行库时，请从微软官方下载并安装 VC++ x64 运行库后重试：'
        'https://aka.ms/vs/17/release/vc_redist.x64.exe')
    return False


def summary(info: dict) -> str:
    bits = [f"Python {info['version'] or '?'}"]
    bits.append("torch 目录存在" if info["torch_dir"] else "torch 未安装")
    bits.append("c10.dll 存在" if info["has_c10"] else "c10.dll 缺失")
    bits.append("已找到两个常见 VC++ DLL（不代表依赖完整）" if (info["vcruntime"] and info["msvcp"])
                else "未找到部分常见 VC++ DLL（vcruntime140/msvcp140）")
    return "；".join(bits)
