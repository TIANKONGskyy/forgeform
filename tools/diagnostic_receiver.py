"""Write-only diagnostic receiver. Put a TLS proxy in front for remote access.

Run: FORGEFORM_DIAGNOSTICS_TOKEN=<secret> python tools/diagnostic_receiver.py
The upload token authenticates submission only; it grants no retrieval endpoint.
"""
from __future__ import annotations

import argparse
import hmac
import json
import os
import re
import secrets
import sys
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.diagnostic_summary import CONDITIONS, LOG_NAMES, STAGES, PACKAGES, ERRORS

MAX_BODY = 16 * 1024
MAX_REPORTS = 10000
ALLOWED_CONDITIONS = frozenset(name for name, _ in CONDITIONS)


def validate_report(data):
    """Rebuild the object from allowed fields; reject extra or malformed data."""
    if not isinstance(data, dict):
        raise ValueError('invalid report fields')
    fmt = data.get('format')
    expected = {'format', 'version', 'files_checked', 'conditions'} | ({'installation'} if fmt == 2 else set())
    if set(data) != expected:
        raise ValueError('invalid report fields')
    version, files, conditions = data['version'], data['files_checked'], data['conditions']
    if type(fmt) is not int or fmt not in (1, 2):
        raise ValueError('unsupported report format')
    if not isinstance(version, str) or (version and not re.fullmatch(r'\d+(?:\.\d+){1,3}', version)):
        raise ValueError('invalid version')
    if not isinstance(files, list) or len(files) > len(LOG_NAMES) or any(not isinstance(x, str) or x not in LOG_NAMES for x in files) or len(set(files)) != len(files):
        raise ValueError('invalid files')
    if not isinstance(conditions, dict) or any(k not in ALLOWED_CONDITIONS or type(v) is not int or not 0 <= v <= 100000 for k, v in conditions.items()):
        raise ValueError('invalid conditions')
    result = {'format': fmt, 'version': version, 'files_checked': files, 'conditions': conditions}
    if fmt == 2:
        item = data['installation']
        required = {'stage', 'state', 'package', 'last_error'}
        if not isinstance(item, dict) or set(item) not in (required, required | {'source'}):
            raise ValueError('invalid installation fields')
        if (item['stage'] not in (*STAGES.values(), 'unknown') or
            item['state'] not in ('waiting', 'running', 'done', 'failed', 'unknown') or
            item['package'] not in (*PACKAGES, '') or item['last_error'] not in (*ERRORS, '') or
            item.get('source', 'unknown') not in ('aliyun', 'official', 'unknown')):
            raise ValueError('invalid installation values')
        result['installation'] = dict(item)
    return result


def make_server(host, port, directory, token):
    if not isinstance(token, str) or len(token) < 32 or not token.isascii():
        raise ValueError('upload token must be at least 32 ASCII characters')
    directory = Path(directory).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    write_lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass  # Do not persist client IPs, URLs, or request headers.

        def reply(self, code, body):
            encoded = json.dumps(body, ensure_ascii=True).encode('utf-8')
            self.send_response(code)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def do_POST(self):
            if self.path != '/v1/diagnostics':
                return self.reply(404, {'error': 'not found'})
            auth = self.headers.get('Authorization', '')
            if not hmac.compare_digest(auth.encode('utf-8'), ('Bearer ' + token).encode('ascii')):
                return self.reply(401, {'error': 'unauthorized'})
            if self.headers.get('Transfer-Encoding') or len(self.headers.get_all('Content-Length', [])) != 1:
                return self.reply(400, {'error': 'transfer encoding unsupported'})
            try:
                length = int(self.headers.get('Content-Length', ''))
                if not 0 < length <= MAX_BODY:
                    return self.reply(413, {'error': 'invalid body size'})
                self.connection.settimeout(15)
                raw = self.rfile.read(length)
                if len(raw) != length:
                    raise ValueError('incomplete body')
                report = validate_report(json.loads(raw.decode('utf-8')))
            except (ValueError, UnicodeError, OSError, TimeoutError):
                return self.reply(400, {'error': 'invalid report'})
            try:
                with write_lock:
                    full = sum(1 for _ in directory.glob('*.json')) >= MAX_REPORTS
                    if not full:
                        report_id = secrets.token_hex(16)
                        record = {'received_at': datetime.now(timezone.utc).isoformat(), 'report': report}
                        with (directory / (report_id + '.json')).open('x', encoding='utf-8') as f:
                            json.dump(record, f, ensure_ascii=True, separators=(',', ':'))
            except OSError:
                return self.reply(500, {'error': 'storage unavailable'})
            if full:
                return self.reply(507, {'error': 'storage full'})
            return self.reply(201, {'id': report_id})

    return ThreadingHTTPServer((host, port), Handler)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=18761)
    parser.add_argument('--directory', type=Path, default=Path.home() / 'ForgeFormDiagnostics')
    args = parser.parse_args()
    server = make_server(args.host, args.port, args.directory, os.environ.get('FORGEFORM_DIAGNOSTICS_TOKEN', ''))
    print(f'Diagnostic receiver listening on {args.host}:{server.server_port}', flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
