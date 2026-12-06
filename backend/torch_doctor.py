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
import shutil
import subprocess
from pathlib import Path


def _run(python: str, code: str, env: dict | None = None, timeout: int = 120):
    e = dict(os.environ)
    e.pop("PYTHONPATH", None)
    e.update(env or {})
    return subprocess.run([python, "-c", code], capture_output=True, text=True,
                          errors="replace", timeout=timeout, env=e)


def diagnose(python: str) -> dict:
    out = {"python": python, "version": "", "torch_dir": "", "has_c10": False,
           "vcruntime": False, "msvcp": False, "import_ok": False, "error": ""}
    r = _run(python, "import sys; print(sys.version.split()[0])")
    out["version"] = (r.stdout or "").strip()
    r = _run(python, "import site,os; print(site.getsitepackages()[-1])")
    site = (r.stdout or "").strip()
    torch_dir = Path(site) / "torch" if site else None
    if torch_dir and torch_dir.is_dir():
        out["torch_dir"] = str(torch_dir)
        out["has_c10"] = (torch_dir / "lib" / "c10.dll").is_file()
    system32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    out["vcruntime"] = (system32 / "vcruntime140.dll").is_file()
    out["msvcp"] = (system32 / "msvcp140.dll").is_file()
    r = _run(python, "import torch; print(torch.__version__)")
    out["import_ok"] = r.returncode == 0
    out["error"] = (r.stderr or "").strip().splitlines()[-1] if not out["import_ok"] else ""
    return out


def retry_clean_env(python: str) -> bool:
    """① 干净环境再 import 一次：排除 PATH 上另一份 torch/MKL 抢先加载。"""
    clean = {"PATH": os.environ.get("SystemRoot", r"C:\Windows") + r"\System32",
             "PYTHONPATH": "", "PYTHONHOME": ""}
    r = _run(python, "import torch; print(torch.__version__)", env=clean)
    return r.returncode == 0


def try_vcruntime_repair(log) -> bool:
    """② 缺 VC++ 运行库时尝试补装（先找本机已有安装包，再试 winget）。"""
    for name in ("vc_redist.x64.exe", "VC_redist.x64.exe"):
        for base in (Path(os.environ.get("TEMP", ".")), Path.cwd(), Path.cwd() / "runtime"):
            pkg = base / name
            if pkg.is_file():
                log(f"发现本机 VC++ 运行库安装包：{pkg}，静默安装…")
                try:
                    subprocess.run([str(pkg), "/install", "/quiet", "/norestart"], timeout=600)
                    return True
                except (OSError, subprocess.SubprocessError):
                    continue
    if shutil.which("winget"):
        log("尝试用 winget 安装 Microsoft.VCRedist.2015+.x64 …")
        try:
            r = subprocess.run(["winget", "install", "-e", "--id", "Microsoft.VCRedist.2015+.x64",
                                "--accept-source-agreements", "--accept-package-agreements",
                                "--silent"], capture_output=True, text=True, errors="replace", timeout=900)
            return r.returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False
    return False


def summary(info: dict) -> str:
    bits = [f"Python {info['version'] or '?'}"]
    bits.append("torch 目录存在" if info["torch_dir"] else "torch 未安装")
    bits.append("c10.dll 存在" if info["has_c10"] else "c10.dll 缺失")
    bits.append("VC++ 运行库齐" if (info["vcruntime"] and info["msvcp"])
                else "VC++ 运行库缺失（vcruntime140/msvcp140）")
    return "；".join(bits)
