# -*- coding: utf-8 -*-
"""铸想 Agent 专用输入/输出接口（stdlib HTTP，默认 :7862）。

    POST /agent/run      同步执行，返回最终 output
    POST /agent/jobs     异步提交，返回 job_id
    GET  /agent/jobs/<id> 查任务
    GET  /agent/schema   输入/输出 JSON Schema
    GET  /agent/health

输入：
  {"goal": "...", "mode": "auto|chat|image|3d|office|website",
   "project": "可选历史组", "artifact": {"kind":"pptx", ...}}
输出：
  {"ok": true, "job_id": "...", "status": "done",
   "output": {"reply": "...", "artifacts": [...], "images": [...], "glb": "...",
              "project": {...}}}
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import hmac
from urllib.parse import urlsplit
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_JOBS: dict[str, dict] = {}
_LOCK = threading.Lock()
_TOKEN = os.environ.get("FORGEFORM_AGENT_TOKEN", "").strip()
_MAX_BODY = 4 * 1024 * 1024
_MAX_GOAL = 16000
_MAX_JOBS = 128
_MAX_ACTIVE = 4
_JOB_TTL = 3600
_ARTIFACTS = ("pptx", "docx", "xlsx", "website")

_INPUT_SCHEMA = {
    "type": "object",
    "required": ["goal"],
    "properties": {
        "goal": {"type": "string", "minLength": 1, "maxLength": _MAX_GOAL},
        "capability": {"type": "string"},
        "mode": {"type": "string",
                 "enum": ["auto", "chat", "image", "3d", "office", "website"]},
        "project": {"type": "string"},
        "artifact": {"type": "object"},
        "context": {"type": "object"},
    },
}
_OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "ok": {"type": "boolean"}, "job_id": {"type": "string"},
        "status": {"type": "string"},
        "output": {"type": "object", "properties": {
            "reply": {"type": "string"}, "artifacts": {"type": "array"},
            "images": {"type": "array"}, "glb": {"type": ["string", "null"]},
            "project": {"type": "object"}}},
        "error": {"type": "string"},
    },
}


def _chat(goal: str, project: str = "") -> dict:
    from backend import agent, agent_memory, project_manager
    from backend.conversation import ConversationManager
    c = ConversationManager()
    st = c.switch_project(project) if project else c.new_project()
    reply = agent.chat_reply(goal, st)
    c._append_conversation(st, "user", goal, reply)
    project_manager.save_project(st)
    agent_memory.record_turn(st.get("folder", ""), "assistant", reply)
    return {"reply": reply, "artifacts": [], "images": [], "glb": None, "project": st}


def _artifact(goal: str, mode: str, payload: dict | None) -> dict:
    from backend import agent_artifacts as A
    payload = dict(payload or {})
    kind = "website" if mode == "website" else payload.pop("kind", "pptx")
    fields = {"pptx": "slides", "docx": "paragraphs", "xlsx": "sheets", "website": "sections"}
    if not payload.get(fields[kind]) and not (kind == "docx" and payload.get("sections")):
        from backend import agent
        plan = agent._artifact_plan("make_" + kind, goal)["actions"][0]["args"]
        payload = {**plan, **{k: v for k, v in payload.items() if v}}
        if not payload.get(fields[kind]):
            raise ValueError("缺少可用的内容大纲")
    r = A.make(kind, payload)
    if r.get("ok"):
        return {"reply": f"已生成 {kind}：{r.get('path')}", "artifacts": [{
            "kind": kind, "path": r.get("path"), "files": r.get("files") or [r.get("path")]}],
            "images": [], "glb": None, "project": None}
    raise ValueError("产物生成失败")


def _validate(body, path):
    if not isinstance(body, dict):
        raise ValueError("请求体必须是 JSON 对象")
    if path == "/agent/cloud":
        if not all(isinstance(body.get(k, ""), str) and len(body.get(k, "")) <= 4096
                   for k in ("base_url", "model", "api_key")):
            raise ValueError("云端配置字段类型无效")
        if any(not isinstance(body.get(k, False), bool) for k in ("activate", "probe")):
            raise ValueError("activate 和 probe 必须是布尔值")
        url = urlsplit(body.get("base_url", ""))
        if (not url.hostname or url.username or url.password or url.query or url.fragment
                or url.scheme not in ("https", "http") or not body.get("model", "").strip()):
            raise ValueError("请输入有效的服务地址与模型")
        if url.scheme == "http" and url.hostname not in ("localhost", "127.0.0.1", "::1"):
            raise ValueError("非本机服务必须使用 HTTPS")
        return
    if path not in ("/agent/run", "/agent/jobs"):
        return
    for key, limit in (("goal", _MAX_GOAL), ("mode", 32), ("project", 255), ("capability", 64)):
        if not isinstance(body.get(key, ""), str) or len(body.get(key, "")) > limit:
            raise ValueError(f"{key} 必须是长度不超过 {limit} 的文本")
    if not body.get("goal", "").strip():
        raise ValueError("goal 不能为空")
    if body.get("mode", "auto").lower() not in _INPUT_SCHEMA["properties"]["mode"]["enum"]:
        raise ValueError("不支持的 mode")
    if not isinstance(body.get("context", {}), dict) or not isinstance(body.get("artifact", {}), dict):
        raise ValueError("artifact 和 context 必须是对象")
    project = body.get("project", "")
    if any(x in project for x in ("/", chr(92), ":", chr(0))) or project in (".", ".."):
        raise ValueError("项目名称无效")
    a = body.get("artifact", {})
    cap = body.get("capability", "").strip().lower()
    if a.get("kind", "pptx") not in _ARTIFACTS or (cap in _ARTIFACTS and a.get("kind", cap) != cap):
        raise ValueError("产物类型无效")
    for k in ("title", "subtitle", "tagline"):
        if not isinstance(a.get(k, ""), str):
            raise ValueError(f"{k} 需要文本")
    for k in ("slides", "paragraphs", "sections", "sheets"):
        rows = a.get(k, [])
        if not isinstance(rows, list) or len(rows)>512 or not all(
                isinstance(x, dict) or (k=="paragraphs" and isinstance(x,str)) for x in rows):
            raise ValueError(f"{k} 需要格式正确的数组")
    for sheet in a.get("sheets", []):
        rows = sheet.get("rows", [])
        if not isinstance(rows,list) or not all(isinstance(row,list) and all(
                isinstance(v,(str,int,float,bool,type(None))) for v in row) for row in rows):
            raise ValueError("表格数据需要二维数组")


def _prune_jobs():
    # Caller owns _LOCK. Never evict a job while it is running.
    cutoff = time.time() - _JOB_TTL
    for key in list(_JOBS):
        job = _JOBS[key]
        if job["status"] != "running" and job["updated"] < cutoff:
            del _JOBS[key]


def execute(body: dict) -> dict:
    try:
        _validate(body, "/agent/run")
    except ValueError as exc:
        return {"ok": False, "status": "failed", "error": str(exc)}
    goal = str(body.get("goal") or "").strip()
    cap = str(body.get("capability") or "").strip().lower()
    if not goal and not cap:
        return {"ok": False, "status": "failed", "error": "goal 或 capability 不能为空"}
    if cap in ("chat", "对话"):
        return {"ok": True, "status": "done", "output": _chat(goal or "你好", str(body.get("project") or ""))}
    if cap in _ARTIFACTS:
        mode = "office" if cap in ("pptx", "docx", "xlsx") else "website"
        art = dict(body.get("artifact") or {})
        art.setdefault("kind", cap)
        return {"ok": True, "status": "done", "output": _artifact(goal or cap, mode, art)}
    if not goal:
        return {"ok": False, "status": "failed", "error": "该能力还需要 goal"}
    mode = str(body.get("mode") or "auto").lower()
    project = str(body.get("project") or "")
    if mode == "chat":
        out = _chat(goal, project)
    elif mode in ("office", "website"):
        out = _artifact(goal, mode, body.get("artifact"))
    else:
        from backend.conversation import ConversationManager
        c = ConversationManager()
        st = c.switch_project(project) if project else c.new_project()
        res = c.handle_agent_turn(goal)
        if not res:
            out = _chat(goal, project)
        else:
            out = {"reply": res.get("reply") or "", "artifacts": res.get("artifacts") or [],
                   "images": res.get("images") or [], "glb": res.get("glb"),
                   "project": res.get("project")}
    return {"ok": True, "status": "done", "output": out}


def _run_job(job_id: str, body: dict) -> None:
    try:
        result = execute(body)
    except Exception as exc:
        result = {"ok": False, "status": "failed", "error": type(exc).__name__ + "：执行失败"}
    result["job_id"] = job_id
    with _LOCK:
        _JOBS[job_id] = {**result, "updated": time.time()}


class Handler(BaseHTTPRequestHandler):
    server_version = "ForgeFormAgent/1.0"

    def _send(self, code: int, data: dict) -> None:
        from tools.forgeform_agent import _redact
        raw = json.dumps(_redact("", data), ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _body(self) -> dict:
        if self.headers.get("Transfer-Encoding") or len(self.headers.get_all("Content-Length", [])) != 1:
            raise ValueError("需要 Content-Length")
        n = int(self.headers["Content-Length"])
        if n > _MAX_BODY:
            raise OverflowError
        if n <= 0:
            raise ValueError("需要 JSON 请求体")
        body = json.loads(self.rfile.read(n).decode("utf-8"))
        _validate(body, self.path)
        return body

    def _discard_body(self) -> None:
        """Drain a small/available request body before an early rejection.

        Windows can turn a close with unread request bytes into RST, which
        discards the 401/403/413 response before the client reads it.
        """
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if 0 < n <= _MAX_BODY + 1:
                self.connection.settimeout(0.05)
                self.connection.recv(min(n, 65536))
        except (OSError, ValueError):
            pass

    def _authorized(self) -> bool:
        raw = self.headers.get("X-Agent-Token") or ""
        if not raw:
            auth = self.headers.get("Authorization", "")
            if auth.lower().startswith("bearer "):
                raw = auth[7:].strip()
        return bool(_TOKEN and raw) and hmac.compare_digest(raw.encode(), _TOKEN.encode())

    def _trusted(self):
        port = self.server.server_port
        host = self.headers.get("Host", "").lower()
        origin = self.headers.get("Origin")
        return (host in {f"localhost:{port}", f"127.0.0.1:{port}"}
                and (origin is None or origin == "http://" + host))

    def do_GET(self) -> None:
        if not self._trusted():
            return self._send(403, {"ok": False, "error": "invalid origin"})
        # These two probes never include jobs, configuration or credentials.
        if self.path == "/__forgeform_id":
            return self._send(200, {"kind": "agent", "root": str(ROOT)})
        if self.path == "/agent/health":
            return self._send(200, {"ok": True, "service": "forgeform-agent", "auth_required": True})
        if not self._authorized():
            return self._send(401, {"ok": False, "error": "unauthorized"})
        if self.path == "/agent/schema":
            return self._send(200, {"ok": True, "input": _INPUT_SCHEMA, "output": _OUTPUT_SCHEMA})
        if self.path == "/agent/cloud":
            from backend import agent_cloud
            return self._send(200, agent_cloud.status())
        if self.path == "/agent/capabilities":
            from backend import capability_catalog
            return self._send(200, {"ok": True, "capabilities": capability_catalog.public()})
        if self.path.startswith("/agent/jobs/"):
            jid = self.path.rsplit("/", 1)[-1]
            with _LOCK:
                _prune_jobs()
                job = _JOBS.get(jid)
            if not job:
                return self._send(404, {"ok": False, "error": "job not found"})
            return self._send(200, job)
        return self._send(404, {"ok": False, "error": "not found"})

    def do_POST(self) -> None:
        if not self._trusted():
            self._discard_body()
            return self._send(403, {"ok": False, "error": "invalid origin"})
        if not self._authorized():
            self._discard_body()
            return self._send(401, {"ok": False, "error": "unauthorized"})
        try:
            body = self._body()
        except OverflowError:
            self._discard_body()
            return self._send(413, {"ok": False, "error": "请求体上限为 4 MB"})
        except (ValueError, RecursionError, TypeError):
            return self._send(400, {"ok": False, "error": "请检查 JSON 格式、参数类型和长度"})
        if self.path == "/agent/cloud":
            from backend import agent_cloud
            r = agent_cloud.configure(body.get("base_url", ""), body.get("model", ""),
                                      body.get("api_key", ""), activate=bool(body.get("activate", True)))
            if r.get("ok") and body.get("probe"):
                r["probe"] = agent_cloud.probe()
            return self._send(200 if r.get("ok") else 400, r)
        if self.path == "/agent/cloud/test":
            from backend import agent_cloud
            r = agent_cloud.probe()
            return self._send(200, r)
        if self.path == "/agent/cloud/off":
            from backend import agent_cloud
            return self._send(200, agent_cloud.use_local())
        if self.path == "/agent/jobs":
            jid = "job_" + uuid.uuid4().hex[:16]
            with _LOCK:
                _prune_jobs()
                if sum(v["status"] == "running" for v in _JOBS.values()) >= _MAX_ACTIVE:
                    return self._send(429, {"ok": False, "error": "任务队列已满"})
                while len(_JOBS) >= _MAX_JOBS:
                    old = next((k for k, v in _JOBS.items() if v["status"] != "running"), None)
                    if old is None:
                        return self._send(429, {"ok": False, "error": "任务队列已满"})
                    del _JOBS[old]
                _JOBS[jid] = {"ok": True, "status": "running", "job_id": jid,
                              "updated": time.time()}
            threading.Thread(target=_run_job, args=(jid, body), daemon=True).start()
            return self._send(202, {"ok": True, "status": "running", "job_id": jid})
        if self.path == "/agent/run":
            if not body.get("goal"):
                return self._send(400, {"ok": False, "error": "goal 不能为空"})
            try:
                result = execute(body)
            except ValueError:
                return self._send(422, {"ok": False, "error": "生成参数无效或缺少内容大纲"})
            except Exception as exc:
                return self._send(500, {"ok": False, "status": "failed",
                                        "error": type(exc).__name__ + "：执行失败"})
            result["job_id"] = "sync_" + uuid.uuid4().hex[:12]
            return self._send(200, result)
        return self._send(404, {"ok": False, "error": "not found"})

    def log_message(self, fmt, *args):
        pass  # Do not log URLs containing query parameters.


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=7862)
    ns = ap.parse_args()
    if ns.host not in ("localhost", "127.0.0.1"):
        ap.error("Agent API 仅接受本机连接")
    global _TOKEN
    if not _TOKEN:
        from backend.agent_ui.auth import token
        _TOKEN = token()
    if not _TOKEN:
        ap.error("无法初始化 Agent 授权")
    srv = ThreadingHTTPServer((ns.host, ns.port), Handler)
    print(f"[agent-api] http://{ns.host}:{ns.port}  token={'on' if _TOKEN else 'off'}", flush=True)
    srv.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
