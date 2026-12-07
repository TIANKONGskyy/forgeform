"""Download release bytes from mirrors only after obtaining GitHub's digest."""
from __future__ import annotations

import hashlib
import json
import queue
import re
import threading
import time
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

from tools.network_route import urlopen
from tools.fetch_model import download_file
from tools.prefetch_ollama import _download_blob, _sha256
from backend.mirrors import gh_urls


def safe_extract(archive, destination):
    """Validate all paths before extracting, including Windows ambiguities."""
    with zipfile.ZipFile(archive) as z:
        seen = set()
        for entry in z.infolist():
            name = entry.filename.replace('\\', '/')
            parts = name.rstrip('/').split('/')
            mode = entry.external_attr >> 16
            if (not name or name.startswith('/') or any(not p or p.rstrip(' .') in ('', '..') or
                    p in ('.', '..') or ':' in p or p.endswith((' ', '.')) for p in parts)
                    or (mode & 0o170000) == 0o120000):
                raise ValueError('更新包包含不安全路径')
            key = '/'.join(parts).casefold()
            if key in seen:
                raise ValueError('更新包包含重复路径')
            seen.add(key)
        if sum(entry.file_size for entry in z.infolist()) > 2_000_000_000:
            raise ValueError('更新包解压体积异常')
        z.extractall(destination)


def release_metadata(repo, tag):
    if not re.fullmatch(r'v\d+(?:\.\d+){1,3}', tag):
        raise ValueError('更新版本号无效')
    name = f'forgeform-{tag}.zip'
    expected_url = f'https://github.com/{repo}/releases/download/{tag}/{name}'
    req = urllib.request.Request(f'https://api.github.com/repos/{repo}/releases/tags/{tag}',
                                 headers={'User-Agent': 'ForgeForm-updater', 'Accept': 'application/vnd.github+json'})
    with urlopen(req, timeout=20) as response:
        data = json.loads(response.read(2_000_000))
    asset = next((a for a in data.get('assets', []) if a.get('name') == name), None)
    if data.get('tag_name') != tag or not asset:
        raise ValueError('官方发布清单缺少对应版本的更新包')
    digest, size = asset.get('digest'), asset.get('size')
    if (asset.get('browser_download_url') != expected_url or
        not isinstance(digest, str) or not re.fullmatch(r'sha256:[0-9a-f]{64}', digest) or
        type(size) is not int or not 1_000_000 <= size <= 500_000_000):
        raise ValueError('官方发布清单缺少有效的更新包校验信息')
    return expected_url, size, digest


def rank_sources(sources, size, seconds=4):
    """Probe a small range concurrently; unknown sources retain configured order."""
    results = queue.Queue()
    end = min(size - 1, 65535)
    def probe(source):
        started = time.monotonic()
        try:
            req = urllib.request.Request(source, headers={'User-Agent': 'ForgeForm-updater',
                                          'Range': f'bytes=0-{end}'})
            with urlopen(req, timeout=seconds) as response:
                if response.status != 206 or response.headers.get('Content-Range') != f'bytes 0-{end}/{size}':
                    return
                data = response.read(end + 1)
            if len(data) == end + 1:
                results.put((source, len(data) / max(time.monotonic() - started, .001)))
        except (OSError, ValueError):
            return
    for source in sources:
        threading.Thread(target=probe, args=(source,), daemon=True).start()
    deadline = time.monotonic() + seconds
    scores = {}
    while len(scores) < len(sources):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            source, score = results.get(timeout=remaining)
            scores[source] = score
        except queue.Empty:
            break
    return sorted(sources, key=lambda source: -scores.get(source, -1))



def _codeload_source(repo: str, tag: str, cache) -> Path | None:
    """回退：从 codeload 拉该 tag 的源码包（资产主机不可达时）。"""
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    dest = cache / f'codeload-{tag}.zip'
    if dest.is_file() and dest.stat().st_size > 1024:
        return dest
    urls = [
        f'https://codeload.github.com/{repo}/zip/refs/tags/{tag}',
        f'https://gh-proxy.com/https://codeload.github.com/{repo}/zip/refs/tags/{tag}',
        f'https://ghfast.top/https://codeload.github.com/{repo}/zip/refs/tags/{tag}',
    ]
    for url in urls:
        try:
            print('改用 codeload 源码包：' + url.split('/')[2], flush=True)
            req = urllib.request.Request(url, headers={'User-Agent': 'ForgeForm-launcher'})
            tmp = dest.with_suffix('.part')
            with urlopen(req, timeout=60) as r, open(tmp, 'wb') as f:
                while True:
                    buf = r.read(262144)
                    if not buf:
                        break
                    f.write(buf)
            if tmp.stat().st_size > 1024:
                tmp.replace(dest)
                return dest
            tmp.unlink(missing_ok=True)
        except Exception:                        # noqa: BLE001
            continue
    return None


def fetch(repo, tag, cache):
    url, size, digest = release_metadata(repo, tag)
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    if cache.is_symlink() or getattr(cache, 'is_junction', lambda: False)():
        raise ValueError('更新缓存不能是链接')
    sources = gh_urls(url)
    def destination(source):
        key = hashlib.sha256(source.encode()).hexdigest()[:16]
        return cache / f'{digest[7:]}-{key}.zip'
    for source in sources:
        dest = destination(source)
        if dest.is_symlink() or getattr(dest, 'is_junction', lambda: False)():
            raise ValueError('更新缓存文件不安全')
        if dest.is_file() and dest.stat().st_size == size and _sha256(dest) == digest[7:]:
            return dest
    for source in rank_sources(sources, size):
        # Separate per source; never splice bytes from different mirrors.
        dest = destination(source)
        if dest.exists():
            if dest.is_symlink() or not dest.is_file():
                raise ValueError('更新缓存文件不安全')
            if dest.stat().st_size == size and _sha256(dest) == digest[7:]:
                return dest
            dest.unlink()
        print('下载更新包：' + str(urllib.parse.urlsplit(source).hostname), flush=True)
        try:
            _download_blob({'url': source, 'size': size, 'digest': digest}, dest,
                           min_chunk_size=1 << 20)
            return dest
        except (OSError, ValueError, RuntimeError) as exc:
            print('并行下载不可用，尝试单连接：' + str(exc), flush=True)
        try:
            if download_file(source, dest, size, threads=1, retries=2):
                if _sha256(dest) == digest[7:]:
                    return dest
                dest.unlink(missing_ok=True)
                print('更新包校验失败，切换来源。', flush=True)
        except (OSError, ValueError, RuntimeError) as exc:
            print('更新来源失败：' + str(exc), flush=True)
    # 2026-12-07：资产主机（release-assets.githubusercontent.com）本机不可达，
    #   但 codeload 源码包可用 —— 更新只需要源码树，用它兜底。
    src_zip = _codeload_source(repo, tag, cache)
    if src_zip is not None:
        return src_zip
    raise RuntimeError('所有更新来源均不可用，已保留可续传数据')
