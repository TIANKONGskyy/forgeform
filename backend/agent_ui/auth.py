# -*- coding: utf-8 -*-
"""Agent 通道的独立授权（2026-12-06）。

背景（阻断项）：
  `/agent/*` 之前**没有任何鉴权** —— 本机任何网页/进程都能读对话、改项目、
  甚至伪造 UI 快照把「看不见的按钮」说成可见。claim 只是占用，不是授权。

这里做四件事：
  1. 独立 token：首次启动生成 `runtime/agent-token.txt`（32 字节 hex，权限尽量收紧）；
  2. **默认拒绝**：所有 `/agent/*` 必须带 `X-Agent-Token`（或 Bearer），否则 401；
  3. `/agent/ui-snapshot` 额外校验本机 UI 来源；该 HTTP 入口目前仍拒绝写入；
  4. 界面通过 Gradio 同会话回调更新状态，Agent token 不注入页面。
"""
from __future__ import annotations

import hmac
import os
import secrets
from pathlib import Path
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from .instance import _port

ROOT = Path(__file__).resolve().parent.parent.parent
TOKEN_PATH = ROOT / "runtime" / "agent-token.txt"
_HEADER = "x-agent-token"


def token() -> str:
    """读/建 token（不打印、不进日志）。"""
    try:
        if TOKEN_PATH.is_file():
            value = TOKEN_PATH.read_text(encoding="utf-8").strip()
            if len(value) >= 32:
                return value
        TOKEN_PATH.parent.mkdir(parents=True, exist_ok=True)
        value = secrets.token_hex(32)
        TOKEN_PATH.write_text(value + "\n", encoding="utf-8")
        if os.name == "nt":
            try:
                import subprocess
                subprocess.run(["icacls", str(TOKEN_PATH), "/inheritance:r",
                                "/grant:r", f"{os.environ.get('USERNAME', '')}:F"],
                               capture_output=True, timeout=10)
            except Exception:
                pass
        return value
    except OSError:
        # 极端情况：盘只读 → 用进程内 token（重启失效，但绝不裸奔）
        global _EPHEMERAL
        try:
            return _EPHEMERAL
        except NameError:
            _EPHEMERAL = secrets.token_hex(32)  # type: ignore[name-defined]
            return _EPHEMERAL  # type: ignore[name-defined]


def _presented(headers) -> str:
    raw = headers.get(_HEADER) or headers.get("authorization") or ""
    raw = raw.strip()
    if raw.lower().startswith("bearer "):
        raw = raw[7:].strip()
    return raw


def check(headers) -> bool:
    presented = _presented(headers)
    if not presented:
        return False
    return hmac.compare_digest(presented, token())


def loopback_origin(request) -> bool:
    """同源：请求来自本机(loopback) 且 Origin 也是本机地址。"""
    from urllib.parse import urlparse
    headers = request.headers
    origin = (headers.get("origin") or headers.get("referer") or "").strip()
    if not origin:
        return False
    host = (urlparse(origin).hostname or "").lower()
    if host not in ("127.0.0.1", "localhost", "::1"):
        return False
    peer = getattr(getattr(request, "client", None), "host", "") or ""
    return peer in ("127.0.0.1", "::1", "localhost", "")


def require(request) -> None:
    from fastapi import HTTPException
    if not check(request.headers):
        raise HTTPException(status_code=401, detail="unauthorized: missing or invalid X-Agent-Token")
    if str(request.scope.get("path", "")).endswith("/agent/ui-snapshot") and not loopback_origin(request):
        raise HTTPException(status_code=403, detail={"error": "ui-snapshot 只接受本机界面上报",
            "origin": (request.headers.get("origin") or "")[:60],
            "peer": getattr(getattr(request, "client", None), "host", "?"),
            "path": str(request.scope.get("path", ""))})
