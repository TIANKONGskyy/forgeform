"""Download the official, version-pinned Ollama installer through fallback sources."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from backend.mirrors import gh_urls
from boot.ff_boot import _download, _head
from tools.network_route import urlopen


def metadata():
    api = 'https://api.github.com/repos/ollama/ollama/releases/latest'
    errors = []
    for url in gh_urls(api):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'ForgeForm', 'Accept': 'application/vnd.github+json'})
            with urlopen(req, timeout=15) as response:
                data = json.loads(response.read(2_000_000))
            tag = data.get('tag_name', '')
            if not re.fullmatch(r'v[0-9][0-9A-Za-z.\-]*', tag):
                raise ValueError('无效版本')
            asset = next(a for a in data['assets'] if a.get('name') == 'OllamaSetup.exe')
            expected_url = f'https://github.com/ollama/ollama/releases/download/{tag}/OllamaSetup.exe'
            digest = asset.get('digest', '')
            if (asset.get('browser_download_url') != expected_url or
                    not re.fullmatch(r'sha256:[0-9a-f]{64}', digest) or
                    not isinstance(asset.get('size'), int) or not 1_000_000 <= asset['size'] <= 10_000_000_000):
                raise ValueError('官方发布信息不完整')
            return expected_url, asset['size'], digest[7:]
        except (OSError, ValueError, KeyError, TypeError, StopIteration) as exc:
            errors.append(type(exc).__name__)
    raise RuntimeError('无法读取 Ollama 官方版本信息，请检查网络：' + ', '.join(errors))


def sha256(path):
    digest = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def fetch(dest: Path):
    url, size, expected = metadata()
    for source in gh_urls(url):
        try:
            length, ranges = _head(source)
            if length != size:
                raise RuntimeError('来源文件大小不符或不可用')
            print('正在通过 ' + source.split('/')[2] + ' 下载 Ollama 安装包', flush=True)
            _download(source, dest, size, ranges, conns=8)
            if sha256(dest) != expected:
                dest.unlink(missing_ok=True)
                raise RuntimeError('安装包哈希不匹配')
            print('Ollama 安装包哈希校验通过', flush=True)
            return
        except (OSError, ValueError, RuntimeError) as exc:
            print('下载源不可用：' + str(exc), flush=True)
    raise RuntimeError('所有 Ollama 下载来源均失败，请检查网络后重试')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--dest', required=True)
    args = parser.parse_args()
    try:
        fetch(Path(args.dest))
        return 0
    except (OSError, ValueError, RuntimeError) as exc:
        print(str(exc), flush=True)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
