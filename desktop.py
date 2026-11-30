# -*- coding: utf-8 -*-
"""铸想桌面窗口启动器（2026-11-29）。

用户要求："做成一个 app，不要用网页打开"。

做法：起本地服务 → 用**独立窗口**显示界面，而不是浏览器标签页。
优先级：
  1. pywebview（WebView2 内核，真正的桌面窗口，无地址栏）
  2. Edge / Chrome 的 `--app=` 模式（也是独立窗口，只是外壳是浏览器）
  3. 都没有 → 退回默认浏览器（并提示）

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
import threading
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
    env.setdefault("FOUNDRY_PORT", str(port))
    env.setdefault("FOUNDRY_HOST", "127.0.0.1")
    log = ROOT / "logs"
    log.mkdir(exist_ok=True)
    out = open(log / "desktop-server.log", "ab")
    return subprocess.Popen([sys.executable, "-u", "app.py"], cwd=str(ROOT),
                            env=env, stdout=out, stderr=subprocess.STDOUT)


def _edge_path() -> str:
    for p in (
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ):
        if Path(p).is_file():
            return p
    return ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=int(os.environ.get("FOUNDRY_PORT", "7860")))
    ns = ap.parse_args()
    port = ns.port
    if not _port_free(port):
        # 已有实例在跑 → 直接开窗口
        if _wait_ready(port, timeout=5):
            return _open_window(port)
        port += 1
    proc = _start_server(port)
    if not _wait_ready(port):
        print("服务没起来，看 logs/desktop-server.log", flush=True)
        return 1
    code = _open_window(port)
    # 窗口是 pywebview 时会阻塞在这里；Edge 模式则立刻返回，让服务继续跑
    if code == 0:
        try:
            proc.wait()
        except KeyboardInterrupt:
            proc.terminate()
    return code


def _open_window(port: int) -> int:
    url = f"http://127.0.0.1:{port}"
    try:
        import webview  # pywebview
        webview.create_window("铸想 ForgeForm", url, width=1280, height=860,
                              min_size=(960, 640), text_select=True)
        webview.start()
        return 0
    except Exception as e:
        print(f"pywebview 不可用（{type(e).__name__}: {e}），改用 Edge 应用窗口", flush=True)
    edge = _edge_path()
    if edge:
        # 关键：独立 --user-data-dir，否则 Edge 会把 --app 并进已有窗口变成标签页
        profile = Path(os.environ.get("LOCALAPPDATA", str(ROOT))) / "ForgeForm" / "edge-app"
        profile.mkdir(parents=True, exist_ok=True)
        subprocess.Popen([edge, f"--app={url}", "--window-size=1280,880",
                          f"--user-data-dir={profile}",
                          "--no-first-run", "--no-default-browser-check"],
                         close_fds=True)
        return 0
    import webbrowser
    webbrowser.open(url)
    print("已用默认浏览器打开（想要独立窗口请装 pywebview 或 Edge）", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
