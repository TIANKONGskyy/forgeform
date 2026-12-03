import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from backend import diagnostic_client
from backend.studio import Studio


def test_endpoint_requires_https_or_loopback():
    assert diagnostic_client.validate_endpoint('http://127.0.0.1:9000') == 'http://127.0.0.1:9000/v1/diagnostics'
    for endpoint in ('http://192.168.1.3:9000', 'https://user:pass@example.com', 'https://example.com/a?x=1'):
        with pytest.raises(ValueError):
            diagnostic_client.validate_endpoint(endpoint)


def test_manual_upload_only_sends_allowlisted_summary(tmp_path):
    seen = []
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            seen.append((self.path, self.headers.get('Authorization'), payload, self.headers.get('User-Agent')))
            self.send_response(201); self.end_headers(); self.wfile.write(b'{"id":"ok"}')
        def log_message(self, *args): pass
    server = HTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    app = Studio(tmp_path)
    app.job['logs'] = ['依赖安装仍在处理（已 30 秒无新输出）。 C:\\Users\\secret prompt text']
    try:
        with pytest.raises(ValueError): app.diagnostic_upload()
        app.diagnostic_enable({'enabled': True, 'endpoint': f'http://127.0.0.1:{server.server_port}', 'token': 'test-token'})
        assert not seen
        assert app.diagnostic_upload()['id'] == 'ok'
        assert seen[0][0] == '/v1/diagnostics'
        assert seen[0][1] == 'Bearer test-token'
        assert seen[0][3].startswith('ForgeForm/')
        assert 'secret' not in json.dumps(seen[0][2])
        assert seen[0][2]['conditions']['pip_no_output'] == 1
        app.diagnostic_enable({'enabled': False})
        with pytest.raises(ValueError): app.diagnostic_upload()
    finally:
        server.shutdown(); server.server_close(); thread.join()
