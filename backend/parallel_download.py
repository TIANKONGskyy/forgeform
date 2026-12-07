# -*- coding: utf-8 -*-
"""并行下载器：单文件分片 + 多文件并发，尽量跑满本地带宽（2026-12-07）。

为什么需要：实测这台机器单连接只有 0.2–2 MB/s（镜像限速），而多连接并起来
可以叠加。这里提供三种能力：
  1. `download(url, dest)`           单文件，按 Content-Length 切 N 片并发 Range
  2. `download_many(pairs)`          多文件同时下（总连接数受 concurrency 控制）
  3. `pick_source(urls)`             多源探测：先并发测速，再选最快的那个

设计约束：
  * 服务器不支持 Range（没有 Accept-Ranges / 返回 200）→ 自动退回单连接；
  * 任何一片失败只重试该片，不重下整个文件；
  * 全部写在 `<dest>.part` 上，全部完成才 rename，避免半成品被当成成品。
"""
from __future__ import annotations

import concurrent.futures as cf
import os
import socket
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, Iterable

UA = {"User-Agent": "Mozilla/5.0 ForgeForm/1.0"}
CHUNK = 256 * 1024


def _head(url: str, timeout: float = 15) -> tuple[int, int, bool]:
    """返回 (status, size, supports_range)。"""
    req = urllib.request.Request(url, headers={**UA, "Range": "bytes=0-0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            size = int(r.headers.get("Content-Range", "/0").split("/")[-1] or 0)
            if not size:
                size = int(r.headers.get("Content-Length") or 0)
            return getattr(r, "status", 200), size, size > 1
    except urllib.error.HTTPError as exc:
        return exc.code, 0, False
    except (urllib.error.URLError, socket.timeout, TimeoutError):
        return 0, 0, False


def _fetch_range(url: str, start: int, end: int, dest: Path, retries: int = 3) -> int:
    """下载 [start, end] 并写入 dest 的对应偏移，返回字节数。"""
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={**UA, "Range": f"bytes={start}-{end}"})
            with urllib.request.urlopen(req, timeout=60) as r, open(dest, "r+b") as f:
                f.seek(start)
                got = 0
                while got < end - start + 1:
                    buf = r.read(CHUNK)
                    if not buf:
                        break
                    f.write(buf)
                    got += len(buf)
                if got:
                    return got
        except (urllib.error.URLError, socket.timeout, TimeoutError, OSError):
            time.sleep(1.0 * (attempt + 1))
    raise RuntimeError(f"分片失败 bytes={start}-{end}")


def download(url: str, dest: str | Path, *, parts: int = 8, workers: int = 8,
             log: Callable[[str], None] | None = None) -> dict:
    """单文件分片并行下载。返回 {ok, bytes, seconds, mbps, parts, ranged}。"""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    say = log or (lambda _m: None)
    status, size, ranged = _head(url)
    if status >= 400 or size <= 0:
        return {"ok": False, "error": f"HEAD {status} size={size}", "bytes": 0}
    tmp = dest.with_suffix(dest.suffix + ".part")
    t0 = time.perf_counter()
    if not ranged or size < 4 * 1048576:
        # 不支持 Range 或文件太小：单连接
        with open(tmp, "wb") as f, urllib.request.urlopen(
                urllib.request.Request(url, headers=UA), timeout=120) as r:
            total = 0
            while True:
                buf = r.read(CHUNK)
                if not buf:
                    break
                f.write(buf)
                total += len(buf)
        used_parts, ranged_used = 1, False
    else:
        parts = max(1, min(parts, size // (2 * 1048576) or 1))
        span = size // parts
        ranges = []
        for i in range(parts):
            start = i * span
            end = size - 1 if i == parts - 1 else (start + span - 1)
            ranges.append((start, end))
        with open(tmp, "wb") as f:
            f.truncate(size)
        say(f"分片下载 {parts} 段 / {size / 1048576:.1f} MB")
        with cf.ThreadPoolExecutor(max_workers=workers) as pool:
            futs = [pool.submit(_fetch_range, url, s, e, tmp) for s, e in ranges]
            total = sum(f.result() for f in cf.as_completed(futs))
        used_parts, ranged_used = parts, True
    got = tmp.stat().st_size
    if got < size * 0.99:
        return {"ok": False, "error": f"不完整 {got}/{size}", "bytes": got}
    os.replace(tmp, dest)
    el = max(time.perf_counter() - t0, 0.001)
    return {"ok": True, "bytes": got, "seconds": round(el, 2),
            "mbps": round((got / 1048576) / el, 2), "parts": used_parts, "ranged": ranged_used}


def download_many(pairs: Iterable[tuple[str, str | Path]], *, concurrency: int = 6,
                  parts: int = 8, log: Callable[[str], None] | None = None) -> list[dict]:
    """多个文件同时下（每个文件内部再分片），总连接数 = concurrency。

    pairs: [(url, dest), ...]
    """
    say = log or (lambda _m: None)
    pairs = list(pairs)
    # 每个文件的并发片数按文件数摊：6 个文件时每个 2 片，1 个文件时用满 8 片
    per_file = max(1, min(parts, concurrency // max(1, len(pairs)) or 1))
    results: list[dict] = [{} for _ in pairs]
    lock = threading.Lock()

    def one(idx: int, url: str, dest: str | Path) -> None:
        r = download(url, dest, parts=per_file, workers=per_file, log=say)
        r["dest"] = str(dest)
        with lock:
            results[idx] = r
        say(("完成 " if r.get("ok") else "失败 ") + str(dest))

    with cf.ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
        futs = [pool.submit(one, i, u, d) for i, (u, d) in enumerate(pairs)]
        for f in cf.as_completed(futs):
            f.result()
    return results


def pick_source(urls: list[str], *, sample: int = 512 * 1024,
                workers: int = 0) -> str | None:
    """并发测速，返回最快可用的 URL（都不行返回 None）。"""
    def speed(u: str) -> tuple[str, float]:
        t0 = time.perf_counter()
        got = 0
        try:
            req = urllib.request.Request(u, headers={**UA, "Range": f"bytes=0-{sample - 1}"})
            with urllib.request.urlopen(req, timeout=10) as r:
                while got < sample:
                    buf = r.read(65536)
                    if not buf:
                        break
                    got += len(buf)
        except Exception:                       # noqa: BLE001
            return u, 0.0
        el = max(time.perf_counter() - t0, 0.001)
        return u, (got / 1048576) / el if got >= sample // 2 else 0.0

    workers = workers or max(1, len(urls))
    with cf.ThreadPoolExecutor(max_workers=workers) as pool:
        rows = list(pool.map(speed, urls))
    rows.sort(key=lambda r: -r[1])
    return rows[0][0] if rows and rows[0][1] > 0 else None
