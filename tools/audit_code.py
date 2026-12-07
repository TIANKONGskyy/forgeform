# -*- coding: utf-8 -*-
"""代码体检：找出“可疑/可能该删”的代码，输出报告（2026-12-06）。

用法：
    python tools/audit_code.py            # 扫描 backend/ ui/ app.py tools/
    python tools/audit_code.py --write    # 同时写 reports/code-audit.md

检查项：
  1. 语法/导入错误（py_compile）
  2. 未使用的顶层函数（全仓没有任何引用）
  3. 未使用的 import
  4. 空实现（pass / ... / return None 的函数体）
  5. 标记（TODO/FIXME/XXX/HACK）
  6. 超大文件（>1500 行）与超长函数（>200 行）
  7. 重复定义（同名函数/类在多个模块重复）
"""
from __future__ import annotations

import argparse
import ast
import io
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGETS = ["app.py", "backend", "ui", "tools"]


def py_files() -> list[Path]:
    out = []
    for t in TARGETS:
        p = ROOT / t
        if p.is_file():
            out.append(p)
        elif p.is_dir():
            out.extend(p.rglob("*.py"))
    return [p for p in out if ".venv" not in p.parts and "node_modules" not in p.parts]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true", help="写 reports/code-audit.md")
    args = ap.parse_args(argv)

    files = py_files()
    problems: list[str] = []
    report: list[str] = [f"# 铸想代码体检（{len(files)} 个 .py）", ""]

    # 1) 语法
    for p in files:
        r = subprocess.run([sys.executable, "-m", "py_compile", str(p)],
                           capture_output=True, text=True, errors="replace")
        if r.returncode != 0:
            problems.append(f"[语法] {p.relative_to(ROOT)}: {r.stderr.strip().splitlines()[-1][:120]}")

    # 汇总源码，用于引用计数
    sources = {}
    for p in files:
        try:
            sources[p] = io.open(p, encoding="utf-8", errors="replace").read()
        except OSError:
            continue
    all_text = "\n".join(sources.values())

    defs: dict[str, list[str]] = {}
    for p, src in sources.items():
        try:
            tree = ast.parse(src)
        except SyntaxError:
            continue
        rel = str(p.relative_to(ROOT))
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = node.name
                if name.startswith("_"):
                    continue
                refs = len(re.findall(rf"\b{re.escape(name)}\b", all_text))
                body = node.body
                stmts = [n for n in body if not isinstance(n, ast.Expr) or not isinstance(getattr(n, "value", None), ast.Constant)]
                empty = len(stmts) <= 1 and (not stmts or isinstance(stmts[0], (ast.Pass, ast.Return)))
                # 2026-12-06：带装饰器的函数按"已注册"算引用。
                # @action("chat.new") 这类注册用的是**字符串 id**，函数名在代码里
                # 永远不会再出现 —— 原来一律算"无引用"，57 条里大半是这种误报。
                has_deco = bool(getattr(node, "decorator_list", []))
                if refs <= 1 and not has_deco:
                    defs.setdefault("unused", []).append(f"{rel}:{node.lineno} {name}")
                elif empty:
                    defs.setdefault("empty", []).append(f"{rel}:{node.lineno} {name}")
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and (getattr(node, "end_lineno", node.lineno) - node.lineno) > 200:
                    defs.setdefault("long_fn", []).append(f"{rel}:{node.lineno} {name} ({(node.end_lineno-node.lineno)} 行)")

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    base = a.asname or a.name.split(".")[0]
                    if len(re.findall(rf"\b{re.escape(base)}\b", src)) <= 1:
                        defs.setdefault("unused_import", []).append(f"{rel}:{node.lineno} {a.name}")
            elif isinstance(node, ast.ImportFrom):
                for a in node.names:
                    base = a.asname or a.name
                    if base != "*" and len(re.findall(rf"\b{re.escape(base)}\b", src)) <= 1:
                        defs.setdefault("unused_import", []).append(f"{rel}:{node.lineno} {base}")

    for key, label in (("unused", "顶层函数/类，全仓无引用"),
                       ("empty", "空实现（pass / 直接 return）"),
                       ("unused_import", "未使用的 import"),
                       ("long_fn", "超长函数（>200 行）")):
        rows = sorted(set(defs.get(key, [])))
        if rows:
            report += [f"## {label}（{len(rows)}）", ""] + [f"- {r}" for r in rows[:60]] + [""]

    marks = [(str(p.relative_to(ROOT)), len(re.findall(r"TODO|FIXME|XXX|HACK", s))) for p, s in sources.items()]
    marks = [(f, n) for f, n in marks if n]
    if marks:
        report += [f"## 标记 TODO/FIXME（{sum(n for _, n in marks)}）", ""] + [f"- {f}: {n}" for f, n in marks] + [""]

    big = [(str(p.relative_to(ROOT)), src.count("\n")) for p, src in sources.items() if src.count("\n") > 1500]
    if big:
        report += ["## 超大文件（>1500 行）", ""] + [f"- {f}: {n} 行" for f, n in big] + [""]

    if problems:
        report += ["## 语法错误", ""] + [f"- {x}" for x in problems] + [""]

    dup = Counter()
    for p, src in sources.items():
        try:
            tree = ast.parse(src)
        except SyntaxError:
            continue
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                dup[node.name] += 1
    repeated = [f"{name}: {n} 处" for name, n in dup.items() if n >= 3]
    if repeated:
        report += ["## 同名定义出现 ≥3 次（疑似复制粘贴）", ""] + [f"- {x}" for x in repeated[:30]] + [""]

    text = "\n".join(report)
    print(text[:6000])
    if args.write:
        out = ROOT / "reports" / "code-audit.md"
        out.parent.mkdir(exist_ok=True)
        out.write_text(text, encoding="utf-8")
        print(f"\n写入 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
