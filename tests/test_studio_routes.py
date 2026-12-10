# -*- coding: utf-8 -*-
"""Studio 本地 HTTP 路由的接线测试（2026-12-08）。

为什么加这一层（真实事故）
--------------------------
v4.6.20 的 `/api/uninstall` 写成了

    studio.start_job('卸载铸想', lambda: studio.uninstall_full(post_data))

而 `do_POST` 里解析出来的变量叫 `data` —— `post_data` 从头到尾没定义过。
后果：界面点「一键卸载」→ 后台任务一启动就 `NameError` → 任务立刻失败，
安装目录 18 GB 一样没少，用户看到的是"点了没反应 / 报错，东西还在"。

这类错误**语法检查、单元测试全都不报**：lambda 体只在真正执行时才求值。
所以这里直接起一个真的 `make_server` 监听端口，用 HTTP 打进去，
把"路由 → 请求体 → 后台任务"这一整条接线跑通。
"""
from __future__ import annotations

import json
import threading
import time
import urllib.request

from backend import studio as studio_mod


def _start_studio(tmp_path, monkeypatch, fake_name, fake):
    """起一个临时安装目录的 Studio + 真 HTTP 服务，返回 (server, studio, 端口)。"""
    root = tmp_path / 'install'
    root.mkdir()
    (root / 'VERSION').write_text('9.9.9', encoding='utf-8')
    (root / 'app.py').write_text('', encoding='utf-8')
    st = studio_mod.Studio(root=str(root))
    monkeypatch.setattr(studio_mod.Studio, fake_name, fake)
    server = studio_mod.make_server(st, port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, st, server.server_port


def _post(port, path, payload, token):
    req = urllib.request.Request(
        f'http://127.0.0.1:{port}{path}',
        data=json.dumps(payload).encode(),
        headers={'Content-Type': 'application/json', 'X-Studio-Token': token},
        method='POST')
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode('utf-8'))


def test_uninstall_route_forwards_request_body(tmp_path, monkeypatch):
    """POST /api/uninstall 必须把请求体原样交给 uninstall_full（不能 NameError）。"""
    seen = {}
    lock = threading.Lock()

    def fake_uninstall(self, data=None):
        with lock:
            seen.update(data or {})
        return {'ok': True, 'message': 'fake'}

    server, st, port = _start_studio(tmp_path, monkeypatch, 'uninstall_full', fake_uninstall)
    try:
        res = _post(port, '/api/uninstall', {'remove_ollama_models': True}, st.token)
        assert res.get('ok') is not False
        for _ in range(100):
            with lock:
                if seen:
                    break
            time.sleep(0.05)
    finally:
        server.shutdown()
        server.server_close()
    assert seen == {'remove_ollama_models': True}, f'请求体没有传到卸载逻辑：{seen!r}'


def test_purge_route_forwards_scope(tmp_path, monkeypatch):
    """同一段路由器里的兄弟分支（/api/purge）也要保住 scoped 参数。"""
    seen = {}

    def fake_purge(self, scope='all'):
        seen['scope'] = scope
        return {'ok': True}

    server, st, port = _start_studio(tmp_path, monkeypatch, 'purge', fake_purge)
    try:
        _post(port, '/api/purge', {'scope': 'models'}, st.token)
        for _ in range(100):
            if seen:
                break
            time.sleep(0.05)
    finally:
        server.shutdown()
        server.server_close()
    assert seen.get('scope') == 'models'
