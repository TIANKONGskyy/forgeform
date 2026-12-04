"""Prefetch official Ollama model blobs before the local service is installed."""
from __future__ import annotations
import argparse
from concurrent.futures import ThreadPoolExecutor, wait
import hashlib
import http.client
import json
import re
import shutil
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from tools.fetch_model import _fetch_range
from tools.network_route import urlopen

REGISTRY = 'https://registry.ollama.ai'


def _manifest(model):
    match = re.fullmatch(r'([a-z0-9][a-z0-9._-]*)(?::([a-zA-Z0-9][a-zA-Z0-9._-]*))?', model)
    if not match:
        raise ValueError('该模型名称暂不支持预下载')
    name, tag = match.group(1), match.group(2) or 'latest'
    base = f'{REGISTRY}/v2/library/{name}'
    req = urllib.request.Request(base + '/manifests/' + tag, headers={'User-Agent': 'ForgeForm'})
    with urlopen(req, timeout=20) as response:
        data = json.loads(response.read(1024 * 1024))
    layers = [data.get('config')] + data.get('layers', [])
    if not layers or len(layers) > 32:
        raise ValueError('模型清单无效')
    found = {}
    for layer in layers:
        digest, size = layer.get('digest', ''), layer.get('size')
        if not re.fullmatch(r'sha256:[0-9a-f]{64}', digest) or type(size) is not int or not 0 < size <= 100_000_000_000:
            raise ValueError('模型文件标识无效')
        found[digest] = {'digest': digest, 'size': size, 'url': base + '/blobs/' + digest}
    return list(found.values())


def _sha256(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def _download_blob(item, dest, min_chunk_size=16 << 20):
    """Resume digest-addressed ranges; verify the full SHA-256 before publish."""
    size, digest = item['size'], item['digest'][7:]
    parts = dest.parent / (dest.name + '.parts')
    if parts.is_symlink() or getattr(parts, 'is_junction', lambda: False)():
        raise ValueError('模型分片目录是链接')
    parts.mkdir(exist_ok=True)
    count = min(4, max(1, (size + min_chunk_size - 1) // min_chunk_size))
    chunk = (size + count - 1) // count
    stop = threading.Event()
    def worker(i):
        start = i * chunk; end = min(start + chunk - 1, size - 1)
        part = parts / f'{i:03d}'
        if part.is_symlink() or getattr(part, 'is_junction', lambda: False)():
            raise ValueError('模型分片是链接')
        last = None
        for attempt in range(3):
            try:
                _fetch_range(item['url'], start, end, part, stop, total=size)
                return
            except (OSError, ValueError, RuntimeError) as exc:
                last = exc
                time.sleep(min(attempt + 1, 2))
        raise RuntimeError(f'模型分片下载失败：{last}')
    start_time = time.monotonic()
    initial = sum((parts / f'{i:03d}').stat().st_size for i in range(count) if (parts / f'{i:03d}').is_file())
    with ThreadPoolExecutor(max_workers=count) as pool:
        pending = {pool.submit(worker, i) for i in range(count)}
        previous = -1
        while pending:
            done, pending = wait(pending, timeout=1)
            for future in done:
                future.result()
            current = sum((parts / f'{i:03d}').stat().st_size for i in range(count) if (parts / f'{i:03d}').is_file())
            percent = min(100.0, current * 100 / size)
            if int(percent // 5) != previous:
                speed = max(0, current - initial) / max(time.monotonic() - start_time, .1) / 1024**2
                print(f'{percent:.1f}% {current/1024**2:.1f}/{size/1024**2:.1f} MB {speed:.2f} MB/s ({dest.name})', flush=True)
                previous = int(percent // 5)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=dest.parent, prefix='.ollama-assemble-', delete=False) as out:
            temporary = Path(out.name)
            for i in range(count):
                with (parts / f'{i:03d}').open('rb') as segment:
                    shutil.copyfileobj(segment, out, length=1024 * 1024)
        if temporary.stat().st_size != size or _sha256(temporary) != digest:
            # Full checksum is authoritative even when the server has no ETag.
            for i in range(count):
                (parts / f'{i:03d}').unlink(missing_ok=True)
            raise RuntimeError('对话模型文件校验失败，已丢弃损坏分片')
        temporary.replace(dest)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    for i in range(count):
        (parts / f'{i:03d}').unlink(missing_ok=True)
    try:
        parts.rmdir()
    except OSError:
        pass


def prefetch(models, cache):
    cache.mkdir(parents=True, exist_ok=True)
    for leftover in cache.glob('.ollama-assemble-*'):
        if leftover.is_file() and not leftover.is_symlink():
            leftover.unlink()
    entries = {}
    for model in models:
        for item in _manifest(model):
            entries[item['digest']] = item
    def download(item):
        dest = cache / item['digest'].replace(':', '-')
        if dest.exists() and (dest.stat().st_size != item['size'] or _sha256(dest) != item['digest'][7:]):
            dest.unlink()
        print('预下载对话模型文件 ' + item['digest'][:19], flush=True)
        if not dest.exists():
            _download_blob(item, dest)
        if _sha256(dest) != item['digest'][7:]:
            dest.unlink(missing_ok=True)
            raise RuntimeError('对话模型文件校验失败')
    with ThreadPoolExecutor(max_workers=min(3, len(entries))) as pool:
        list(pool.map(download, entries.values()))
    marker = cache / 'prepared.json'
    tmp = cache / 'prepared.json.tmp'
    tmp.write_text(json.dumps({'models': models, 'blobs': list(entries)}, ensure_ascii=False), encoding='utf-8')
    tmp.replace(marker)
    print('对话模型文件预下载完成，等待后台服务登记。', flush=True)


def register(models, cache):
    marker = cache / 'prepared.json'
    data = json.loads(marker.read_text(encoding='utf-8'))
    if data.get('models') != models or not isinstance(data.get('blobs'), list):
        raise ValueError('预下载记录不匹配')
    for digest in data['blobs']:
        if not isinstance(digest, str) or not re.fullmatch(r'sha256:[0-9a-f]{64}', digest):
            raise ValueError('模型文件标识无效')
        path = cache / digest.replace(':', '-')
        conn = http.client.HTTPConnection('127.0.0.1', 11434, timeout=600)
        try:
            conn.request('HEAD', '/api/blobs/' + digest)
            response = conn.getresponse(); response.read()
            if response.status not in (200, 404):
                raise RuntimeError(f'Ollama 文件查询失败：HTTP {response.status}')
            exists = response.status == 200
        finally:
            conn.close()
        if not exists:
            if not path.is_file() or _sha256(path) != digest[7:]:
                raise ValueError('预下载文件缺失或校验失败')
            conn = http.client.HTTPConnection('127.0.0.1', 11434, timeout=600)
            try:
                with path.open('rb') as f:
                    conn.request('POST', '/api/blobs/' + digest, body=f,
                                 headers={'Content-Length': str(path.stat().st_size)})
                    response = conn.getresponse(); response.read()
                    if response.status != 201:
                        raise RuntimeError(f'Ollama 文件登记失败：HTTP {response.status}')
            finally:
                conn.close()
        path.unlink(missing_ok=True)
    marker.unlink(missing_ok=True)
    print('预下载文件已登记到本地 Ollama。', flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--cache', required=True, type=Path)
    parser.add_argument('--model', action='append', required=True)
    parser.add_argument('--register', action='store_true')
    args = parser.parse_args()
    try:
        (register if args.register else prefetch)(args.model, args.cache)
        return 0
    except (OSError, ValueError, RuntimeError, TypeError, KeyError, urllib.error.URLError) as exc:
        print('对话模型预下载不可用：' + str(exc), flush=True)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
