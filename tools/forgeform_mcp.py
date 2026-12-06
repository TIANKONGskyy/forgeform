# -*- coding: utf-8 -*-
"""铸想 ForgeForm 的 MCP 服务器（stdio，2026-12-06）。

只提供本机状态、当前选项、选择、活动记录和实例占用接口。
界面操作必须通过当前可用的选项提交。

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

工具调用示例：先调用 forgeform_choices，再调用 forgeform_choose。
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from urllib.parse import quote, urlencode, urlsplit
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = os.environ.get("FORGEFORM_PORT", "7860")
BASE = os.environ.get("FORGEFORM_URL", f"http://127.0.0.1:{PORT}").rstrip("/")
AGENT_ID = os.environ.get("FORGEFORM_AGENT_ID", f"mcp-{os.getpid()}")
UA = {"User-Agent": "ForgeForm-MCP/1.0", "Content-Type": "application/json"}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _http(path: str, payload: dict | None = None, timeout: float = 900) -> dict:
    parsed = urlsplit(BASE)
    if parsed.scheme != 'http' or parsed.hostname not in ('127.0.0.1', 'localhost', '::1'):
        raise ValueError('Agent 通道只连接本机铸想实例')
    token = os.environ.get('FORGEFORM_AGENT_TOKEN', '').strip()
    if not token:
        token_path = ROOT / 'runtime' / 'agent-token.txt'
        if token_path.is_file():
            token = token_path.read_text(encoding='utf-8').strip()
    if not token:
        raise RuntimeError('尚未找到本机 Agent 授权，请先启动铸想')
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(BASE + path, data=data, headers={**UA, 'X-Agent-Token': token},
                                 method="POST" if data is not None else "GET")
    try:
        with urllib.request.build_opener(_NoRedirect()).open(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as exc:
        body = exc.read().decode(errors="replace")
        try:
            error = json.loads(body)
            if isinstance(error, dict):
                return {'ok': False, 'status': exc.code, **error}
            return {'ok': False, 'status': exc.code, 'error': str(error)[:400]}
        except json.JSONDecodeError:
            return {"ok": False, "error": body[:400], "status": exc.code}


def call_tool(name: str, arguments: dict) -> str:
    args = arguments or {}
    scope = {key: str(args.get(key) or '') for key in ('session_id', 'project_id')}
    if name in ('forgeform_state', 'forgeform_choices', 'forgeform_choose') and not all(scope.values()):
        return json.dumps({'ok': False, 'error': '请先选择界面会话和作品'}, ensure_ascii=False)
    query = '?' + urlencode(scope)
    if name == 'forgeform_state':
        resp = _http('/agent/state' + query)
    elif name == 'forgeform_choices':
        resp = _http('/agent/choices' + query)
    elif name == 'forgeform_sessions':
        resp = _http('/agent/sessions')
    elif name == 'forgeform_activity':
        resp = _http('/agent/activity')
    elif name == 'forgeform_claim':
        resp = _http('/agent/claim', {'agent_id': AGENT_ID})
    elif name == 'forgeform_release':
        resp = _http('/agent/release', {'agent_id': AGENT_ID})
    elif name == 'forgeform_command_status':
        command_id = str(args.get('command_id') or '')
        if not command_id:
            return json.dumps({'ok': False, 'error': '缺少 command_id'}, ensure_ascii=False)
        resp = _http('/agent/commands/' + quote(command_id, safe=''))
    elif name == 'forgeform_choose':
        resp = _http('/agent/choose', {'choice': args.get('choice', ''),
                                       'payload': args.get('payload') or {}, 'actor': AGENT_ID, **scope})
    else:
        return json.dumps({'ok': False, 'error': f'未知工具 {name}；先查看当前选项'}, ensure_ascii=False)
    return json.dumps(resp, ensure_ascii=False)


def choice_tools() -> list[dict]:
    empty = {'type': 'object', 'properties': {}, 'additionalProperties': False}
    tools = [{'name': n, 'description': d, 'inputSchema': empty} for n, d in (
        ('forgeform_sessions', '读取当前可连接的本机界面会话'),
        ('forgeform_activity', '读取用户及 Agent 的操作和结果'),
        ('forgeform_claim', '连接并占用本机铸想实例'),
        ('forgeform_release', '释放当前本机铸想实例'))]
    scope = {'session_id': {'type': 'string'}, 'project_id': {'type': 'string'}}
    for name, description in (('forgeform_state', '读取指定界面的当前状态'),
                              ('forgeform_choices', '读取指定界面的可选按钮和参数')):
        tools.append({'name': name, 'description': description,
                      'inputSchema': {'type': 'object', 'properties': scope,
                                      'required': ['session_id', 'project_id'], 'additionalProperties': False}})
    tools.append({'name': 'forgeform_choose', 'description': '从当前选项中选择一步，先展开所需菜单',
                  'inputSchema': {'type': 'object', 'properties': {
                      'choice': {'type': 'string'}, 'payload': {'type': 'object'}, **scope},
                      'required': ['choice', 'session_id', 'project_id'], 'additionalProperties': False}})
    tools.append({'name': 'forgeform_command_status', 'description': '查询选择步骤的实际完成、失败或排队状态',
                  'inputSchema': {'type': 'object', 'properties': {'command_id': {'type': 'string'}},
                                  'required': ['command_id'], 'additionalProperties': False}})
    return tools


def _send(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main() -> int:
    # MCP stdio is UTF-8, including when Windows pipes default to a legacy code page.
    if hasattr(sys.stdin, 'reconfigure'):
        sys.stdin.reconfigure(encoding='utf-8')
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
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
                result = {"tools": choice_tools()}
            elif method == "tools/call":
                name = params.get("name", "")
                out = call_tool(name, params.get("arguments") or {})
                result = {"content": [{"type": "text", "text": out}],
                          "isError": json.loads(out).get('ok') is False}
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
