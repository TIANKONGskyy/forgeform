# -*- coding: utf-8 -*-
"""铸想 ForgeForm 的 MCP 服务器（stdio，2026-12-06）。

把 `agent/tools.json` 里注册表生成的动作，暴露成 MCP 工具；调用转发到
`POST /agent/act`，所以和界面走**同一条 dispatch**（人与 Agent 能力一致、分层约束不变）。

用法（在支持 MCP 的客户端里）：
    {
      "mcpServers": {
        "forgeform": {
          "command": "D:\\\\ForgeForm-oss\\\\.venv\\\\Scripts\\\\python.exe",
          "args": ["D:\\\\ForgeForm-oss\\\\tools\\\\forgeform_mcp.py"],
          "env": {"FORGEFORM_URL": "http://127.0.0.1:7860"}
        }
      }
    }

工具调用示例（MCP tools/call）：
    {"name": "actions__build_3d", "arguments": {}}
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = os.environ.get("FORGEFORM_PORT", "7860")
BASE = os.environ.get("FORGEFORM_URL", f"http://127.0.0.1:{PORT}").rstrip("/")
AGENT_ID = os.environ.get("FORGEFORM_AGENT_ID", f"mcp-{os.getpid()}")
UA = {"User-Agent": "ForgeForm-MCP/1.0", "Content-Type": "application/json"}


def _http(path: str, payload: dict | None = None, timeout: float = 900) -> dict:
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(BASE + path, data=data, headers=UA,
                                 method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as exc:
        body = exc.read().decode(errors="replace")
        try:
            return json.loads(body)
        except json.JSONDecodeError:
            return {"ok": False, "error": body[:400], "status": exc.code}


def load_tools() -> list[dict]:
    """优先读本地生成的 tools.json；没有就现从 /agent/actions 取。"""
    p = ROOT / "agent" / "tools.json"
    if p.is_file():
        return json.loads(p.read_text(encoding="utf-8"))["tools"]
    acts = _http("/agent/actions").get("actions", [])
    return [{"name": a["id"].replace(".", "__"), "action": a["id"], "label": a["label"],
             "description": a["label"], "parameters": {"type": "object", "properties": {}}} for a in acts]


def mcp_tool(t: dict) -> dict:
    return {
        "name": t["name"],
        "description": (t.get("description") or t.get("label") or "") +
                       f"（区域 {t.get('region', '')}；状态与可见性见 forgeform_state）",
        "inputSchema": t.get("parameters") or {"type": "object", "properties": {}},
    }


def call_tool(name: str, arguments: dict) -> str:
    tools = {t["name"]: t for t in load_tools()}
    t = tools.get(name)
    if not t:
        return json.dumps({"ok": False, "error": f"未知工具 {name}；先调 forgeform_state / tools/list"}, ensure_ascii=False)
    if t.get("action") == "__state":
        return json.dumps(_http("/agent/state"), ensure_ascii=False)
    resp = _http("/agent/act", {"action": t["action"], "args": arguments or {},
                                "actor": AGENT_ID})
    return json.dumps(resp, ensure_ascii=False)


def _send(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main() -> int:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        mid = msg.get("id")
        method = msg.get("method", "")
        params = msg.get("params") or {}
        try:
            if method == "initialize":
                result = {"protocolVersion": params.get("protocolVersion", "2025-06-18"),
                          "capabilities": {"tools": {"listChanged": False}},
                          "serverInfo": {"name": "forgeform", "version": "1.0"}}
            elif method == "notifications/initialized":
                continue
            elif method == "tools/list":
                result = {"tools": [mcp_tool(t) for t in load_tools()] +
                                   [{"name": "forgeform_state", "description": "铸想当前状态（阶段、可见按钮、产物、焦点）",
                                     "inputSchema": {"type": "object", "properties": {}}}]}
            elif method == "tools/call":
                name = params.get("name", "")
                if name == "forgeform_state":
                    out = json.dumps(_http("/agent/state"), ensure_ascii=False)
                else:
                    out = call_tool(name, params.get("arguments") or {})
                result = {"content": [{"type": "text", "text": out}], "isError": False}
            elif method == "ping":
                result = {}
            else:
                _send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"unknown method {method}"}})
                continue
            _send({"jsonrpc": "2.0", "id": mid, "result": result})
        except Exception as exc:                     # noqa: BLE001
            _send({"jsonrpc": "2.0", "id": mid,
                   "error": {"code": -32603, "message": f"{type(exc).__name__}: {exc}"}})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
