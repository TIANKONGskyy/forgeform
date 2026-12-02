# -*- coding: utf-8 -*-
"""铸想桌面窗口启动器（2026-11-29）。

用户要求："做成一个 app，不要用网页打开"。

做法：起本地服务 → 用**独立窗口**显示界面，而不是浏览器标签页。
桌面窗口使用 pywebview（Windows 上使用 WebView2 内核），不打开浏览器标签页。

用法：
    python desktop.py            # 端口 7860，自动找空闲
    python desktop.py --port 7870
"""
from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def _port_free(port: int) -> bool:
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def _wait_ready(port: int, timeout: float = 120) -> bool:
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=3)
            return True
        except Exception:
            time.sleep(1)
    return False


def _start_server(port: int) -> subprocess.Popen:
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    env["FOUNDRY_PORT"] = str(port)
    env["FOUNDRY_HOST"] = "127.0.0.1"
    log = ROOT / "logs"
    log.mkdir(exist_ok=True)
    with open(log / "desktop-server.log", "ab") as out:
        return subprocess.Popen([sys.executable, "-u", "app.py"], cwd=str(ROOT),
                                env=env, stdout=out, stderr=subprocess.STDOUT)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=int(os.environ.get("FOUNDRY_PORT", "7860")))
    ns = ap.parse_args()
    port = ns.port
    # Never assume that an arbitrary server occupying the port is ForgeForm.
    while port <= 65535 and not _port_free(port):
        port += 1
    if port > 65535:
        print("没有可用端口", flush=True)
        return 1
    proc = _start_server(port)
    try:
        if not _wait_ready(port):
            print("服务没起来，看 logs/desktop-server.log", flush=True)
            return 1
        return _open_window(port)
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def _open_window(port: int) -> int:
    url = f"http://127.0.0.1:{port}"
    try:
        if sys.platform == 'win32':
            try:
                import ctypes
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('ZYKT.ForgeForm.Studio')
            except (AttributeError, OSError):
                pass
        import webview  # pywebview
        webview.create_window("铸想 ForgeForm", url, width=1280, height=860,
                              min_size=(960, 640), text_select=True)
        icon = ROOT / 'docs' / 'assets' / 'icon.ico'
        webview.start(gui="edgechromium" if sys.platform == "win32" else None,
                      icon=str(icon) if icon.is_file() else None)
        return 0
    except Exception as e:
        print(f"桌面窗口不可用（{type(e).__name__}: {e}）", flush=True)
    print("无法打开桌面窗口。请安装 requirements-desktop.txt 和 Microsoft Edge WebView2 运行时。", flush=True)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
