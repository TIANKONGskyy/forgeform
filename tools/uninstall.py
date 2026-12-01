# -*- coding: utf-8 -*-
"""Preview what an uninstall would need to consider, without deleting files.

Current installations have no trusted ownership manifest. Consequently even
source-looking files may contain user changes and no deletion is offered here.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
USER_DATA = {"config.json", "config.json.bak", ".secrets", ".env", ".venv", ".desktop-venv",
             "models", "outputs", "projects", "logs", "temp", "runtime", "work", ".git"}


def preview(root: Path) -> dict:
    root = Path(root).expanduser().resolve(strict=True)
    if not root.is_dir() or not (root / "app.py").is_file() or not (root / "VERSION").is_file():
        raise ValueError("指定目录不是可识别的铸想安装目录")
    preserved, unverified = [], []
    for item in sorted(root.iterdir(), key=lambda p: p.name.lower()):
        # Do not resolve or traverse children: they could be links to data outside.
        record = {"name": item.name, "link": item.is_symlink()}
        (preserved if item.name in USER_DATA else unverified).append(record)
    return {"root": str(root), "mode": "preview_only", "preserved": preserved,
            "unverified": unverified,
            "reason": "现有安装没有可信的文件所有权清单，不能安全区分程序文件和用户修改；未删除任何内容。",
            "external": "外部模型、ComfyUI 和其他共享依赖不属于本预览的删除范围。"}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="预览铸想卸载范围，不删除文件")
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        result = preview(args.root)
    except (OSError, ValueError) as exc:
        print(f"无法预览：{exc}")
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"安装目录：{result['root']}")
        print(f"用户数据与本地环境：{len(result['preserved'])} 项")
        print(f"所有权待核实：{len(result['unverified'])} 项")
        print(result["reason"])
        print(result["external"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
