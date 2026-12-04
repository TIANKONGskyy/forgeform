# -*- coding: utf-8 -*-
"""铸想 ↔ 铸想：服务端与笔记本之间的双向信箱（zykt.space 中转）。

场景
----
笔记本上跑着铸想 + 一个 DeepSeek Harness。它采集运行数据（版本、健康检查、日志、
安装状态、显卡/磁盘），贴到 zykt.space 上的信箱；服务端（改代码的那一侧）读走、
修铸想、发版，再往信箱里投一条 release 通知；笔记本看到新版本就更新 + 装齐，
然后再采集一次 —— 一直往复。

为什么走 zykt.space 而不是局域网 / 反向隧道
------------------------------------------
* 两台机器不在同一个网段，且都没有公网 IP；
* zykt.space 已经有 Cloudflare 隧道，**只放行浏览器 UA**、单请求 ~100 秒上限，
  所以这里只做小 JSON + 附件两条通道，长轮询压到 20 秒。

工具（都在本文件）
------------------
    # 笔记本侧（采集 → 上传 → 发消息）
    python tools/relay.py report --node laptop

    # 笔记本侧（一条命令进循环：报告 → 等 release → 更新+装齐 → 再报告）
    python tools/relay.py loop --node laptop --interval 120

    # 服务端侧（看新消息、取附件、发版通知）
    python tools/relay.py inbox --node server --follow
    python tools/relay.py fetch --name report-....zip --out D:\\handoff
    python tools/relay.py release --version 3.43.2 --note "torch 镜像 + 安装器修复"

环境变量
--------
    RELAY_URL   默认 https://zykt.space
    RELAY_TOKEN 站点端 RELAY_TOKEN（D:\\ZYKT-studio\\data\\relay\\token.txt）
    RELAY_ROOM  默认 forgeform-loop

退出码：0 正常；2 需要人工（没配令牌 / 版本比线上还新 / 更新失败）。
"""
from __future__ import annotations

import argparse
import io
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# ★ 2026-12-04（笔记本 #36）：`python tools\relay.py` 时 sys.path[0] 是 tools\，
#   `from backend import ...` 直接 ModuleNotFoundError —— verify 静默交空结果。
#   report 不 import backend，所以只有 verify 挂，特别隐蔽。这里补上仓库根。
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
CONFIG = ROOT / "runtime" / "relay.json"


def _from_file() -> dict:
    """`runtime/relay.json` 兜底：{url, token, room}。

    笔记本上的 agent 每次调用都设环境变量容易漏（尤其是跨 PowerShell 进程），
    所以把地址和令牌放一个本地文件里，命令就只剩 `python tools/relay.py loop`。
    文件不入库（runtime/ 已在 .gitignore），权限靠本机账户隔离。
    """
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


_CFG = _from_file()
URL = (os.environ.get("RELAY_URL") or _CFG.get("url") or "https://zykt.space").rstrip("/")
ROOM = os.environ.get("RELAY_ROOM") or _CFG.get("room") or "forgeform-loop"
TOKEN = (os.environ.get("RELAY_TOKEN") or _CFG.get("token") or "").strip()
CURSOR = ROOT / "runtime" / "relay-cursor.json"
UA = "Mozilla/5.0 (ForgeForm-Relay; +https://zykt.space)"
TIMEOUT = 45


def say(msg: str = "") -> None:
    print(msg, flush=True)


def _headers(extra: dict | None = None) -> dict:
    h = {"User-Agent": UA, "x-relay-token": TOKEN}
    h.update(extra or {})
    return h


def _request(path: str, data: bytes | None = None, ctype: str = "application/json",
             method: str | None = None, raw: bool = False):
    url = f"{URL}{path}"
    req = urllib.request.Request(url, data=data, headers=_headers({"Content-Type": ctype}),
                                 method=method or ("POST" if data is not None else "GET"))
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        body = resp.read()
    if raw:
        return body
    return json.loads(body.decode("utf-8", "ignore") or "{}")


def _require_token() -> None:
    if TOKEN:
        return
    say("没配令牌。两种方式任选一种：")
    say(f'  1) 写文件 {CONFIG}：{{"url": "https://zykt.space", "room": "forgeform-loop", "token": "<令牌>"}}')
    say(r"  2) 环境变量：$env:RELAY_TOKEN = (Get-Content D:\ZYKT-studio\data\relay\token.txt -Raw).Trim()")
    raise SystemExit(2)


# ── 采集 ────────────────────────────────────────────────────────────
def _sh(argv: list[str], timeout: int = 8) -> str:
    try:
        p = subprocess.run(argv, capture_output=True, text=True, errors="replace", timeout=timeout,
                           encoding="utf-8")
        return (p.stdout or p.stderr or "").strip()
    except Exception:
        return ""


def _tail(path: Path, lines: int = 120) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace").splitlines()
        return "\n".join(text[-lines:])
    except OSError:
        return ""


def collect() -> dict:
    version = ""
    try:
        version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        pass
    gpu = _sh(["nvidia-smi", "--query-gpu=name,memory.total,driver_version,temperature.gpu",
               "--format=csv,noheader"])
    disk = shutil.disk_usage(str(ROOT))
    health = {}
    try:
        import urllib.request as _u
        with _u.urlopen("http://127.0.0.1:7860/healthz", timeout=3) as r:
            health = json.loads(r.read().decode("utf-8", "ignore"))
    except Exception as exc:
        health = {"error": type(exc).__name__}
    install = {}
    try:
        install = json.loads((ROOT / "runtime" / "install-session.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    bootstrap = {}
    try:
        bootstrap = json.loads((ROOT / "logs" / "bootstrap.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    # 现场踩过：报告里只有 install_state，看不出"配置到底切到哪套方案/哪个对话模型"，
    # 于是要靠人再问一轮。这里把关键配置项一起带上（不含密钥）。
    cfg: dict = {}
    try:
        cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        pass
    agent_cfg = (cfg.get("agent") or {}) if isinstance(cfg, dict) else {}
    llm_cfg = ((cfg.get("models") or {}).get("llm") or {}) if isinstance(cfg, dict) else {}
    stages = (cfg.get("stages") or {}) if isinstance(cfg, dict) else {}
    ollama_models: list = []
    try:
        import urllib.request as _u
        with _u.urlopen("http://127.0.0.1:11434/api/tags", timeout=2) as r:
            ollama_models = [m.get("name") for m in (json.loads(r.read()).get("models") or [])][:5]
    except Exception:
        ollama_models = []
    return {
        "version": version,
        "host": socket.gethostname(),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "disk_free_gb": round(disk.free / 1024 ** 3, 1),
        "gpu": gpu,
        "healthz": health,
        "install_session": install,
        "bootstrap": bootstrap,
        "config": {
            "backend_mode": ((cfg.get("backend") or {}).get("mode") if isinstance(cfg, dict) else None),
            "image_model": ((stages.get("image") or {}).get("default_model")),
            "model_3d": ((stages.get("3d") or {}).get("default_model")),
            "agent_provider": agent_cfg.get("provider"),
            "llm_default": llm_cfg.get("default_model"),
            "llm_installed": "qwen" if ollama_models else "",
            "runtime_low_memory": bool((cfg.get("runtime") or {}).get("low_memory")) if isinstance(cfg, dict) else False,
        },
        "ollama_models": ollama_models,
    }


def bundle(info: dict, lines: int = 200) -> bytes:
    """把日志/配置/自检打成一个 zip（≤ 8 MB）。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("summary.json", json.dumps(info, ensure_ascii=False, indent=2))
        logs = ROOT / "logs"
        if logs.is_dir():
            for f in sorted(logs.glob("*"), key=lambda p: p.stat().st_mtime if p.exists() else 0):
                if not f.is_file() or f.stat().st_size > 4 * 1024 * 1024:
                    continue
                if f.suffix.lower() not in (".log", ".json", ".jsonl"):
                    continue
                z.writestr(f"logs/{f.name}", _tail(f, lines))
        for rel in ("config.json", "runtime/install-session.json", "runtime/scan-cache.json"):
            p = ROOT / rel
            if p.is_file() and p.stat().st_size < 2 * 1024 * 1024:
                z.writestr(rel, p.read_text(encoding="utf-8", errors="replace")[:200_000])
        code = _sh([sys.executable, str(ROOT / "tools" / "doctor.py")], timeout=120)
        z.writestr("doctor.txt", code[-60_000:])
    data = buf.getvalue()
    return data[:8 * 1024 * 1024]


# ── 信箱操作 ────────────────────────────────────────────────────────
def send(node: str, kind: str, payload: dict) -> dict:
    body = json.dumps({"room": ROOM, "from": node, "kind": kind, "payload": payload},
                      ensure_ascii=False).encode("utf-8")
    return _request("/api/relay", body)


def inbox(since: int, wait: int = 0) -> dict:
    """读消息。长轮询超时/网络抖动一律返回空结果 —— 别让调用方（loop）崩掉。

    ★ 2026-12-04 现场：`loop` 每轮长轮询 20 秒，超时抛 TimeoutError 没被捕获，
      整个循环 exit 1，机器人"自己死了"。这里把超时消化成"这一轮没消息"。
    """
    q = urllib.parse.urlencode({"room": ROOM, "since": since, "wait": wait})
    try:
        return _request(f"/api/relay?{q}")
    except (TimeoutError, socket.timeout, OSError, urllib.error.URLError) as exc:
        say(f"  （本轮长轮询没读到消息：{type(exc).__name__}）")
        return {"room": ROOM, "cursor": since, "messages": []}


def upload(name: str, data: bytes) -> dict:
    q = urllib.parse.urlencode({"room": ROOM, "name": name})
    return _request(f"/api/relay/blob?{q}", data, ctype="application/octet-stream")


def download(name: str) -> bytes:
    q = urllib.parse.urlencode({"room": ROOM, "name": name})
    return _request(f"/api/relay/blob?{q}", raw=True)


def load_cursor() -> int:
    try:
        return int(json.loads(CURSOR.read_text(encoding="utf-8")).get("cursor") or 0)
    except (OSError, ValueError):
        return 0


def save_cursor(value: int) -> None:
    CURSOR.parent.mkdir(parents=True, exist_ok=True)
    CURSOR.write_text(json.dumps({"cursor": value, "at": time.strftime("%Y-%m-%d %H:%M:%S")}),
                      encoding="utf-8")


def local_version() -> str:
    try:
        return (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _vtuple(text: str) -> tuple:
    out = []
    for part in (text or "").split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        out.append(int(digits) if digits else 0)
    return tuple(out)


# ── 子命令 ──────────────────────────────────────────────────────────
def cmd_report(args) -> int:
    _require_token()
    info = collect()
    up = {}
    if not getattr(args, "no_bundle", False):
        data = bundle(info)
        name = f"report-{info.get('version') or 'unknown'}-{time.strftime('%Y%m%d-%H%M%S')}.zip"
        up = upload(name, data)
    payload = {
        "type": "report",
        "version": info.get("version"),
        "host": info.get("host"),
        "gpu": info.get("gpu", "").splitlines()[0] if info.get("gpu") else "",
        "disk_free_gb": info.get("disk_free_gb"),
        "healthz_ok": not (info.get("healthz") or {}).get("error"),
        "install_state": (info.get("install_session") or {}).get("state", ""),
        "profile": info.get("config") or {},
        "ollama_models": info.get("ollama_models") or [],
        "blob": up.get("name"),
        "bytes": up.get("size"),
        "notes": (args.note or "")[:800],
    }
    res = send(args.node, "report", payload)
    say(f"已上报 #{res['message']['id']}（{payload['version']} · "
        f"{payload['bytes'] or 0} B 附件 {payload['blob'] or '无'}）")
    return 0


def cmd_send(args) -> int:
    _require_token()
    text = args.text
    if getattr(args, "text_file", ""):
        # 长文本/带引号的内容走文件：Windows 下把双引号传给原生 exe 会被拆参数（踩过）
        try:
            text = Path(args.text_file).read_text(encoding="utf-8")
        except OSError as exc:
            say(f"读不到 --text-file：{exc}")
            return 2
    payload = {"type": args.kind, "text": text}
    if args.data:
        payload.update(json.loads(Path(args.data).read_text(encoding="utf-8")))
    res = send(args.node, args.kind, payload)
    say(json.dumps(res, ensure_ascii=False))
    return 0


def cmd_release(args) -> int:
    _require_token()
    payload = {"type": "release", "version": args.version, "note": args.note or "",
               "channel": args.channel or "stable"}
    res = send(args.node, "release", payload)
    say(f"已通知笔记本更新到 {args.version}（消息 #{res['message']['id']}）")
    return 0


def cmd_inbox(args) -> int:
    _require_token()
    since = int(args.since) if args.since is not None else load_cursor()
    seen = since
    while True:
        res = inbox(seen, wait=args.wait)
        for msg in res.get("messages") or []:
            seen = max(seen, int(msg.get("id") or 0))
            payload = msg.get("payload") or {}
            say(f"#{msg['id']} {msg['ts']} [{msg['kind']}] {msg['from']}: "
                f"{json.dumps(payload, ensure_ascii=False)[:600]}")
        if not args.follow:
            break
        save_cursor(seen)
        time.sleep(max(2, args.interval))
    save_cursor(seen)
    return 0


def cmd_verify(args) -> int:
    """标准验证套件：对话 ×N、出图（快速/标准）、可选 3D —— 结果打包上报。

    为什么做成命令而不是让对面写脚本：
    每轮都手写探针，数据格式各不相同、还容易漏字段（CFG/scheduler 就是这么漏的）。
    这里固定采集：耗时、字数、是否空、实际 guidance_scale/scheduler/步数、
    图片字节数，热的时候直接拒绝跑（不靠对面自觉）。
    """
    _require_token()
    info = collect()
    temp = None
    try:
        raw = _sh(["nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader,nounits"])
        temp = float(raw.splitlines()[0].strip()) if raw else None
    except (ValueError, IndexError):
        temp = None
    if temp is not None and temp >= args.max_temp:
        say(f"GPU {temp:.0f}°C ≥ {args.max_temp}°C，先不跑（降温后再 verify）。")
        return 2

    result: dict = {"type": "verify", "version": info.get("version"),
                    "at": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "profile": info.get("config"), "ollama_models": info.get("ollama_models"),
                    "gpu_temp_c": temp, "chat": [], "image": {}, "model_3d": None,
                    "note": (args.note or "")[:400]}
    files: list[Path] = []

    # ── 对话 ──
    try:
        from backend import describer
        for i in range(max(1, args.chat_times)):
            started = time.time()
            err = ""
            try:
                out = describer._call_ollama("用一句话说明你现在能帮我做什么", timeout=args.chat_timeout)
            except Exception as exc:
                # ★ 别把异常文本当成"回复"（#36 现场：ImportError 变成 40 字符的"答案"）
                out, err = "", f"{type(exc).__name__}: {exc}"
            text = str(out or "").strip()
            entry = {"i": i + 1, "seconds": round(time.time() - started, 2),
                     "chars": len(text), "blank": not text, "sample": text[:120]}
            if err:
                entry["error"] = err
            result["chat"].append(entry)
            say(f"  对话 {i+1}: {entry['seconds']}s chars={len(text)}" + (f" ⚠️ {err}" if err else ""))
    except Exception as exc:
        result["chat_error"] = f"{type(exc).__name__}: {exc}"

    # ── 出图（按档位，每档一个子进程）──
    # ★ 2026-12-04（笔记本 #41）：同一进程里连跑四档时，第一档卸载后 RSS 不会立刻
    #   还回去（差 1.5–2 GB），后面几档全被"空闲内存不足"挡掉；另外没传 model_key
    #   时 pipeline 默认走 flux → 去连 HuggingFace → 每档白等 170 s。
    #   所以：模型名从 config 读，每档单开子进程 —— 内存隔离 + 崩了不影响下一档。
    model_key = args.image_model or ((((info.get("config") or {}).get("image_model")) or ""))
    if getattr(args, "reuse_pipe", False):
        # 一个进程跑完所有档位，靠驻留管理复用模型（省掉每档 12–15 s 加载）
        argv = ["_quality_all", "--qualities", *list(args.qualities or ["快速", "标准"]),
                "--seed", str(args.seed)]
        if model_key:
            argv += ["--model", model_key]
        batch, err = _spawn_json(argv, timeout=args.quality_timeout * max(1, len(args.qualities or [])))
        entries = (batch or {}).get("qualities") or []
        if batch is None:
            entries = [{"quality": q, "success": False, "error": err}
                       for q in (args.qualities or ["快速", "标准"])]
        for item in entries:
            quality = item.get("quality") or "?"
            result["image"][quality] = item
            if item.get("success") and item.get("path"):
                files.append(Path(item["path"]))
            say(f"  出图 {quality}: {item.get('success')} {item.get('seconds')}s "
                f"CFG={item.get('guidance_scale')} scheduler={item.get('scheduler')}"
                + (f" ⚠️ {item.get('error')}" if not item.get("success") else ""))
        if batch and batch.get("residency"):
            result["residency"] = batch["residency"]
            say(f"  驻留: {batch['residency']}")
    else:
        for quality in (args.qualities or ["快速", "标准"]):
            argv = ["_quality", "--quality", quality, "--seed", str(args.seed)]
            if model_key:
                argv += ["--model", model_key]
            item, err = _spawn_json(argv, timeout=args.quality_timeout)
            if item is None:
                item = {"quality": quality, "success": False, "error": err}
            item["quality"] = quality
            result["image"][quality] = item
            if item.get("success") and item.get("path"):
                files.append(Path(item["path"]))
            say(f"  出图 {quality}: {item.get('success')} {item.get('seconds')}s "
                f"CFG={item.get('guidance_scale')} scheduler={item.get('scheduler')}"
                + (f" ⚠️ {item.get('error')}" if not item.get("success") else ""))

    # ── 可选 3D（同样隔离）──
    if args.with_3d and files:
        seed_image = str(files[-1])
        argv = ["_mesh", "--image", seed_image, "--quality", "快速"]
        if args.mesh_model:
            argv += ["--model", args.mesh_model]
        entry, err = _spawn_json(argv, timeout=args.mesh_timeout)
        result["model_3d"] = entry if entry is not None else {"success": False, "error": err}
        if entry and entry.get("path"):
            files.append(Path(entry["path"]))
        say(f"  建模: {result['model_3d'].get('success')} "
            f"{result['model_3d'].get('seconds')}s")

    # ── 先落盘再上传：上报超时不能把结果弄丢（笔记本 #41 bug 4）──
    local_dir = ROOT / "outputs" / "verify" / time.strftime("%Y%m%d-%H%M%S")
    try:
        local_dir.mkdir(parents=True, exist_ok=True)
        (local_dir / "verify.json").write_text(json.dumps(result, ensure_ascii=False, indent=2),
                                               encoding="utf-8")
        for path in files:
            try:
                if path.is_file():
                    shutil.copy2(path, local_dir / path.name)
            except OSError:
                pass
        say(f"  本地留档：{local_dir}")
    except OSError as exc:
        say(f"  ⚠️ 本地留档失败（不影响上传）：{exc}")

    # ── 打包上传 ──
    chat_ok = any(not c["blank"] for c in result["chat"])
    image_ok = any(v.get("success") for v in (result["image"] or {}).values())
    result["ok"] = bool(chat_ok and image_ok)
    if not chat_ok and not image_ok:
        # ★ 2026-12-04（笔记本 #36）：以前这里照样打包上传空结果、退出码 0，
        #   看起来像"验证通过"（附件只有 440 B）。跑不成就不许报成功。
        say("❌ 验证一项都没跑成，拒绝上传空结果：")
        for key in ("chat_error", "image_error"):
            if result.get(key):
                say(f"  {key}: {result[key]}")
        for quality, item in (result["image"] or {}).items():
            if item.get("error"):
                say(f"  出图 {quality}: {item['error']}")
        say(f"  版本 {info.get('version')} · 环境 {info.get('host')}")
        return 2

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("verify.json", json.dumps(result, ensure_ascii=False, indent=2))
        for idx, path in enumerate(files):
            if path.is_file() and path.stat().st_size < 8 * 1024 * 1024:
                z.write(path, f"images/{idx:02d}_{path.name}")
    name = f"verify-{info.get('version') or 'unknown'}-{time.strftime('%Y%m%d-%H%M%S')}.zip"
    up, upload_err = None, ""
    for attempt in (1, 2, 3):
        try:
            up = upload(name, buf.getvalue())
            break
        except Exception as exc:
            upload_err = f"{type(exc).__name__}: {exc}"
            say(f"  ⚠️ 上传失败（第 {attempt} 次）：{upload_err}")
            time.sleep(3 * attempt)
    if up is None:
        say(f"❌ 上传失败，结果只在本机：{local_dir / 'verify.json'}")
        return 2
    payload = {"type": "verify", "version": info.get("version"),
               "blob": up.get("name"), "bytes": up.get("size"),
               "ok": result["ok"], "gpu_temp_c": temp, "summary": result,
               "note": (args.note or "")[:400]}
    res = send(args.node, "verify", payload)
    say(f"已上报验证结果 #{res['message']['id']}（{up.get('name')}，{up.get('size')} B）")
    failed = [q for q, v in (result.get("image") or {}).items() if not v.get("success")]
    blanks = sum(1 for c in result["chat"] if c["blank"])
    if blanks or failed:
        say(f"  ⚠️ 有失败项：对话空={blanks}，出图失败={failed}")
        return 2
    return 0


def _spawn_json(argv_list: list[str], timeout: int) -> tuple[dict | None, str]:
    """跑一个子命令，从 stdout 里取最后一行的 JSON。失败返回 (None, 原因)。

    ★ 为什么 verify 要开子进程：同一个进程里连跑多个档位时，上一档卸载后 RSS
      不会立刻还回去（笔记本实测差 1.5–2 GB），后几档会被内存门槛挡掉；
      而且一档崩了（比如误连 HuggingFace 超时）会拖累剩下所有档。
    """
    exe = Path(__file__).resolve()
    try:
        proc = subprocess.run([sys.executable, "-u", str(exe), *argv_list],
                              capture_output=True, text=True, errors="replace", encoding="utf-8",
                              timeout=timeout, cwd=str(ROOT))
    except subprocess.TimeoutExpired:
        return None, f"超时（>{timeout}s）"
    for line in reversed((proc.stdout or "").splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line), ""
            except ValueError:
                continue
    tail = [(ln.strip()) for ln in ((proc.stderr or "") or (proc.stdout or "")).splitlines() if ln.strip()]
    return None, f"exit={proc.returncode}; " + " | ".join(tail[-4:])[:400]


_VERIFY_PROMPT = "a wooden duck figurine on a clean white background"


def cmd_quality(args) -> int:
    """内部命令：跑**一个**档位的出图，最后一行打 JSON（供 verify 的子进程调用）。"""
    out: dict = {"quality": args.quality, "success": False}
    started = time.time()
    pipe = None
    try:
        from backend.pipeline import Pipeline
        pipe = Pipeline(str(ROOT / "config.json"))
        model = (args.model
                 or (((pipe.config.get("stages") or {}).get("image") or {}).get("default_model") or ""))
        out["model"] = model
        if not model:
            out["error"] = "config 里没有 stages.image.default_model，也没给 --model"
        else:
            res = pipe.generate_images(_VERIFY_PROMPT, count=1, quality_name=args.quality,
                                       resolution="512×512", seed=args.seed,
                                       skip_cache=True, model_key=model)
            ok = bool(res and res[0].success and res[0].output_path
                      and Path(res[0].output_path).is_file())
            out["success"] = ok
            if ok:
                meta = res[0].metadata or {}
                out.update({k: meta.get(k) for k in
                            ("steps", "guidance_scale", "scheduler", "resolution")})
                path = Path(res[0].output_path)
                out.update({"path": str(path), "kb": path.stat().st_size // 1024})
            else:
                out["error"] = str(getattr(res[0], "error", "") if res else "没有结果")[:400]
    except Exception as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"[:400]
    finally:
        try:
            if pipe is not None:
                pipe.close()
        except Exception:
            pass
    out["seconds"] = round(time.time() - started, 2)
    print(json.dumps(out, ensure_ascii=False), flush=True)
    return 0 if out.get("success") else 2


def cmd_mesh(args) -> int:
    """内部命令：从一张图跑 3D，最后一行打 JSON。"""
    out: dict = {"success": False}
    started = time.time()
    pipe = None
    try:
        from backend.pipeline import Pipeline
        pipe = Pipeline(str(ROOT / "config.json"))
        model = (args.model
                 or (((pipe.config.get("stages") or {}).get("3d") or {}).get("default_model") or ""))
        out["model"] = model
        got = pipe.generate_3d(image_path=args.image, model_key=model, quality_name=args.quality)
        ok = bool(getattr(got, "success", False) and getattr(got, "output_path", ""))
        out["success"] = ok
        if ok:
            path = Path(got.output_path)
            out.update({"path": str(path), "kb": path.stat().st_size // 1024})
            # #54 P2：3D 质量指标（面数/水密/连通块/包围盒）—— trimesh 读一次很便宜
            try:
                import trimesh
                mesh = trimesh.load(str(path), force="mesh")
                lo, hi = mesh.bounds
                out.update({
                    "faces": int(len(mesh.faces)),
                    "verts": int(len(mesh.vertices)),
                    "watertight": bool(mesh.is_watertight),
                    "components": int(len(mesh.split(only_watertight=False))),
                    "bounds": [round(float(v), 3) for v in (hi - lo)],
                })
            except Exception as exc:
                out["metrics_error"] = f"{type(exc).__name__}: {exc}"
        else:
            out["error"] = str(getattr(got, "error", "没有结果"))[:400]
    except Exception as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"[:400]
    finally:
        try:
            if pipe is not None:
                pipe.close()
        except Exception:
            pass
    out["seconds"] = round(time.time() - started, 2)
    print(json.dumps(out, ensure_ascii=False), flush=True)
    return 0 if out.get("success") else 2


def cmd_upload(args) -> int:
    """上传任意文件到信箱（调判据/看产物用）。"""
    _require_token()
    path = Path(args.file)
    if not path.is_file():
        say(f"文件不存在：{path}")
        return 2
    data = path.read_bytes()
    if len(data) > 32 * 1024 * 1024:
        say(f"太大了（{len(data) / 1024 / 1024:.1f} MB > 32 MB）")
        return 2
    up = upload(path.name, data)
    say(f"已上传 {up.get('name')}（{up.get('size')} B）")
    if args.note:
        payload = {"type": "note", "text": args.note,
                   "blob": up.get("name"), "bytes": up.get("size")}
        res = send(args.node, "note", payload)
        say(f"已留言 #{res['message']['id']}")
    return 0


def cmd_quality_all(args) -> int:
    """内部命令：一个进程里连跑多个档位（复用已驻留的模型），打印一行 JSON。

    和 `_quality` 的区别：那个每档一个进程（内存隔离、但每档重新加载模型 ~12–15 s）；
    这个共用同一个 Pipeline 实例，靠 direct 后端的驻留管理复用模型 —— 快，但没有隔离。
    """
    items: list[dict] = []
    pipe = None
    try:
        from backend.pipeline import Pipeline
        pipe = Pipeline(str(ROOT / "config.json"))
        model = (args.model
                 or (((pipe.config.get("stages") or {}).get("image") or {}).get("default_model") or ""))
        for quality in args.qualities:
            started = time.time()
            item: dict = {"quality": quality, "success": False, "model": model}
            try:
                res = pipe.generate_images(_VERIFY_PROMPT, count=1, quality_name=quality,
                                           resolution="512×512", seed=args.seed,
                                           skip_cache=True, model_key=model)
                ok = bool(res and res[0].success and res[0].output_path
                          and Path(res[0].output_path).is_file())
                item["success"] = ok
                if ok:
                    meta = res[0].metadata or {}
                    item.update({k: meta.get(k) for k in
                                 ("steps", "guidance_scale", "scheduler", "resolution")})
                    path = Path(res[0].output_path)
                    item.update({"path": str(path), "kb": path.stat().st_size // 1024})
                else:
                    item["error"] = str(getattr(res[0], "error", "") if res else "没有结果")[:400]
            except Exception as exc:
                item["error"] = f"{type(exc).__name__}: {exc}"[:400]
            item["seconds"] = round(time.time() - started, 2)
            items.append(item)
        try:
            item_stats = pipe.comfy._keeper.stats()      # type: ignore[attr-defined]
        except Exception:
            item_stats = None
    except Exception as exc:
        print(json.dumps({"error": f"{type(exc).__name__}: {exc}", "qualities": items},
                         ensure_ascii=False), flush=True)
        return 2
    finally:
        try:
            if pipe is not None:
                pipe.close()
        except Exception:
            pass
    print(json.dumps({"qualities": items, "residency": item_stats}, ensure_ascii=False), flush=True)
    return 0 if items and all(i.get("success") for i in items) else 2


def cmd_fetch(args) -> int:
    _require_token()
    out = Path(args.out or ".").resolve()
    out.mkdir(parents=True, exist_ok=True)
    data = download(args.name)
    target = out / Path(args.name).name
    target.write_bytes(data)
    say(f"已保存 {target}（{len(data)} B）")
    return 0


def _update_and_setup(log=say) -> int:
    """更新到最新 release，再把缺的东西装齐。返回 0 表示完成。"""
    log("→ 检查并安装最新版：python tools/bootstrap.py --auto-update --quiet")
    proc = subprocess.run([sys.executable, "-u", str(ROOT / "tools" / "bootstrap.py"),
                           "--auto-update", "--quiet"],
                          cwd=str(ROOT), capture_output=True, text=True, errors="replace",
                          encoding="utf-8")
    log((proc.stdout or "").strip()[-600:] or "(无输出)")
    if proc.returncode != 0:
        return proc.returncode
    log("→ 装齐缺失组件：python tools/auto_setup.py")
    proc = subprocess.run([sys.executable, "-u", str(ROOT / "tools" / "auto_setup.py")],
                          cwd=str(ROOT), capture_output=True, text=True, errors="replace",
                          encoding="utf-8")
    log((proc.stdout or "").strip()[-1200:] or "(无输出)")
    return proc.returncode


def cmd_loop(args) -> int:
    _require_token()
    rounds = 0
    while True:
        rounds += 1
        say(f"\n=== 第 {rounds} 轮 · 本地 {local_version()} ===")
        cmd_report(args)
        deadline = time.time() + args.wait_minutes * 60
        acted = False
        while time.time() < deadline:
            try:
                res = inbox(load_cursor(), wait=20)
            except Exception as exc:          # 兜底：任何读信异常都不该结束循环
                say(f"（读信失败，稍后重试：{type(exc).__name__}: {exc}）")
                time.sleep(max(10, args.interval))
                continue
            for msg in res.get("messages") or []:
                save_cursor(int(msg.get("id") or 0))
                kind = msg.get("kind")
                payload = msg.get("payload") or {}
                if kind == "release":
                    target = str(payload.get("version") or "")
                    say(f"收到发版通知：{target}（{payload.get('note', '')}）")
                    if _vtuple(target) > _vtuple(local_version()):
                        code = _update_and_setup()
                        acted = True
                        if code == 0:
                            say("更新完成，重新采集。")
                            break
                        say(f"更新/装齐失败（退出码 {code}），等下一轮人工处理。")
                        return 2
                    say(f"本地已是 {local_version()}，跳过。")
                elif kind == "ask":
                    say(f"服务端问：{json.dumps(payload, ensure_ascii=False)[:500]}")
            if acted:
                break
            time.sleep(max(5, args.interval))
        if acted and rounds >= args.max_rounds:
            say("达到轮数上限，退出。")
            return 0
        if not acted:
            say(f"本轮没有新的发版通知，{args.interval}s 后重新采集。")
            time.sleep(max(10, args.interval))


def main(argv=None) -> int:
    global ROOM
    ap = argparse.ArgumentParser(description="铸想双端信箱（zykt.space 中转）")
    ap.add_argument("--room", default=ROOM)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("report", help="采集本机数据并上报（笔记本侧）")
    p.add_argument("--node", default="laptop")
    p.add_argument("--note", default="")
    p.add_argument("--no-bundle", action="store_true",
                   help="只发摘要，不上传原始日志包（担心 config.json 里的本机路径时用）")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("send", help="发一条自定义消息")
    p.add_argument("--node", default="server")
    p.add_argument("--kind", default="note")
    p.add_argument("--text", default="")
    p.add_argument("--text-file", default="", help="从文件读正文（长文本/含引号时用）")
    p.add_argument("--data", default="", help="附带的 JSON 文件（会并入 payload）")
    p.set_defaults(func=cmd_send)

    p = sub.add_parser("release", help="通知笔记本有新版本（服务端侧）")
    p.add_argument("--node", default="server")
    p.add_argument("--version", required=True)
    p.add_argument("--note", default="")
    p.add_argument("--channel", default="stable")
    p.set_defaults(func=cmd_release)

    p = sub.add_parser("inbox", help="读消息")
    p.add_argument("--since", default=None)
    p.add_argument("--wait", type=int, default=0)
    p.add_argument("--follow", action="store_true")
    p.add_argument("--interval", type=int, default=15)
    p.set_defaults(func=cmd_inbox)

    p = sub.add_parser("verify", help="标准验证套件：对话 ×N + 出图分档（可选 3D），打包上报")
    p.add_argument("--node", default="laptop")
    p.add_argument("--note", default="")
    p.add_argument("--chat-times", type=int, default=3)
    p.add_argument("--chat-timeout", type=int, default=120)
    p.add_argument("--qualities", nargs="*", default=["快速", "标准"])
    p.add_argument("--seed", type=int, default=12345)
    p.add_argument("--with-3d", action="store_true")
    p.add_argument("--image-model", default="", help="默认读 config 的 stages.image.default_model")
    p.add_argument("--mesh-model", default="", help="默认读 config 的 stages.3d.default_model")
    p.add_argument("--quality-timeout", type=int, default=900, help="单档出图子进程上限")
    p.add_argument("--reuse-pipe", action="store_true",
                   help="所有档位在一个进程里跑，复用已驻留模型（快，但没有进程隔离）")
    p.add_argument("--mesh-timeout", type=int, default=3600, help="3D 子进程上限")
    p.add_argument("--max-temp", type=float, default=85.0, help="GPU 到这个温度就不跑")
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("_quality", help="内部：跑一个档位出图，打印一行 JSON")
    p.add_argument("--quality", required=True)
    p.add_argument("--seed", type=int, default=12345)
    p.add_argument("--model", default="")
    p.set_defaults(func=cmd_quality)

    p = sub.add_parser("_quality_all", help="内部：一个进程跑多档出图，打印一行 JSON")
    p.add_argument("--qualities", nargs="+", required=True)
    p.add_argument("--seed", type=int, default=12345)
    p.add_argument("--model", default="")
    p.set_defaults(func=cmd_quality_all)

    p = sub.add_parser("_mesh", help="内部：从一张图跑 3D，打印一行 JSON")
    p.add_argument("--image", required=True)
    p.add_argument("--quality", default="快速")
    p.add_argument("--model", default="")
    p.set_defaults(func=cmd_mesh)

    p = sub.add_parser("upload", help="上传任意文件（≤32 MB）")
    p.add_argument("--file", required=True)
    p.add_argument("--node", default="laptop")
    p.add_argument("--note", default="")
    p.set_defaults(func=cmd_upload)

    p = sub.add_parser("fetch", help="下载附件")
    p.add_argument("--name", required=True)
    p.add_argument("--out", default=".")
    p.set_defaults(func=cmd_fetch)

    p = sub.add_parser("loop", help="笔记本侧循环：上报 → 等发版 → 更新装齐 → 再上报")
    p.add_argument("--node", default="laptop")
    p.add_argument("--note", default="")
    p.add_argument("--interval", type=int, default=120)
    p.add_argument("--wait-minutes", type=int, default=30)
    p.add_argument("--max-rounds", type=int, default=100)
    p.set_defaults(func=cmd_loop)

    args = ap.parse_args(argv)
    if args.room and args.room != ROOM:
        ROOM = args.room
    return args.func(args)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except urllib.error.HTTPError as exc:
        say(f"HTTP {exc.code}: {exc.read()[:300]!r}")
        sys.exit(2)
    except urllib.error.URLError as exc:
        say(f"网络不通：{exc.reason}")
        sys.exit(2)
