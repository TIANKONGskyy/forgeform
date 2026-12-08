# -*- coding: utf-8 -*-
"""铸想本地驱动 Agent 的命令层（2026-12-08）。

Agent（本机或 ZYKT Agent Pro）通过同一个入口驱动铸想的**安装 / 修改 / 使用**：

  doctor    环境体检（tools/doctor.py --json + capability_doctor）
  setup     一键装齐（默认只出计划；--confirm 才真装）
  update    检查更新（默认只检查；--auto --confirm 才更新）
  repair    自愈（backend.repair）
  verify    产品守卫（tools/verify.py --fast）
  launch    启动创作空间并等端口
  status    端口 / 版本 / 会话
  config    读 / 改 config.json（自动备份，密钥只读不回显）

所有命令返回**一个 JSON 对象**（stdout），过程日志走 stderr，方便 Agent 解析。
只允许这里定义的固定命令，不接受任意 shell。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = ROOT / ".venv" / "Scripts" / "python.exe"
if not PY.is_file():
    PY = Path(sys.executable)


def _env() -> dict:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONPATH"] = ""
    env.pop("PYTHONHOME", None)
    return env


def run(argv: list[str], timeout: int = 300) -> dict:
    started = time.time()
    try:
        proc = subprocess.run([str(PY)] + argv, cwd=str(ROOT), env=_env(),
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=timeout)
        out, err, code = proc.stdout or "", proc.stderr or "", proc.returncode
    except subprocess.TimeoutExpired as exc:
        out = (exc.stdout or "") if isinstance(exc.stdout, str) else ""
        err = (exc.stderr or "") if isinstance(exc.stderr, str) else ""
        code = 124
    return {"ok": code == 0, "code": code,
            "seconds": round(time.time() - started, 1),
            "stdout": out[-20000:], "stdout_tail": out[-6000:], "stderr_tail": err[-3000:]}


def _payload(text: str):
    """Largest decodable JSON value in mixed log output (array or object)."""
    decoder = json.JSONDecoder()
    best, best_size = None, -1
    for i, ch in enumerate(text):
        if ch not in "[{":
            continue
        try:
            obj, _ = decoder.raw_decode(text[i:])
        except ValueError:
            continue
        size = len(json.dumps(obj, ensure_ascii=False))
        if size > best_size:
            best, best_size = obj, size
    return best


def _last_json(text: str):
    depth, start = 0, -1
    for i, ch in enumerate(text):
        if ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}" and depth:
            depth -= 1
            if depth == 0 and start >= 0:
                try:
                    return json.loads(text[start:i + 1])
                except ValueError:
                    start = -1
    return None


def _port_open(port: int, timeout: float = 1.5) -> bool:
    import socket
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


def _version() -> str:
    try:
        text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8", errors="replace")
        m = re.search(r"##\s+v(\d+\.\d+\.\d+)", text)
        return m.group(1) if m else ""
    except OSError:
        return ""


def doctor() -> dict:
    env = run(["tools/doctor.py", "--json"], timeout=180)
    data = _payload(env["stdout"])
    cap = run(["tools/capability_doctor.py"], timeout=180)
    caps = [line.strip() for line in cap["stdout_tail"].splitlines()
            if line.strip().startswith(("✓", "◐", "✗"))]
    if isinstance(data, list):
        failed = [item for item in data if not item.get("ok")]
        return {"ok": env["ok"], "seconds": env["seconds"], "check_count": len(data),
                "failed": failed[:8], "capabilities": caps[:8],
                "capability_tail": cap["stdout_tail"][-1200:]}
    return {"ok": False, "error": "doctor JSON 未解析", "stdout": env["stdout_tail"][-1500:]}


def setup(dry_run: bool = True, plan: str = "", llm: str = "", verify: bool = False,
          force: bool = False, confirm: bool = False) -> dict:
    if not dry_run and not confirm:
        return {"ok": False, "error": "真实安装需要 confirm=true（先跑 dry_run 看计划）"}
    argv = ["tools/auto_setup.py", "--dry-run" if dry_run else "--force"]
    if plan:
        argv += ["--plan", plan]
    if llm:
        argv += ["--llm", llm]
    if verify:
        argv += ["--verify"]
    if force and dry_run:
        argv += ["--force"]
    res = run(argv, timeout=180 if dry_run else 3600)
    res["dry_run"] = dry_run
    return res


def update(check_only: bool = True, auto: bool = False, confirm: bool = False) -> dict:
    if auto and not confirm:
        return {"ok": False, "error": "自动更新需要 confirm=true"}
    if check_only or not auto:
        res = run(["tools/bootstrap.py", "--check-only"], timeout=120)
        res.update(_payload(res["stdout"]) or {})
        return res
    res = run(["tools/bootstrap.py", "--auto-update"], timeout=1800)
    res["updated"] = res["ok"]
    return res


def repair() -> dict:
    code = ("from backend import repair; import json; "
            "print(json.dumps({'ok': True, 'log': repair.run_auto_repair()}, ensure_ascii=False))")
    res = run(["-c", code], timeout=300)
    data = _last_json(res["stdout_tail"])
    if data:
        res.update(data)
        res["ok"] = bool(data.get("ok"))
    return res


def verify(fast: bool = True) -> dict:
    argv = ["tools/verify.py"] + (["--fast"] if fast else [])
    res = run(argv, timeout=900 if fast else 1800)
    m = re.search(r"(\d+)\s*/\s*(\d+)", res["stdout_tail"] or "")
    if m:
        res["passed"], res["total"] = int(m.group(1)), int(m.group(2))
    return res


def launch(wait: bool = True) -> dict:
    if _port_open(7860):
        return {"ok": True, "already": True, "url": "http://127.0.0.1:7860/"}
    bat = ROOT / "启动铸想.bat"
    if not bat.is_file():
        return {"ok": False, "error": "缺少 启动铸想.bat"}
    flags = 0
    if os.name == "nt":
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen(["cmd", "/c", str(bat)], cwd=str(ROOT), env=_env(),
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=flags)
    if not wait:
        return {"ok": True, "started": True, "url": "http://127.0.0.1:7860/"}
    deadline = time.time() + 120
    while time.time() < deadline:
        if _port_open(7860):
            return {"ok": True, "started": True, "url": "http://127.0.0.1:7860/",
                    "seconds": round(120 - (deadline - time.time()), 1)}
        time.sleep(2)
    return {"ok": False, "started": True, "error": "启动后 120 秒内 7860 未监听",
            "url": "http://127.0.0.1:7860/"}


def _config_path() -> Path:
    return ROOT / "config.json"


def _redact(key: str, value):
    if re.search(r"(key|token|secret|password)", key or "", re.I):
        return "***"
    return value


def config_get(key: str = "") -> dict:
    try:
        data = json.loads(_config_path().read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {"ok": False, "error": str(exc)[:300]}
    if not key:
        return {"ok": True, "keys": sorted(data.keys())}
    cur = data
    for part in key.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return {"ok": False, "error": "key not found: " + key}
    return {"ok": True, "key": key, "value": _redact(key, cur)}


def config_set(key: str, value: str) -> dict:
    if not key or "." not in key:
        return {"ok": False, "error": "key 必须是 a.b 形式"}
    if re.search(r"(key|token|secret|password)", key, re.I):
        return {"ok": False, "error": "拒绝通过 Agent 写密钥字段"}
    path = _config_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {"ok": False, "error": str(exc)[:300]}
    try:
        parsed = json.loads(value)
    except ValueError:
        parsed = value
    cur = data
    parts = key.split(".")
    for part in parts[:-1]:
        cur = cur.setdefault(part, {})
        if not isinstance(cur, dict):
            return {"ok": False, "error": "路径不是对象: " + part}
    old = cur.get(parts[-1], "<unset>")
    cur[parts[-1]] = parsed
    backup = path.with_name("config.json.bak-agent-" + time.strftime("%Y%m%d-%H%M%S"))
    try:
        shutil.copy2(path, backup)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as exc:
        return {"ok": False, "error": str(exc)[:300]}
    return {"ok": True, "key": key, "old": _redact(key, old), "new": _redact(key, parsed),
            "backup": str(backup)}


def status() -> dict:
    return {"ok": True, "root": str(ROOT), "version": _version(),
            "app_7860": _port_open(7860), "studio_7861": _port_open(7861),
            "python": str(PY), "venv": (ROOT / ".venv").is_dir(),
            "agent_token": (ROOT / "runtime" / "agent-token.txt").is_file()}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="铸想本地驱动 Agent（安装 / 修改 / 使用）")
    ap.add_argument("--json", action="store_true", default=True)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("doctor")
    sub.add_parser("status")
    s = sub.add_parser("setup")
    s.add_argument("--dry-run", action="store_true", default=True)
    s.add_argument("--confirm", action="store_true")
    s.add_argument("--plan", default="")
    s.add_argument("--llm", default="")
    s.add_argument("--verify", action="store_true")
    s.add_argument("--force", action="store_true")
    u = sub.add_parser("update")
    u.add_argument("--check", action="store_true", default=True)
    u.add_argument("--auto", action="store_true")
    u.add_argument("--confirm", action="store_true")
    sub.add_parser("repair")
    v = sub.add_parser("verify")
    v.add_argument("--fast", action="store_true", default=True)
    v.add_argument("--full", action="store_true")
    l = sub.add_parser("launch")
    l.add_argument("--no-wait", action="store_true")
    c = sub.add_parser("config")
    c.add_argument("action", choices=["get", "set", "keys"])
    c.add_argument("key", nargs="?", default="")
    c.add_argument("value", nargs="?", default="")
    ns = ap.parse_args(argv)

    if ns.cmd == "doctor":
        out = doctor()
    elif ns.cmd == "status":
        out = status()
    elif ns.cmd == "setup":
        out = setup(dry_run=not ns.confirm, plan=ns.plan, llm=ns.llm,
                    verify=ns.verify, force=ns.force, confirm=ns.confirm)
    elif ns.cmd == "update":
        out = update(check_only=not ns.auto, auto=ns.auto, confirm=ns.confirm)
    elif ns.cmd == "repair":
        out = repair()
    elif ns.cmd == "verify":
        out = verify(fast=not ns.full)
    elif ns.cmd == "launch":
        out = launch(wait=not ns.no_wait)
    elif ns.cmd == "config":
        if ns.action == "get":
            out = config_get(ns.key)
        elif ns.action == "keys":
            out = config_get("")
        else:
            out = config_set(ns.key, ns.value)
    else:
        out = {"ok": False, "error": "unknown command"}
    print(json.dumps(out, ensure_ascii=False))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
