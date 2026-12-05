# -*- coding: utf-8 -*-
"""打开铸想的**桌面窗口**（pywebview），而不是浏览器标签页（2026-12-06）。

用法：
    .desktop-venv\\Scripts\\pythonw.exe tools\\desktop_window.py            # 默认 7860
    .desktop-venv\\Scripts\\pythonw.exe tools\\desktop_window.py 7861

行为：
  · 窗口标题「铸想 ForgeForm」，自带图标（docs/assets/icon.ico）；
  · 只连一个**已经在运行**的创作空间，不负责启动后台服务；
  · 关闭窗口 = 只关这个窗口，不停后台服务（服务由 Studio/start.ps1 管）。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main(argv: list[str]) -> int:
    port = 7860
    for arg in argv[1:]:
        if arg.isdigit():
            port = int(arg)
            break
    url = f"http://127.0.0.1:{port}/"
    try:
        import webview
    except ImportError:
        print("缺少 pywebview：请先用 .desktop-venv 安装（pip install pywebview）", flush=True)
        return 2
    icon = ROOT / "docs" / "assets" / "icon.ico"
    webview.settings["ALLOW_DOWNLOADS"] = True
    window = webview.create_window(
        "铸想 ForgeForm",
        url,
        width=1440,
        height=960,
        min_size=(1100, 720),
        background_color="#0C1019",
    )
    window.events.shown += lambda: print(f"ForgeForm Desktop: {url}", flush=True)
    webview.start(gui="edgechromium", icon=str(icon) if icon.is_file() else None)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
