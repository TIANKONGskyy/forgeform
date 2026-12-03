"""Opt-in, manual upload of allowlisted diagnostics."""
from __future__ import annotations

import json
import urllib.request
from urllib.parse import urlsplit

from . import diagnostic_summary


def validate_endpoint(value: str) -> str:
    value = str(value or '').strip().rstrip('/')
    parts = urlsplit(value)
    if parts.username or parts.password or parts.query or parts.fragment or not parts.hostname:
        raise ValueError('请输入不含账号、查询参数或片段的接收地址')
    if parts.scheme != 'https' and not (parts.scheme == 'http' and parts.hostname in ('127.0.0.1', 'localhost', '::1')):
        raise ValueError('接收地址必须使用 HTTPS；本机测试可使用 HTTP 回环地址')
    if parts.path not in ('', '/v1/diagnostics'):
        raise ValueError('接收地址应为服务根地址或 /v1/diagnostics')
    return value if parts.path else value + '/v1/diagnostics'


def summary(root, lines, job=None):
    report = diagnostic_summary.collect(root)
    for key, value in diagnostic_summary.summarize_lines(lines).items():
        report['conditions'][key] = report['conditions'].get(key, 0) + value
    report['format'] = 2
    report['installation'] = diagnostic_summary.installation_snapshot(job or {'logs': lines})
    return report


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def upload(endpoint, token, report):
    endpoint = validate_endpoint(endpoint)
    if not isinstance(token, str) or not token or len(token) > 512 or any(ord(c) < 33 or ord(c) > 126 for c in token):
        raise ValueError('请输入有效的接收令牌')
    body = json.dumps(report, ensure_ascii=False).encode('utf-8')
    if len(body) > 16384:
        raise ValueError('诊断摘要过大')
    req = urllib.request.Request(endpoint, data=body, method='POST', headers={
        'Content-Type': 'application/json', 'Authorization': 'Bearer ' + token,
        'User-Agent': 'ForgeForm/3.43 diagnostic-client'})
    with urllib.request.build_opener(_NoRedirect()).open(req, timeout=15) as response:
        if response.status != 201:
            raise RuntimeError('接收服务未确认上传')
        result = json.loads(response.read(4096))
    return {'ok': True, 'id': str(result.get('id', ''))[:128]}
