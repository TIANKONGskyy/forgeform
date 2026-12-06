import json

from tools import forgeform_mcp as mcp


def test_only_choice_protocol_is_exposed(monkeypatch):
    calls = []
    monkeypatch.setattr(mcp, '_http', lambda path, payload=None: calls.append((path, payload)) or {'ok': True})
    names = {item['name'] for item in mcp.choice_tools()}
    assert {'forgeform_choices', 'forgeform_choose', 'forgeform_activity'} <= names
    assert 'actions__build_3d' not in names
    mcp.call_tool('forgeform_choose', {'choice': 'gen_image', 'payload': {},
                                       'session_id': 'session-1', 'project_id': 'project-1'})
    assert calls[0][0] == '/agent/choose'
    assert calls[0][1]['choice'] == 'gen_image'
    assert calls[0][1]['session_id'] == 'session-1'
    assert calls[0][1]['project_id'] == 'project-1'
    assert json.loads(mcp.call_tool('actions__build_3d', {}))['ok'] is False
    assert len(calls) == 1


def test_agent_key_never_sent_to_remote_host(monkeypatch):
    monkeypatch.setattr(mcp, 'BASE', 'http://example.com')
    monkeypatch.setenv('FORGEFORM_AGENT_TOKEN', 'test-secret')
    try:
        mcp._http('/agent/state')
    except ValueError:
        pass
    else:
        raise AssertionError('remote Agent URL must be rejected')


def test_agent_key_is_not_forwarded_by_redirect(monkeypatch):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread

    received = []

    class Destination(BaseHTTPRequestHandler):
        def do_GET(self):
            received.append(self.headers.get('X-Agent-Token'))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    destination = ThreadingHTTPServer(('127.0.0.1', 0), Destination)

    class Redirect(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(302)
            self.send_header('Location', f'http://127.0.0.1:{destination.server_port}/')
            self.end_headers()

        def log_message(self, *args):
            pass

    source = ThreadingHTTPServer(('127.0.0.1', 0), Redirect)
    threads = [Thread(target=server.serve_forever, daemon=True) for server in (source, destination)]
    for thread in threads:
        thread.start()
    try:
        monkeypatch.setattr(mcp, 'BASE', f'http://127.0.0.1:{source.server_port}')
        monkeypatch.setenv('FORGEFORM_AGENT_TOKEN', 'test-secret')
        assert mcp._http('/agent/state')['status'] == 302
        assert received == []
    finally:
        for server in (source, destination):
            server.shutdown()
            server.server_close()
        for thread in threads:
            thread.join()
