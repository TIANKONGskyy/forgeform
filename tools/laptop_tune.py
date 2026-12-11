# -*- coding: utf-8 -*-
"""笔记本一键调档：按显存/内存写 config，附带页面文件建议。

    python tools/laptop_tune.py            # 只打印
    python tools/laptop_tune.py --apply    # 写 config.json（先备份）
    python tools/laptop_tune.py --json
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _vram_gb() -> float:
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5)
        return round(float((out.stdout or "0").strip().splitlines()[0]) / 1024, 1)
    except Exception:
        return 0.0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="笔记本档位调优")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--vram", type=float, default=0)
    ns = ap.parse_args(argv)
    from backend import laptop_profile as lp

    vram = ns.vram or _vram_gb()
    mem = lp.memory_info()
    p = lp.profile(vram, mem.get("ram_gb", 0))
    out = {"vram_gb": vram, **mem, "profile": p}
    if ns.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        print(f"显存 {vram:.1f} GB · 内存 {mem['ram_gb']:.1f} GB · 提交上限 {mem['commit_limit_gb']:.1f} GB")
        print(f"档位：{p['name']}")
        print(f"  语言 {p['chat_model']} · 图片 {p['image_model']} · 建模 {p['mesh_model']}")
        print(f"  runtime: low_memory={p['low_memory']} / 图片上限 {p['max_image_dimension']} / 3D {p['max_3d_octree']}")
        print(f"  {p['note']}")
        if p["pagefile_gb"] and 0 < mem["commit_limit_gb"] < p["pagefile_gb"] * 1.5:
            print(f"  ! 提交上限只有 {mem['commit_limit_gb']:.1f} GB；建议页面文件 {p['pagefile_gb']} GB，"
                  "否则 3D 会自动降档/提交内存不足")

    if ns.apply:
        cfg_path = ROOT / "config.json"
        cfg = json.loads(cfg_path.read_text(encoding="utf-8-sig")) if cfg_path.is_file() else {}
        bak = cfg_path.with_suffix(".json.bak-profile")
        if cfg_path.is_file():
            shutil.copy2(cfg_path, bak)
        lp.apply_config(cfg, p)
        cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"已写入 {cfg_path}（备份 {bak.name}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
