# -*- coding: utf-8 -*-
"""拆件 / 连接件 / 打印检查 / 3MF（命令行入口，与旧创作空间「能力工作台→⑥ 拆件」同一套代码）。

用法：
  python tools/part_split.py --mesh model.stl --parts 2 --axis z
  python tools/part_split.py --mesh model.glb --parts 3 --no-pins --out-root outputs/split --print-only
输出：outputs/split/<时间>_<名>_<n>p/（part_XX.stl、assembly.3mf、assembly.glb、split_report.json、README.txt、ZIP）。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend import part_split as ps  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="铸想拆件 / 双销 / 打印检查 / 3MF")
    ap.add_argument("--mesh", required=True, help="输入 .stl/.glb/.obj")
    ap.add_argument("--parts", type=int, default=2, choices=[2, 3], help="拆成几件（默认 2）")
    ap.add_argument("--axis", default="z", choices=["z", "x", "y"], help="切分方向（默认 z）")
    ap.add_argument("--no-pins", action="store_true", help="不加双销连接件")
    ap.add_argument("--clearance", type=float, default=0.4, help="销孔单边间隙 mm（默认 0.4）")
    ap.add_argument("--pin-diameter", type=float, default=0.0, help="销直径 mm（默认按截面自适应）")
    ap.add_argument("--min-wall", type=float, default=1.0, help="壁厚提示阈值 mm")
    ap.add_argument("--printer-limit", type=float, default=220.0, help="打印机单边上限 mm")
    ap.add_argument("--out-root", default="", help="输出根目录（默认 outputs/split）")
    ap.add_argument("--title", default="", help="作品名")
    ap.add_argument("--print-only", action="store_true", help="只做打印检查，不拆件")
    ap.add_argument("--json", action="store_true", help="输出完整 JSON")
    args = ap.parse_args(argv)

    if args.print_only:
        m = ps.load_mesh(args.mesh)
        chk = ps.print_check(m, min_wall=args.min_wall, printer_limit=args.printer_limit)
        print(json.dumps(chk, ensure_ascii=False, indent=2))
        return 0 if chk["ok"] else 2

    try:
        r = ps.split_mesh(
            args.mesh, out_root=(args.out_root or None), parts=args.parts, axis=args.axis,
            pins=not args.no_pins, clearance=args.clearance,
            pin_diameter=(args.pin_diameter if args.pin_diameter else None),
            min_wall=args.min_wall, printer_limit=args.printer_limit, title=args.title,
        )
    except ps.SplitError as exc:
        print(f"拆件失败：{exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
    else:
        print(f"拆件完成 · {r['title']} · {len(r['parts'])} 件 · 切面 {r['cut_positions_mm']} mm · {r['elapsed_s']}s")
        for p in r["parts"]:
            print(f"  {p['name']}: {p['faces']:,} 面 · {p['bed_extents_mm']} mm · 水密 {p['watertight']} · 壁厚 min {p['thickness'].get('min_mm')} mm")
        for c in r["connectors"]:
            print(f"  连接 {c['between']}: {c.get('pins', 0)} 销 · 防转 {c.get('anti_rotation')} · 间隙 {r['clearance_mm']} mm")
        for c in r["checks"]:
            print(f"  [{'PASS' if c['ok'] else 'WARN'}] {c['name']}: {c['detail']}")
        print(f"  可打印闸门: {'PASS' if r['printable'] else '有警告/未通过'}")
        print(f"  输出: {r['files']['dir']}")
        print(f"  ZIP : {r['files']['zip']}")
    return 0 if r["printable"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
