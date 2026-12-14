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
import traceback
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_JOBS: dict[str, dict] = {}
_LOCK = threading.Lock()
_TOKEN = os.environ.get("FORGEFORM_AGENT_TOKEN", "")

_INPUT_SCHEMA = {
    "type": "object",
    "required": ["goal"],
    "properties": {
        "goal": {"type": "string"},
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
    kind = {"office": "pptx", "website": "website"}.get(mode, "")
    if mode == "office":
        kind = payload.get("kind") or "pptx"
    if not kind:
        kind = "website" if "网站" in goal else "pptx"
    if not payload:
        try:
            from backend import agent as _agent
            action = {"make_website": "make_website", "pptx": "make_pptx",
                      "docx": "make_docx", "xlsx": "make_xlsx"}.get(kind, "make_pptx")
            payload = (_agent._artifact_plan(action, goal)["actions"][0]["args"])
        except Exception:
            payload = {"title": goal[:80], "slides": [{"title": "概述", "bullets": [goal]}],
                       "sections": [{"heading": "概述", "body": goal}]}
    r = A.make(kind, payload)
    if r.get("ok"):
        return {"reply": f"已生成 {kind}：{r.get('path')}", "artifacts": [{
            "kind": kind, "path": r.get("path"), "files": r.get("files") or [r.get("path")]}],
            "images": [], "glb": None, "project": None}
    return {"reply": f"生成失败：{r.get('error')}", "artifacts": [], "images": [],
            "glb": None, "project": None}


def execute(body: dict) -> dict:
    goal = str(body.get("goal") or "").strip()
    cap = str(body.get("capability") or "").strip().lower()
    if not goal and not cap:
        return {"ok": False, "status": "failed", "error": "goal 或 capability 不能为空"}
    if cap in ("chat", "对话"):
        return {"ok": True, "status": "done", "output": _chat(goal or "你好", str(body.get("project") or ""))}
    if cap in ("pptx", "docx", "xlsx", "website", "website"):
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
    except Exception as exc:                                  # noqa: BLE001
        result = {"ok": False, "status": "failed", "error": f"{type(exc).__name__}: {exc}",
                  "trace": traceback.format_exc()[-2000:]}
    result["job_id"] = job_id
    with _LOCK:
        _JOBS[job_id] = {**result, "updated": time.time()}


class Handler(BaseHTTPRequestHandler):
    server_version = "ForgeFormAgent/1.0"

    def _send(self, code: int, data: dict) -> None:
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0 or n > 4 * 1024 * 1024:
            return {}
        return json.loads(self.rfile.read(n).decode("utf-8", "replace") or "{}")

    def _authorized(self) -> bool:
        return not _TOKEN or self.headers.get("X-Agent-Token") == _TOKEN

    def do_GET(self) -> None:
        if self.path == "/agent/health":
            return self._send(200, {"ok": True, "service": "forgeform-agent"})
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
                job = _JOBS.get(jid)
            if not job:
                return self._send(404, {"ok": False, "error": "job not found"})
            return self._send(200, job)
        return self._send(404, {"ok": False, "error": "not found"})

    def do_POST(self) -> None:
        if not self._authorized():
            return self._send(401, {"ok": False, "error": "unauthorized"})
        try:
            body = self._body()
        except Exception as exc:                              # noqa: BLE001
            return self._send(400, {"ok": False, "error": f"invalid json: {exc}"})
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
                _JOBS[jid] = {"ok": True, "status": "running", "job_id": jid,
                              "updated": time.time()}
            threading.Thread(target=_run_job, args=(jid, body), daemon=True).start()
            return self._send(202, {"ok": True, "status": "running", "job_id": jid})
        if self.path == "/agent/run":
            if not body.get("goal"):
                return self._send(400, {"ok": False, "error": "goal 不能为空"})
            try:
                result = execute(body)
            except Exception as exc:                          # noqa: BLE001
                return self._send(500, {"ok": False, "status": "failed",
                                        "error": f"{type(exc).__name__}: {exc}"})
            result["job_id"] = "sync_" + uuid.uuid4().hex[:12]
            return self._send(200, result)
        return self._send(404, {"ok": False, "error": "not found"})

    def log_message(self, fmt, *args):
        print("[agent-api] " + fmt % args, flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=7862)
    ns = ap.parse_args()
    srv = ThreadingHTTPServer((ns.host, ns.port), Handler)
    print(f"[agent-api] http://{ns.host}:{ns.port}  token={'on' if _TOKEN else 'off'}", flush=True)
    srv.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
