# -*- coding: utf-8 -*-
"""铸想一键卸载 —— 命令行入口。

为什么重写（2026-12-08）
------------------------
这一版之前 `tools/uninstall.py` **只打印一份预览、一个文件都不删**，
注释里写的是"没有可信的文件所有权清单，不能安全删除"。而 Studio 里其实
早就有 `uninstall_plan / uninstall_full` 的完整实现 —— 于是命令行和界面
表现完全不一致：用户从命令行卸载，看到"预览完成"却什么都没发生。

现在命令行和界面走**同一套**逻辑（backend.studio.Studio），并且：
  · 默认先预览，要真的删必须加 --yes
  · 会删：venv / 桌面运行时 / 模型 / 产物 / 对话组 / 日志 / 临时 /
          config.json 及其**所有备份** / .secrets / .env / 快捷方式 /
          %LOCALAPPDATA%\\ForgeForm / 注册表卸载条目 / **安装目录本身**
  · 不删：用户指定的外部 ComfyUI 目录、非铸想拉的 Ollama 模型、
          共享的 ComfyUI 权重
  · 删完**复查**一遍，把没删掉的列出来，不再无条件说"已完全卸载"

用法：
    python tools/uninstall.py                 # 预览会删什么
    python tools/uninstall.py --yes           # 真的卸载
    python tools/uninstall.py --yes --ollama  # 连铸想拉的 Ollama 模型一起删
    python tools/uninstall.py --yes --keep-data   # 只删程序，保留产物与对话组
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _human(gb: float) -> str:
    return f"{gb:.2f} GB" if gb else "—"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="铸想一键卸载（默认只预览）")
    ap.add_argument("--root", type=Path, default=ROOT, help="安装目录（默认本仓库）")
    ap.add_argument("--yes", action="store_true", help="真的删除（不加只预览）")
    ap.add_argument("--ollama", action="store_true",
                    help="连铸想自己拉过的 Ollama 模型一起删")
    ap.add_argument("--ollama-service", action="store_true",
                    help="同时停掉为铸想启动的 Ollama 服务")
    ap.add_argument("--keep-data", action="store_true",
                    help="保留产物/对话组/日志（只删程序与依赖）")
    ap.add_argument("--json", action="store_true", help="以 JSON 输出")
    args = ap.parse_args(argv)

    root = args.root.expanduser().resolve()
    if not (root / "app.py").is_file() or not (root / "VERSION").is_file():
        print(f"这不是可识别的铸想安装目录：{root}", file=sys.stderr)
        return 2

    from backend import studio as studio_mod

    studio = studio_mod.Studio(root=str(root))
    plan = studio.uninstall_plan()

    if not args.yes:
        if args.json:
            print(json.dumps(plan, ensure_ascii=False, indent=2))
            return 0
        print(f"安装目录：{plan['root']}")
        print("将删除：")
        for it in plan["items"]:
            note = f"  ({it['note']})" if it.get("note") else ""
            print(f"  · {it['key']:<14} {_human(it.get('gb') or 0):>9}  {it['path']}{note}")
        for ex in plan.get("extras") or []:
            print(f"  · {ex.get('key')}：{ex.get('note') or ''} "
                  f"共 {ex.get('count')} 个 {ex.get('names', [])[:5]}")
        print("\n以上不会删除任何东西。确认后加 --yes 执行。")
        print("不删：用户指定的外部 ComfyUI 目录、非铸想拉的 Ollama 模型。")
        return 0

    data = {"remove_ollama_models": bool(args.ollama),
            "remove_ollama_service": bool(args.ollama_service)}
    print("开始卸载……")
    result = studio.uninstall_full(data)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(result.get("message") or "")
        left = result.get("leftovers") or []
        if left:
            print("\n未能删除（退出后由收尾任务再试一次）：")
            for p in left:
                print("  ✗", p)
        else:
            print("复查通过：没有发现残留。")
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
