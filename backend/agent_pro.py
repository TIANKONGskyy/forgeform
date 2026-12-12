# -*- coding: utf-8 -*-
"""ZYKT Agent Pro 的稳定入口封装。

只暴露只读/检查命令；setup/update 的真安装必须由用户显式确认，不在 UI 里自动跑。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "tools" / "forgeform_agent.py"
DOWNLOAD_URL = "https://zykt.space/downloads/ZYKT-Agent-Pro-Setup-2.0.9.exe"


def installed() -> dict:
    """本机是否已有 Agent Pro（安装版或打包目录）。"""
    import os
    base = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Programs" / "ZYKT Agent Pro"
    for root in (base, Path("D:/myagent/windows_pro/installer_stage/ZYKT Agent Pro")):
        if not root.is_dir():
            continue
        direct = [p for p in root.glob("*/ZYKT Agent Pro.exe")
                  if "backup-" not in str(p.parent).lower()]
        direct += [p for p in [root / "ZYKT Agent Pro.exe"] if p.is_file()]
        exe = sorted(direct, key=lambda p: p.stat().st_mtime, reverse=True)[0] if direct else None
        if exe:
            ver = ""
            for vf in (exe.parent / "version.txt", root / "version.txt"):
                if vf.is_file():
                    try:
                        ver = vf.read_text(encoding="utf-8", errors="replace").strip()
                        break
                    except OSError:
                        pass
            return {"installed": True, "path": str(exe), "version": ver}
    return {"installed": False, "path": "", "version": ""}



def run(command: str, timeout: int = 120) -> dict:
    command = str(command or "").strip()
    if command not in ("status", "doctor", "update", "verify"):
        return {"ok": False, "error": f"不支持的命令：{command}"}
    if not TOOL.is_file():
        return {"ok": False, "error": f"缺少驱动入口：{TOOL}"}
    try:
        proc = subprocess.run(
            [sys.executable, str(TOOL), command],
            cwd=str(ROOT), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout,
        )
        text = (proc.stdout or "").strip()
        try:
            data = json.loads(text)
        except Exception:
            data = {"ok": proc.returncode == 0, "stdout": text[-4000:],
                    "stderr": (proc.stderr or "")[-2000:]}
        if proc.returncode != 0:
            data.setdefault("ok", False)
            data.setdefault("stderr", (proc.stderr or "")[-2000:])
        data.setdefault("command", command)
        return data
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"{command} 超时（{timeout}s）", "command": command}
    except Exception as exc:                                  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "command": command}
