import http.client
import io
import json
import socket
import ssl
import urllib.error
import urllib.request

import pytest

from tools import network_route as route


def test_doh_uses_public_answers_and_caches(monkeypatch):
    route._cache.clear()
    calls = []
    body = {'Status': 0, 'Answer': [{'type': 1, 'data': '127.0.0.1'},
                                   {'type': 1, 'data': '8.8.8.8'}]}
    def request(req, timeout):
        calls.append(req.full_url)
        return io.BytesIO(json.dumps(body).encode())
    monkeypatch.setattr(urllib.request, 'urlopen', request)
    assert route.resolve_doh('github.com') == ['8.8.8.8']
    assert route.resolve_doh('github.com') == ['8.8.8.8']
    assert len(calls) == 1
    assert route.resolve_doh('github.com.attacker.example') == []


def test_dns_fallback_keeps_original_hostname_for_tls(monkeypatch):
    monkeypatch.setattr(http.client.HTTPSConnection, 'connect', lambda self: (_ for _ in ()).throw(socket.gaierror()))
    monkeypatch.setattr(route, 'resolve_doh', lambda host: ['8.8.8.8'])
    seen = {}
    class Context:
        def wrap_socket(self, sock, server_hostname):
            seen['hostname'] = server_hostname
            return sock
    connection = route._FallbackConnection('github.com')
    connection._context = Context()
    connection._create_connection = lambda address, *args: seen.update(address=address) or object()
    connection.connect()
    assert seen['hostname'] == 'github.com'
    assert seen['address'] == ('8.8.8.8', 443)


def test_certificate_errors_never_trigger_dns_fallback(monkeypatch):
    monkeypatch.setattr(urllib.request, 'urlopen', lambda *a, **kw: (_ for _ in ()).throw(
        urllib.error.URLError(ssl.SSLCertVerificationError('invalid'))))
    monkeypatch.setattr(route, 'resolve_doh', lambda host: pytest.fail('must not bypass TLS errors'))
    with pytest.raises(urllib.error.URLError):
        route.urlopen('https://github.com/example')


def test_configured_proxy_is_not_bypassed(monkeypatch):
    monkeypatch.setattr(urllib.request, 'urlopen', lambda *a, **kw: (_ for _ in ()).throw(
        urllib.error.URLError(socket.gaierror('unresolved'))))
    monkeypatch.setattr(urllib.request, 'getproxies', lambda: {'https': 'http://proxy:8080'})
    monkeypatch.setattr(urllib.request, 'proxy_bypass', lambda host: False)
    monkeypatch.setattr(urllib.request, 'build_opener', lambda *a: pytest.fail('must respect configured proxy'))
    with pytest.raises(urllib.error.URLError):
        route.urlopen('https://github.com/example')


def test_dns_failure_retries_same_request_with_scoped_handler(monkeypatch):
    request = urllib.request.Request('https://huggingface.co/org/model/resolve/main/file',
                                     headers={'Range': 'bytes=0-99'})
    monkeypatch.setattr(urllib.request, 'urlopen', lambda *a, **kw: (_ for _ in ()).throw(
        urllib.error.URLError(socket.gaierror('unresolved'))))
    monkeypatch.setattr(urllib.request, 'getproxies', lambda: {})
    sentinel = object()
    class Opener:
        def open(self, actual, timeout):
            assert actual is request and actual.get_header('Range') == 'bytes=0-99'
            return sentinel
    monkeypatch.setattr(urllib.request, 'build_opener', lambda *handlers: Opener())
    assert route.urlopen(request) is sentinel


def test_single_file_installer_includes_network_route():
    import zipfile
    from pathlib import Path
    from tools.make_setup_bat import build_payload
    root = Path(__file__).resolve().parents[1]
    with zipfile.ZipFile(io.BytesIO(build_payload(root / 'boot'))) as archive:
        assert archive.read('network_route.py') == (root / 'tools' / 'network_route.py').read_bytes()
