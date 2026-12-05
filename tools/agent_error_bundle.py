# -*- coding: utf-8 -*-
"""打包 Agent 现场：操作日志尾 + 状态快照 + 版本信息（2026-12-05 M4）。

用法：
    python tools/agent_error_bundle.py                 # 生成 D:\\tmp\\forgeform-agent-bundle-<ts>.zip
    python tools/agent_error_bundle.py --push          # 生成后用 relay 上传给另一端

另一台设备上的 Agent 失败时跑这个，对方拿到 zip 就能复现。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _state(url: str = "http://127.0.0.1:7860/agent/state") -> dict:
    try:
        with urllib.request.urlopen(url, timeout=5) as r:
            return json.loads(r.read().decode())
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}


def build(out_dir: Path | None = None) -> Path:
    out_dir = out_dir or Path(tempfile.gettempdir())
    ts = time.strftime("%Y%m%d-%H%M%S")
    zip_path = out_dir / f"forgeform-agent-bundle-{ts}.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        version = (ROOT / "VERSION").read_text(encoding="utf-8").strip() if (ROOT / "VERSION").is_file() else ""
        z.writestr("version.txt", version + "\n")
        z.writestr("state.json", json.dumps(_state(), ensure_ascii=False, indent=2))
        ops = ROOT / "logs" / "agent-ops.jsonl"
        if ops.is_file():
            lines = ops.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-200:]
            z.writestr("agent-ops.tail.jsonl", "\n".join(lines) + "\n")
        tut = ROOT / "logs" / "agent-tutorial.jsonl"
        if tut.is_file():
            lines = tut.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-50:]
            z.writestr("agent-tutorial.tail.jsonl", "\n".join(lines) + "\n")
        for name in ("agent/tools.json",):
            p = ROOT / name
            if p.is_file():
                z.write(p, name)
    return zip_path


def push(zip_path: Path) -> None:
    relay = ROOT / "tools" / "relay.py"
    if not relay.is_file():
        print("没有 tools/relay.py，只生成不上传")
        return
    cmd = [sys.executable, str(relay), "upload", "--node", "server", str(zip_path)]
    print("run:", " ".join(cmd))
    subprocess.run(cmd, check=False)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--push", action="store_true", help="生成后用 relay 上传")
    ap.add_argument("--out", default="", help="输出目录")
    args = ap.parse_args(argv)
    zp = build(Path(args.out) if args.out else None)
    print(zp)
    if args.push:
        push(zp)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
