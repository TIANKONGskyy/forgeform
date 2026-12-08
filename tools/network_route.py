"""Application-scoped DNS-over-HTTPS fallback for public download hosts.

Only used after the system resolver fails. HTTPS still authenticates the
original hostname; this does not install a certificate or alter system DNS.
"""
from __future__ import annotations

import http.client
import ipaddress
import json
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

_DOMAINS = ('github.com', 'githubusercontent.com', 'huggingface.co',
            'hf-mirror.com', 'hf-api.gitee.com')
_RESOLVERS = ('https://cloudflare-dns.com/dns-query', 'https://dns.google/resolve')
_cache = {}
_lock = threading.Lock()


def _allowed(host):
    host = host.lower().rstrip('.')
    return any(host == domain or host.endswith('.' + domain) for domain in _DOMAINS)


def resolve_doh(host):
    """Return verified public IPv4 addresses or an empty list; cache briefly."""
    if not _allowed(host):
        return []
    now = time.monotonic()
    with _lock:
        cached = _cache.get(host)
        if cached and cached[0] > now:
            return list(cached[1])
    query = urllib.parse.urlencode({'name': host, 'type': 'A'})
    for endpoint in _RESOLVERS:
        request = urllib.request.Request(endpoint + '?' + query,
            headers={'Accept': 'application/dns-json', 'User-Agent': 'ForgeForm/1.0'})
        try:
            with urllib.request.urlopen(request, timeout=4) as response:
                data = json.loads(response.read(65536))
            if data.get('Status') != 0:
                continue
            addresses = []
            for answer in data.get('Answer', []):
                if answer.get('type') != 1:
                    continue
                ip = ipaddress.ip_address(answer.get('data', ''))
                if ip.version == 4 and ip.is_global:
                    addresses.append(str(ip))
            if addresses:
                with _lock:
                    _cache[host] = (now + 60, addresses)
                return addresses
        except (OSError, ValueError, TypeError, KeyError):
            continue
    return []


class _FallbackConnection(http.client.HTTPSConnection):
    def connect(self):
        try:
            return super().connect()
        except socket.gaierror as original:
            if self._tunnel_host or not _allowed(self.host):
                raise
            for address in resolve_doh(self.host):
                sock = None
                try:
                    sock = self._create_connection((address, self.port), self.timeout, self.source_address)
                    # Preserve normal trust-chain and hostname checks, including SNI.
                    self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
                    return
                except (OSError, ValueError):
                    if sock is not None:
                        sock.close()
            raise original


class _FallbackHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        # ★ 2026-12-08：这里原来传了 `check_hostname=self._check_hostname`。
        #   已安装的 4.6.16 上跑 `bootstrap --auto-update` 实测 100% 失败：
        #       AttributeError: '_FallbackHTTPSHandler' object has no attribute '_check_hostname'
        #   而且本机复现出更糟的一面：该属性即使存在也常常是 None，
        #   于是 do_open 会把 `check_hostname=None` 原样传给 HTTPSConnection ——
        #   连接对象不认这个参数。两个方向都炸，所以只传 context。
        return self.do_open(_FallbackConnection, req, context=self._context)


def urlopen(request, timeout=30):
    """Normal urllib first; retry DNS errors for supported HTTPS downloads."""
    try:
        return urllib.request.urlopen(request, timeout=timeout)
    except urllib.error.URLError as exc:
        url = request.full_url if isinstance(request, urllib.request.Request) else str(request)
        parsed = urllib.parse.urlsplit(url)
        if (not isinstance(exc.reason, socket.gaierror) or parsed.scheme != 'https'
                or not parsed.hostname or not _allowed(parsed.hostname)):
            raise
        proxies = urllib.request.getproxies()
        if (proxies.get('https') or proxies.get('all')) and not urllib.request.proxy_bypass(parsed.hostname):
            raise
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _FallbackHTTPSHandler())
        return opener.open(request, timeout=timeout)
