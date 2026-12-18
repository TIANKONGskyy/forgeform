"""Fetch pinned Windows CUDA wheels with the application's resumable downloader."""
from __future__ import annotations

import argparse
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import re
import sys
from urllib.parse import quote, urlsplit
import zipfile

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from tools.fetch_model import download_file


_ALLOWED_MIRRORS = {
    'download.pytorch.org': r'/whl/cu[0-9]+/',
    'mirror.sjtu.edu.cn': r'/pytorch-wheels/cu[0-9]+/',
    'mirrors.aliyun.com': r'/pytorch-wheels/cu[0-9]+/',
}


def _validate_mirror(mirror: str) -> None:
    """只允许三个已知 HTTPS PyTorch 轮子源，防止把任意 URL 当下载源。"""
    source = urlsplit(mirror)
    pattern = _ALLOWED_MIRRORS.get(source.hostname or '')
    if source.scheme != 'https' or not pattern or not re.fullmatch(pattern, source.path):
        raise ValueError('不支持的 PyTorch 镜像地址')


def fetch_one(mirror: str, cache: Path, name: str) -> Path:
    _validate_mirror(mirror)
    if not re.fullmatch(r'(?:torch|torchvision)-[0-9.]+\+cu[0-9]+-cp[0-9]+-cp[0-9]+-win_amd64\.whl', name):
        raise ValueError('无效的 PyTorch 安装包名称')
    dest = cache / name
    url = mirror.rstrip('/') + '/' + quote(name, safe='')
    print(f'开始下载 {name}', flush=True)
    # 心跳：大文件下载时每 10 秒打一行已写字节，
    # 否则安装器的空闲看门狗会把正常下载当成卡死。
    stop = threading.Event()
    def _beat():
        while not stop.wait(10):
            # Downloads are written into part files until assembly finishes;
            # the final destination is therefore not a progress counter.
            print(f'下载任务仍在运行：{name}；下载进度请看上方百分比', flush=True)
    threading.Thread(target=_beat, daemon=True).start()
    try:
        if not download_file(url, dest, 0, threads=4, retries=2):
            raise RuntimeError(f'{name} 下载未完成，已保留可用断点')
    finally:
        stop.set()
    print(f'正在验证安装包 {name}，请稍候', flush=True)
    try:
        with zipfile.ZipFile(dest) as archive:
            bad = archive.testzip()
            if bad:
                raise ValueError('安装包损坏：' + bad)
    except (zipfile.BadZipFile, EOFError, ValueError):
        # This file is an application-owned cache, not an installed package.
        dest.unlink(missing_ok=True)
        raise RuntimeError(f'{name} 校验失败，可重新下载')
    print(f'安装包已验证：{name}', flush=True)
    return dest


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--cache', required=True)
    parser.add_argument('--mirror', required=True)
    parser.add_argument('names', nargs=2)
    args = parser.parse_args()
    # 2026-12-18（邮箱 #167 后续）：之前只允许阿里云；但 rank_sources 实测官方
    # 56MB/s、SJTU 35MB/s、阿里云 0.06MB/s，于是官方/SJTU 被这里拒绝后只能落到
    # 阿里云，2.4GB 轮子极慢。现在允许三个已知 HTTPS 源，让 rank_sources 的
    # 实测排序真正生效。
    _validate_mirror(args.mirror)
    cache = Path(args.cache)
    cache.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(fetch_one, args.mirror, cache, name) for name in args.names]
        for future in futures:
            future.result()


if __name__ == '__main__':
    main()
