"""Install the official Windows CLI runtime without launching Ollama's GUI."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from backend.mirrors import gh_urls
from tools.network_route import urlopen
from tools.fetch_model import download_file


def metadata():
    api = 'https://api.github.com/repos/ollama/ollama/releases/latest'
    # Obtain the checksum only from GitHub's authenticated HTTPS origin;
    # mirrors may serve the bytes, but may not supply their own trust anchor.
    for source in (api,):
        try:
            req = urllib.request.Request(source, headers={'User-Agent': 'ForgeForm', 'Accept': 'application/vnd.github+json'})
            with urlopen(req, timeout=15) as response:
                release = json.loads(response.read(2_000_000))
            tag = release.get('tag_name', '')
            if not re.fullmatch(r'v[0-9][0-9A-Za-z.\-]*', tag):
                continue
            name = 'ollama-windows-amd64.zip'
            asset = next(a for a in release['assets'] if a.get('name') == name)
            url = f'https://github.com/ollama/ollama/releases/download/{tag}/{name}'
            digest = asset.get('digest', '')
            size = asset.get('size')
            if (asset.get('browser_download_url') == url and re.fullmatch(r'sha256:[0-9a-f]{64}', digest)
                    and type(size) is int and 1_000_000 <= size <= 10_000_000_000):
                return url, size, digest[7:]
        except (OSError, ValueError, KeyError, TypeError, StopIteration):
            continue
    raise RuntimeError('无法获取 Ollama 官方运行时版本信息')


def sha256(path):
    digest = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def fetch(cache):
    url, size, expected = metadata()
    cache.mkdir(parents=True, exist_ok=True)
    archive = cache / ('ollama-' + expected + '.zip')
    if archive.is_file():
        if archive.stat().st_size == size and sha256(archive) == expected:
            return archive
        archive.unlink()
    for source in gh_urls(url):
        try:
            print('下载 Ollama 运行时：' + urllib.parse.urlsplit(source).hostname, flush=True)
            if not download_file(source, archive, size, threads=8):
                continue
            if sha256(archive) != expected:
                archive.unlink(missing_ok=True)
                raise RuntimeError('运行时校验和不匹配')
            return archive
        except (OSError, ValueError, RuntimeError) as exc:
            print('下载源失败：' + str(exc), flush=True)
    raise RuntimeError('Ollama 运行时下载失败，保留可验证的断点供重试')


def install(archive, destination):
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if (destination / 'ollama.exe').is_file():
        return
    if destination.exists():
        raise RuntimeError('Ollama 运行时目录已存在但不完整，请检查后重试')
    with tempfile.TemporaryDirectory(prefix='.ollama-unpack-', dir=destination.parent) as tmp:
        stage = Path(tmp) / 'runtime'
        stage.mkdir()
        with zipfile.ZipFile(archive) as z:
            for entry in z.infolist():
                name = entry.filename.replace('\\', '/')
                parts = name.split('/')
                mode = entry.external_attr >> 16
                if (name.startswith('/') or any(p in ('.', '..') or ':' in p for p in parts)
                        or (mode & 0o170000) == 0o120000):
                    raise ValueError('运行时压缩包包含不安全路径')
            z.extractall(stage)
        if not (stage / 'ollama.exe').is_file():
            raise RuntimeError('运行时压缩包缺少 ollama.exe')
        os.replace(stage, destination)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--cache', type=Path, required=True)
    parser.add_argument('--dest', type=Path, required=True)
    args = parser.parse_args()
    try:
        install(fetch(args.cache), args.dest)
        print('Ollama 后台运行时已就绪', flush=True)
        return 0
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile) as exc:
        print('Ollama 运行时安装失败：' + str(exc), flush=True)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
