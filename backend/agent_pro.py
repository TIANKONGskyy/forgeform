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
