# -*- coding: utf-8 -*-
"""铸想专用 Agent 工具：状态、产物读取、体检、更新、校验、配置、下载。"""
from __future__ import annotations

import hashlib
import hmac
import re
import tempfile
import json
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AGENT_OUT = ROOT / "outputs" / "agent"


def _ffa():
    from tools import forgeform_agent
    return forgeform_agent


def status(state: dict | None = None) -> dict:
    """版本 / 端口 / 模型 / 磁盘 / 当前 provider；不读写密钥。"""
    base = _ffa().status()
    cfg = {}
    try:
        cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8-sig"))
    except Exception:
        pass
    agent = cfg.get("agent") or {}
    llm = (cfg.get("models") or {}).get("llm") or {}
    base.update({
        "agent_provider": agent.get("provider") or "",
        "agent_model": agent.get("openai_model") or agent.get("model") or llm.get("default_model") or "",
        "disk_free_gb": round(__import__("shutil").disk_usage(ROOT).free / 1073741824, 1),
    })
    if state:
        base["project"] = {
            "folder": state.get("folder") or "",
            "phase": state.get("phase") or "empty",
            "input": (state.get("user_prompt") or "")[:500],
            "params": state.get("auto_params") or {},
            "candidates": len(state.get("candidates") or []),
            "has_glb": bool(state.get("glb_path")),
            "has_stl": bool(state.get("stl_path")),
        }
    base["summary"] = (
        f"ForgeForm {base.get('version') or '?'} · 星枢/LLM {base.get('agent_model') or '未配置'} · "
        f"7860={base.get('app_7860')} 7862={base.get('agent_api_7862')} 8188={base.get('comfyui_8188')} · "
        f"磁盘余 {base.get('disk_free_gb')} GB"
        + (f" · 项目 {base.get('project', {}).get('folder')} / {base.get('project', {}).get('phase')}" if state else "")
    )
    return _ffa()._redact("", base)


def outputs(kind: str = "", limit: int = 20) -> dict:
    """读取本机产物：图片、3D、STL、PPT、Word、Excel、网站。"""
    items = []
    if not isinstance(kind, str) or kind.strip().lower() not in ("", "image", "model", "office", "website", "all"):
        return {"ok": False, "error": "kind 需要 image、model、office、website 或 all"}
    kind = kind.strip().lower()
    if kind == "all":
        kind = ""
    if isinstance(limit, bool) or not isinstance(limit, (int, str)) or not re.fullmatch(r"[0-9]{1,9}", str(limit)):
        return {"ok": False, "error": "limit 需要正整数"}
    limit = max(1, min(int(limit), 100))
    for p in ROOT.glob("projects/*"):
        if not p.is_dir():
            continue
        for name, k in (("selected.jpg", "image"), ("selected.png", "image"),
                        ("model.glb", "model"), ("model.stl", "model")):
            f = p / name
            if f.is_file():
                items.append({"kind": k, "path": str(f), "size": f.stat().st_size,
                              "mtime": f.stat().st_mtime, "project": p.name})
    for p in AGENT_OUT.glob("*/*"):
        if not p.is_file():
            continue
        low = p.name.lower()
        k = ("office" if low.endswith((".pptx", ".docx", ".xlsx"))
             else "website" if low == "index.html" else "")
        if k:
            items.append({"kind": k, "path": str(p), "size": p.stat().st_size,
                          "mtime": p.stat().st_mtime, "project": p.parent.name})
    for f in (ROOT / "outputs" / "3d").glob("*.glb"):
        items.append({"kind": "model", "path": str(f), "size": f.stat().st_size,
                      "mtime": f.stat().st_mtime, "project": "outputs/3d"})
    for f in (ROOT / "outputs" / "images").glob("*.png"):
        items.append({"kind": "image", "path": str(f), "size": f.stat().st_size,
                      "mtime": f.stat().st_mtime, "project": "outputs/images"})
    items.sort(key=lambda x: x["mtime"], reverse=True)
    if kind:
        items = [x for x in items if x["kind"] == kind]
    items = items[:limit]
    lines = [f"- [{x['kind']}] {Path(x['path']).name} · {x['size']/1048576:.1f} MB · {x['path']}" for x in items]
    return {"ok": True, "count": len(items), "items": items,
            "summary": "最近产物：\n" + ("\n".join(lines) if lines else "（没有找到产物）")}


def doctor() -> dict:
    r = _ffa().doctor()
    r["summary"] = (f"体检 {r.get('check_count', '?')} 项，失败 {len(r.get('failed') or [])} 项 · "
                    f"{r.get('seconds')} s")
    return r


def update(action: str = "check", confirm: bool = False) -> dict:
    if isinstance(action, str) and action.lower() in ("check", "status"):
        r = _ffa().update(check_only=True)
        r.update(current=r["update"]["current"], latest=None, available=None)
        return r
    return {"ok": False, "error": "请在 Studio 的版本与更新页面手动确认更新"}


def verify(fast: bool = True) -> dict:
    r = _ffa().verify(fast=bool(fast))
    r["summary"] = f"产品校验：{r.get('passed', '?')}/{r.get('total', '?')} · {r.get('seconds')} s"
    return r


def config(action: str = "get", key: str = "", value: str = "") -> dict:
    if not isinstance(action, str):
        return {"ok": False, "error": "action 需要文本"}
    action = (action or "get").lower()
    if action in ("get", "keys", "read"):
        return _ffa().config_get(key)
    if action in ("set", "write"):
        return _ffa().config_set(key, value)
    return {"ok": False, "error": "action 只支持 get / set"}


def download(what: str = "setup", sha256: str = "") -> dict:
    """Only publish a complete, validated installer. Never execute it."""
    if not isinstance(what, str) or what.lower() != "setup":
        return {"ok": False, "error": "目前支持 setup"}
    if not isinstance(sha256, str) or (sha256 and not re.fullmatch(r"[a-fA-F0-9]{64}", sha256)):
        return {"ok": False, "error": "SHA-256 格式无效"}
    url = "https://zykt.space/downloads/forgeform-setup.bat"
    target = ROOT / "outputs" / "downloads" / "forgeform-setup.bat"
    tmp = None
    started = time.monotonic()
    maximum = 2 * 1024 * 1024
    try:
        with urllib.request.urlopen(url, timeout=30) as resp:
            if resp.status != 200 or resp.geturl() != url:
                raise ValueError("下载来源或 HTTP 状态异常")
            mime = resp.headers.get("Content-Type", "").split(";")[0].strip().lower()
            if mime not in ("application/octet-stream", "text/plain", "application/x-bat",
                            "application/x-msdos-program", "application/x-msdownload", "application/bat"):
                raise ValueError("文件类型不符合安装器要求")
            data = resp.read(maximum + 1)
            expected = resp.headers.get("Content-Length")
            if len(data) < 1024 or len(data)>maximum or (expected and len(data)!=int(expected)):
                raise ValueError("安装器大小异常或下载不完整")
        sample = data.removeprefix(b"\xef\xbb\xbf").lstrip().lower()
        if (not sample.startswith(b"@echo off") or b"forgeform" not in sample
                or b"<html" in sample or b"<!doctype" in sample or b"\x00" in sample):
            raise ValueError("安装器内容异常")
        digest = hashlib.sha256(data).hexdigest()
        if sha256 and not hmac.compare_digest(digest, sha256.lower()):
            raise ValueError("安装器 SHA-256 不匹配")
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=target.parent, suffix=".part", delete=False) as fh:
            tmp = Path(fh.name)
            fh.write(data)
        tmp.replace(target)
    except Exception as exc:
        return {"ok": False, "error": f"下载失败：{exc}", "summary": ""}
    finally:
        if tmp:
            tmp.unlink(missing_ok=True)
    return {"ok": True, "path": str(target), "bytes": len(data), "sha256": digest,
            "verified": bool(sha256), "seconds": round(time.monotonic() - started, 1),
            "summary": f"安装器已下载，未执行：{target}（{len(data)/1024:.0f} KB）"}


def dispatch(name: str, args: dict | None = None, state: dict | None = None) -> dict:
    if args is not None and not isinstance(args, dict):
        return {"ok": False, "error": "参数需要对象"}
    a = args or {}
    if (name in ("forgeform_doctor", "forgeform_verify", "forgeform_download") or
            (name == "forgeform_config" and str(a.get("action", "")).lower() in ("set", "write"))):
        from backend import gpu_state
        if gpu_state.state() != "idle":
            return {"ok": False, "error": "GPU 正在执行任务，请稍后重试"}
    if name in ("forgeform_status", "forgeform_outputs", "forgeform_doctor",
                "forgeform_update", "forgeform_verify", "forgeform_config",
                "forgeform_download"):
        if name == "forgeform_status":
            return status(state)
        if name == "forgeform_outputs":
            return outputs(a.get("kind", ""), a.get("limit", 20))
        if name == "forgeform_doctor":
            return doctor()
        if name == "forgeform_update":
            return update(a.get("action", "check"))
        if name == "forgeform_verify":
            if not isinstance(a.get("fast", True), bool):
                return {"ok": False, "error": "fast 需要布尔值"}
            return verify(a.get("fast", True))
        if name == "forgeform_config":
            return config(a.get("action") or "get", a.get("key") or "", a.get("value") or "")
        return download(a.get("what", "setup"), a.get("sha256", ""))
    return {"ok": False, "error": "unknown forgeform tool", "summary": ""}
