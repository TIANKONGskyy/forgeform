# -*- coding: utf-8 -*-
"""P0-A 创作套件本地服务（stdlib HTTP，无额外依赖）。

启动：python tools/suite_server.py   （默认 127.0.0.1:7870）
接口契约见 outputs/audit/2026-12-18/vision/P0A-UI-CONTRACT.md
"""
from __future__ import annotations

import json
import mimetypes
import os
import socket
import sys
import threading
import time
import traceback
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .store import SuiteError
from .service import SuiteService

REPO_ROOT = Path(__file__).resolve().parents[2]
UI_DIR = REPO_ROOT / "ui" / "suite"
MAX_BODY = 32 * 1024 * 1024
DEFAULT_PORT = int(os.environ.get("FORGEFORM_SUITE_PORT", "7870"))


class SuiteHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, service: SuiteService, ui_dir: Path):
        self.service = service
        self.ui_dir = ui_dir
        super().__init__(addr, SuiteHandler)


class SuiteHandler(BaseHTTPRequestHandler):
    server_version = "ForgeFormSuite/5.22"

    # ── 基础响应 ──────────────────────────────────────────────────
    def log_message(self, fmt, *args):  # noqa: A003
        # 请求日志太吵；只保留错误（由 _send_error 自己打印）
        return

    def _headers(self, status: int, ctype: str, length: int, extra: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()

    def _send_bytes(self, data: bytes, ctype: str = "application/octet-stream", status: int = 200,
                    extra: dict | None = None) -> None:
        self._headers(status, ctype, len(data), extra)
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, data: Any, status: int = 200) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self._send_bytes(body, "application/json; charset=utf-8", status)

    def _err(self, message: str, status: int = 400, **extra: Any) -> None:
        self._json({"ok": False, "error": message, **extra}, status)

    def _read_json(self) -> dict:
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except Exception:
            n = 0
        if n <= 0:
            return {}
        if n > MAX_BODY:
            raise SuiteError("请求体过大")
        raw = self.rfile.read(n)
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            raise SuiteError("请求不是有效 JSON")
        if not isinstance(data, dict):
            raise SuiteError("请求体需为 JSON 对象")
        return data

    # ── GET ───────────────────────────────────────────────────────
    def do_GET(self):  # noqa: N802
        try:
            parsed = urllib.parse.urlsplit(self.path)
            path = urllib.parse.unquote(parsed.path)
            if path.startswith("/api/"):
                return self._get_api(path, urllib.parse.parse_qs(parsed.query))
            return self._static(path)
        except SuiteError as exc:
            return self._err(str(exc), 400)
        except Exception:
            traceback.print_exc()
            return self._err("服务器内部错误", 500)

    def _get_api(self, path: str, query: dict | None = None) -> None:
        svc: SuiteService = self.server.service
        query = query or {}
        parts = [p for p in path.split("/") if p]
        # parts: ['api', ...]
        rest = parts[1:]
        if rest == ["health"]:
            return self._json(svc.health())
        if rest == ["ops"]:
            return self._json(svc.ops_specs())
        if rest == ["sources"]:
            data = svc.sources()
            for s in data.get("sources") or []:
                if s.get("preview"):
                    s["preview_url"] = ("/api/sources/preview?source_id=" +
                                        urllib.parse.quote(str(s["id"]), safe=""))
            return self._json(data)
        if rest == ["sources", "preview"]:
            source_id = (query.get("source_id") or [""])[0]
            if not source_id:
                raise SuiteError("缺少 source_id")
            src = svc.store.resolve_source(source_id)
            name = src.get("preview") or ""
            if not name:
                return self._err("该来源没有预览图", 404)
            base = Path(src["path"]).resolve()
            fp = (base / name).resolve()
            if not fp.is_relative_to(base) or not fp.is_file():
                return self._err("预览图不存在", 404)
            ctype = mimetypes.guess_type(fp.name)[0] or "image/png"
            return self._send_bytes(fp.read_bytes(), ctype)
        if rest == ["projects"]:
            return self._json(svc.projects())
        if len(rest) == 2 and rest[0] == "projects":
            return self._json(svc.project(rest[1]))
        if len(rest) == 5 and rest[0] == "projects" and rest[2] == "file":
            pid, vid, name = rest[1], rest[3], rest[4]
            fp = self.server.service.store.version_file(pid, vid, name)
            data = fp.read_bytes()
            ctype = "model/gltf-binary" if name.endswith(".glb") else "model/stl"
            extra = {"Content-Disposition": f'inline; filename="{pid}-{vid}-{name}"'}
            return self._send_bytes(data, ctype, extra=extra)
        if len(rest) == 4 and rest[0] == "projects" and rest[2] == "ref":
            fp = self.server.service.store.ref_file(rest[1], rest[3])
            ctype = mimetypes.guess_type(fp.name)[0] or "application/octet-stream"
            return self._send_bytes(fp.read_bytes(), ctype)
        return self._err("未知接口：" + path, 404)

    def _static(self, path: str) -> None:
        base = self.server.ui_dir.resolve()
        if path in ("", "/"):
            rel = "index.html"
        elif path == "/suite" or path == "/suite/":
            rel = "index.html"
        else:
            rel = path.lstrip("/")
        target = (base / rel).resolve()
        if not target.is_relative_to(base) or not target.is_file():
            return self._err("页面不存在：" + path, 404)
        ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if target.suffix.lower() in (".js", ".mjs"):
            ctype = "text/javascript; charset=utf-8"
        elif target.suffix.lower() == ".css":
            ctype = "text/css; charset=utf-8"
        elif target.suffix.lower() == ".html":
            ctype = "text/html; charset=utf-8"
        elif target.suffix.lower() == ".svg":
            ctype = "image/svg+xml"
        self._send_bytes(target.read_bytes(), ctype)

    # ── POST ──────────────────────────────────────────────────────
    def do_POST(self):  # noqa: N802
        try:
            parsed = urllib.parse.urlsplit(self.path)
            path = urllib.parse.unquote(parsed.path)
            parts = [p for p in path.split("/") if p]
            rest = parts[1:] if parts and parts[0] == "api" else []
            body = self._read_json()
            svc: SuiteService = self.server.service
            if rest == ["import"]:
                source_id = str(body.get("source_id") or body.get("source") or "")
                title = str(body.get("title") or "")
                if not source_id:
                    raise SuiteError("缺少 source_id")
                return self._json(svc.import_source(source_id, title))
            if len(rest) == 3 and rest[0] == "projects" and rest[2] == "op":
                op = str(body.get("op") or "")
                params = body.get("params") or {}
                if not isinstance(params, dict):
                    raise SuiteError("params 需为对象")
                return self._json(svc.apply_op(rest[1], op, params))
            if len(rest) == 3 and rest[0] == "projects" and rest[2] == "agent":
                text = str(body.get("text") or "")
                image_b64 = body.get("image_base64")
                filename = str(body.get("filename") or "upload.png")
                return self._json(svc.agent_edit(rest[1], text, image_b64, filename))
            if len(rest) == 3 and rest[0] == "projects" and rest[2] == "restore":
                version = str(body.get("version") or "")
                return self._json(svc.restore(rest[1], version))
            return self._err("未知接口：" + path, 404)
        except SuiteError as exc:
            return self._err(str(exc), 400)
        except Exception as exc:
            traceback.print_exc()
            return self._err(f"服务器内部错误：{type(exc).__name__}: {exc}", 500)


def make_server(host: str = "127.0.0.1", port: int = DEFAULT_PORT, *,
                root: str | Path | None = None, ui_dir: str | Path | None = None) -> SuiteHTTPServer:
    svc = SuiteService(root=root)
    return SuiteHTTPServer((host, int(port)), svc, Path(ui_dir) if ui_dir else UI_DIR)


def _health(url: str) -> bool:
    try:
        req = urllib.request.Request(url.rstrip("/") + "/api/health", headers={"User-Agent": "ForgeFormSuite/health"})
        with urllib.request.urlopen(req, timeout=1.2) as r:
            data = json.loads(r.read().decode("utf-8"))
            return bool(data.get("ok"))
    except Exception:
        return False


def ensure_background(port: int = DEFAULT_PORT, host: str = "127.0.0.1",
                      root: str | Path | None = None) -> bool:
    """确保套件服务在后台运行（ForgeForm 启动时调用）；已在运行则返回 False。"""
    if os.environ.get("FORGEFORM_NO_SUITE_BG"):
        return False
    if _health(f"http://{host}:{port}"):
        return False
    if not UI_DIR.is_dir():
        return False
    try:
        srv = make_server(host, port, root=root)
    except OSError:
        return False
    t = threading.Thread(target=srv.serve_forever, name="forgeform-suite", daemon=True)
    t.start()
    return True


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="铸想 ForgeForm · P0-A 创作套件")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--root", default=str(REPO_ROOT))
    args = ap.parse_args(argv)
    try:
        srv = make_server(args.host, args.port, root=args.root)
    except OSError as exc:
        print(f"[suite] 端口 {args.port} 占用或无法监听：{exc}", flush=True)
        if _health(f"http://{args.host}:{args.port}"):
            print(f"[suite] 已有服务在运行：http://{args.host}:{args.port}/", flush=True)
            return 0
        return 1
    print(f"[suite] 铸想创作套件 http://{args.host}:{args.port}/  (root={args.root})", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
