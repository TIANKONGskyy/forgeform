# -*- coding: utf-8 -*-
"""部署体检 CLI（2026-11-30）。

用法（在安装目录或仓库里都行）：
    python tools/deploy_check.py            # 人看的摘要
    python tools/deploy_check.py --json     # 机器读（配合监控/脚本）

退出码：0=都正常，1=有问题（缺模型 / ComfyUI 没起 / 磁盘不足）。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend import health  # noqa: E402


def main() -> int:
    snap = health.snapshot()
    if "--json" in sys.argv:
        print(json.dumps(snap, ensure_ascii=False, indent=2))
        return 0 if snap["ok"] else 1

    gpu = snap.get("gpu") or {}
    print(f"\n铸想 ForgeForm · 部署体检  (v{snap['version']})\n")
    print(f"  安装目录   {snap['root']}")
    print(f"  GPU        {gpu.get('name', '未检测到')} {gpu.get('vram_used','')} / {gpu.get('vram_total','')}")
    d = snap.get("disk") or {}
    print(f"  磁盘       {d.get('free_gb','?')} GB 可用 / {d.get('total_gb','?')} GB")
    comfy = snap.get("comfy") or {}
    print(f"  ComfyUI    {'在线' if comfy.get('up') else '离线'}  {comfy.get('url','')}")

    for kind, label in (("image", "出图模型"), ("3d", "3D 权重")):
        node = (snap.get("models") or {}).get(kind) or {}
        keys = ", ".join(node.get("keys") or []) or "无"
        print(f"  {label:<9} {node.get('installed', 0)}/{node.get('total', 0)} 已装  [{keys}]")

    problems = snap.get("problems") or []
    if problems:
        print("\n  需要处理：")
        for p in problems:
            print(f"   ✗ {p}")
        print("\n  退出码 1")
        return 1

    print("\n  一切正常 ✓")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
