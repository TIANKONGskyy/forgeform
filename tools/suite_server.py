# -*- coding: utf-8 -*-
"""铸想 ForgeForm · P0-A 创作套件启动入口。

用法：
  python tools/suite_server.py            # 127.0.0.1:7870
  python tools/suite_server.py --port 7870
浏览器打开 http://127.0.0.1:7870/ ，或从铸想 http://127.0.0.1:7860/suite 进入。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.suite.server import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
