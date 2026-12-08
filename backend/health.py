# -*- coding: utf-8 -*-
"""部署健康检查：一个接口说清"这套装好没好、现在能不能干活"（2026-11-30）。

为什么单独一个模块
------------------
本地部署最常见的问题不是崩溃，而是"看起来在跑、其实缺东西"：
ComfyUI 没起、模型权重没下、端口被别的安装占了、磁盘快满。
以前这些信息散在 doctor / 日志 / 首屏提示三处，出问题要逐个翻。

这里给一个 `/healthz`，并把同样的内容做成 CLI（tools/deploy_check.py），
安装器、运维脚本、我排查时都用同一份数据。
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import time
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
_STARTED = time.time()


def _port_open(host: str, port: int, timeout: float = 0.4) -> bool:
    with socket.socket() as s:
        s.settimeout(timeout)
        return s.connect_ex((host, port)) == 0


def _load_cfg() -> dict:
    try:
        return json.loads((ROOT / "config.json").read_text(encoding="utf-8-sig"))
    except Exception:
        return {}


def _comfy_state(cfg: dict) -> dict:
    url = str((cfg.get("paths") or {}).get("comfyui_url") or "http://127.0.0.1:8188")
    parsed = urlparse(url)
    host, port = parsed.hostname or "127.0.0.1", parsed.port or 8188
    up = _port_open(host, port)
    return {"url": url, "up": up}


def _models(cfg: dict) -> dict:
    try:
        from . import model_manager as mm
        rows = mm.list_models()
    except Exception as e:
        return {"error": str(e)[:120]}
    out: dict[str, dict] = {}
    for r in rows:
        kind = r.get("kind")
        node = out.setdefault(kind, {"installed": 0, "total": 0, "keys": []})
        node["total"] += 1
        if r.get("installed"):
            node["installed"] += 1
            node["keys"].append(r.get("key"))
    return out


def _gpu() -> dict:
    try:
        import subprocess
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=name,memory.total,memory.used",
             "--format=csv,noheader"], text=True, errors="replace", timeout=6).strip().splitlines()
        if out:
            name, total, used = [x.strip() for x in out[0].split(",")]
            return {"name": name, "vram_total": total, "vram_used": used}
    except Exception:
        pass
    return {}


def _version() -> str:
    try:
        return (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    except Exception:
        return "?"


def snapshot() -> dict:
    """完整快照（CLI 与 /healthz 共用）。"""
    cfg = _load_cfg()
    comfy = _comfy_state(cfg)
    models = _models(cfg)
    disk = {}
    try:
        u = shutil.disk_usage(str(ROOT))
        disk = {"free_gb": round(u.free / 1024**3, 1), "total_gb": round(u.total / 1024**3, 1)}
    except Exception:
        pass

    problems: list[str] = []
    img = models.get("image") or {}
    d3 = models.get("3d") or {}
    if not img.get("installed"):
        problems.append("没装出图模型（只能拿现成图片建模）")
    if not d3.get("installed"):
        problems.append("没装 3D 权重（无法建模）")
    try:
        from .runtime_compat import configured_dinov2_mismatches
        for key, reason in configured_dinov2_mismatches(cfg, ROOT):
            problems.append(f"3D 模型 {key} 的运行时不兼容：{reason}")
    except Exception as exc:
        problems.append(f"3D 运行时检查失败：{type(exc).__name__}")
    if not comfy["up"]:
        problems.append(f"ComfyUI 没在运行（{comfy['url']}）")
    if disk and disk.get("free_gb", 0) < 10:
        problems.append(f"磁盘只剩 {disk['free_gb']} GB")

    return {
        "ok": not problems,
        "version": _version(),
        "root": str(ROOT),
        "uptime_s": round(time.time() - _STARTED),
        "pid": os.getpid(),
        "comfy": comfy,
        "models": models,
        "gpu": _gpu(),
        "disk": disk,
        "problems": problems,
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def register(app) -> None:
    """把 /healthz 挂到 FastAPI（launch 之后调用）。"""
    try:
        @app.get("/healthz")
        def _healthz():
            # ★ 2026-12-08：必须显式声明 charset=utf-8。
            #   原来直接 `return snapshot()`，FastAPI 给的是裸 `application/json`；
            #   Windows 上的客户端（PowerShell Invoke-RestMethod / 浏览器某些路径）
            #   会按系统 ANSI(GBK) 解码 → problems 里的中文全成乱码
            #   （实测 "3D æ¨¡å ..." ）。JSON 规范要求 UTF-8，这里钉死。
            from fastapi.responses import JSONResponse
            return JSONResponse(snapshot(), media_type="application/json; charset=utf-8")
    except Exception as e:  # pragma: no cover
        print(f"[health] /healthz 注册失败（不影响使用）: {e!r}", flush=True)
