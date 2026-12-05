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


def fetch_one(mirror: str, cache: Path, name: str) -> Path:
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
    source = urlsplit(args.mirror)
    if source.scheme != 'https' or source.hostname != 'mirrors.aliyun.com' or not re.fullmatch(r'/pytorch-wheels/cu[0-9]+/', source.path):
        raise ValueError('不支持的 PyTorch 镜像地址')
    cache = Path(args.cache)
    cache.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(fetch_one, args.mirror, cache, name) for name in args.names]
        for future in futures:
            future.result()


if __name__ == '__main__':
    main()
