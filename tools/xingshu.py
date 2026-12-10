# -*- coding: utf-8 -*-
"""星枢 CLI：能力 / 档位 / 显存档本。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="星枢运行时")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_cap = sub.add_parser("capabilities", help="语言/图片/建模能力")
    p_cap.add_argument("--json", action="store_true")
    p_tier = sub.add_parser("tier", help="按显存给出档位")
    p_tier.add_argument("--vram", type=float, default=0)
    p_tier.add_argument("--all", action="store_true")
    sub.add_parser("models", help="列出单个模型")
    p_dl = sub.add_parser("download", help="下载单个模型")
    p_dl.add_argument("kind", choices=("llm", "image", "3d"))
    p_dl.add_argument("key")
    p_del = sub.add_parser("delete", help="删除单个模型")
    p_del.add_argument("kind", choices=("llm", "image", "3d"))
    p_del.add_argument("key")
    sub.add_parser("vram", help="显存档本")
    ns = ap.parse_args(argv)

    if ns.cmd == "capabilities":
        from backend.xingshu.capabilities import collect
        d = collect(force=True)
        print(json.dumps(d, ensure_ascii=False, indent=2) if ns.json else _render(d))
    elif ns.cmd == "tier":
        from backend.xingshu.catalog import tier_for
        values = (6, 8, 10, 12, 14, 16, 24) if ns.all else (ns.vram,)
        for v in values:
            t = tier_for(v)
            print(f"{v} GB → {t['name']}：语言 {t['llm']} · 图片 {t['image']} · 建模 {t['mesh']}")
            print(f"          预算：{t['llm_gb']} / {t['image_gb']} / {t['mesh_gb']} GB")
    elif ns.cmd == "models":
        from backend import model_manager as mm
        for r in mm.list_models():
            print(f"{'✓' if r['installed'] else '·'} {r['kind']}/{r['key']}  "
                  f"{r['name']}  {r['size_gb']:.1f} GB")
    elif ns.cmd == "download":
        from backend import model_manager as mm
        r = mm.download_model(ns.kind, ns.key)
        print("完成" if r.get("ok") else "失败：" + (r.get("tail") or "")[-200:])
    elif ns.cmd == "delete":
        from backend import model_manager as mm
        r = mm.delete(ns.kind, ns.key)
        print(f"已删除，释放 {r.get('freed_gb')} GB" if r.get("ok")
              else "删除失败：" + str(r.get("error")))
    elif ns.cmd == "vram":
        from backend.xingshu.vram import snapshot
        print(json.dumps(snapshot(), ensure_ascii=False, indent=2))
    return 0


def _render(d: dict) -> str:
    lines = [f"星枢 · {d['tier']['name']}"]
    for k, label in (("chat", "言"), ("image", "图"), ("mesh", "形")):
        a = d["abilities"][k]
        lines.append(f"{label}：{'就绪' if a['ready'] else '未就绪'} — {a['how']}")
    v = d["vram"]
    lines.append(f"显存账本：已用 {v['used_gb']} / {v['budget_gb']} GB，剩 {v['free_gb']} GB")
    return "\n".join(lines)


if __name__ == "__main__":
    raise SystemExit(main())
