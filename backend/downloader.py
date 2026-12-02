# -*- coding: utf-8 -*-
"""并行下载引擎（2026-11-27）。

为什么要自己写
--------------
装铸想要拉十几个大文件（3D 权重 4.7 GB、贴图 6.4 GB、ComfyUI 便携版 1.5 GB…）。
原来的做法是一个接一个、单连接下载：
- 单连接在国内到 HF 常常只有 2–5 MB/s，而家用/机房带宽能到 30–50 MB/s
- 一次只下一个文件 → 前面的小文件把后面大文件的等待时间拉长

这个引擎做三件事：
1. **多文件并发**：同时下 N 个文件（默认 6）
2. **单文件多连接**：支持 Range 的服务器上，一个文件切成 M 段并发（默认 4）
3. **镜像回落 + 整块续传**：每个文件可给多个镜像；`.part` 已完成块记在 sidecar，
   中断重跑只补未完成的块（2026-11-28 实测：之前是假续传，每次都从 0 下）

设计取舍
--------
- 用 `requests` + ThreadPool（不引 aiohttp，少一个依赖）
- 分块写同一个文件用 `seek + write`，互不覆盖（不需要拼接临时文件）
- 失败只重试当前块，不整文件重来
- 所有路径先写 `.part`，校验 size/sha256 通过后才改名（半成品永远不会冒充成品）

CLI
---
    python -m backend.downloader --manifest m.json --workers 6 --conns 4

manifest 格式（tools/bootstrap_models.py 里生成）：
    [{"name": "hunyuan3d-v2-1", "url": "...", "mirrors": ["..."],
      "dest": "D:/ComfyUI-New/.../model", "size": 4700000000, "sha256": "..."}]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Callable

import requests

CHUNK = 1 << 20                 # 1 MB
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) forgeform-dl/1.0"}
DEFAULT_WORKERS = 6             # 同时下几个文件
DEFAULT_CONNS = 4               # 每个文件几条连接
RETRIES = 3


# ───────────────────────── 统计 ─────────────────────────

class Meter:
    """全局速度表：总字节、当前速度、峰值速度。"""

    def __init__(self):
        self._lock = threading.Lock()
        self.bytes = 0
        self.t0 = time.time()
        self.samples: list[tuple[float, int]] = []
        self.peak = 0.0

    def add(self, n: int) -> None:
        with self._lock:
            self.bytes += n

    def mbps(self, window: float = 10.0) -> float:
        # window 必须 ≥ 采样间隔（进度回调 1s、CLI 5s），否则窗口里只剩一个点算不出速度

        now = time.time()
        with self._lock:
            self.samples.append((now, self.bytes))
            self.samples = [(t, b) for t, b in self.samples if now - t <= window]
            if len(self.samples) < 2:
                return 0.0
            t0, b0 = self.samples[0]
            dt = now - t0
            if dt <= 0:
                return 0.0
            v = (self.bytes - b0) / dt / 1024 / 1024
            self.peak = max(self.peak, v)
            return v

    def total_mbps(self) -> float:
        dt = max(0.001, time.time() - self.t0)
        v = self.bytes / dt / 1024 / 1024
        self.peak = max(self.peak, v)
        return v


# ───────────────────────── 单文件 ─────────────────────────

def _head(url: str, timeout: float = 20) -> tuple[int, bool, str]:
    """返回 (size, 是否支持 Range, etag)。拿不到 size 返回 -1。"""
    try:
        r = requests.head(url, headers=UA, timeout=timeout, allow_redirects=True)
        if r.status_code >= 400:
            return -1, False, ""
        size = int(r.headers.get("Content-Length") or -1)
        ranges = (r.headers.get("Accept-Ranges") or "").lower() == "bytes"
        return size, ranges, r.headers.get("ETag") or ""
    except Exception:
        return -1, False, ""


def _safe_replace(src: Path, dst: Path, tries: int = 6, wait: float = 0.8) -> None:
    """Atomically publish without ever replacing an independently created file."""
    last = None
    for i in range(tries):
        try:
            os.link(src, dst)  # same-directory hard link fails if dst exists
            src.unlink()
            return
        except FileExistsError:
            raise
        except PermissionError as e:
            last = e
            time.sleep(wait * (i + 1))
    raise PermissionError(f"改名失败（{tries} 次）：{last}")


def _sidecar_path(part: Path) -> Path:
    return part.with_suffix(part.suffix + ".json")


def _load_spans(part: Path, size: int) -> dict[tuple[int, int], int]:
    """读回 {块: 已写到的绝对偏移}；size 不一致（换了文件）就作废。"""
    try:
        d = json.loads(_sidecar_path(part).read_text(encoding="utf-8"))
        if int(d.get("size", -1)) != size:
            return {}
        out = {}
        for s, e, pos in d.get("spans") or []:
            out[(int(s), int(e))] = int(pos)
        return out
    except Exception:
        return {}


def _save_spans(part: Path, size: int, state: dict) -> None:
    try:
        _sidecar_path(part).write_text(
            json.dumps({"size": size, "spans": [[s, e, pos] for (s, e), pos in sorted(state.items())]}),
            encoding="utf-8")
    except Exception:
        pass


def _range_worker(url: str, dest: Path, start: int, end: int, meter: Meter,
                  stop: threading.Event, progress: dict,
                  state: dict | None = None, key: tuple[int, int] | None = None,
                  etag: str = "", total: int = 0) -> int:
    """下载 [start, end] 区间，写进 dest 的同一偏移。返回写入字节数。

    state/key 用于"秒级续传"：每写一块就把当前绝对偏移记进 state，后台线程负责落盘。
    """
    written = 0
    for attempt in range(1, RETRIES + 1):
        if stop.is_set():
            return written
        try:
            headers = dict(UA)
            if end > 0 or start > 0:
                headers["Range"] = f"bytes={start}-{end if end > 0 else ''}"
            if etag:
                headers["If-Match"] = etag
            with requests.get(url, headers=headers, stream=True, timeout=(20, 60)) as r:
                if etag and r.headers.get("ETag", "").strip() != etag:
                    raise RuntimeError("文件标识发生变化")
                if "Range" in headers:
                    expected_end = end if end > 0 else total - 1
                    expected = f"bytes {start}-{expected_end}/{total}"
                    if r.status_code != 206 or r.headers.get("Content-Range", "") != expected:
                        raise RuntimeError("服务器未返回正确分片范围")
                elif r.status_code != 200:
                    raise RuntimeError(f"HTTP {r.status_code}")
                pos = start
                with open(dest, "r+b") as f:
                    f.seek(pos)
                    for chunk in r.iter_content(CHUNK):
                        if stop.is_set():
                            return written
                        if not chunk:
                            continue
                        if (end > 0 and pos + len(chunk) > end + 1) or (total > 0 and pos + len(chunk) > total):
                            raise RuntimeError("服务器返回了超出范围的数据")
                        f.write(chunk)
                        f.flush()
                        n = len(chunk)
                        pos += n
                        written += n
                        meter.add(n)
                        progress["done"] = progress.get("done", 0) + n
                        if state is not None and key is not None:
                            state[key] = pos  # 绝对偏移，落盘后用于续传
                        if end > 0 and pos > end:
                            break
            expected_end = end + 1 if end > 0 else total
            if expected_end and pos != expected_end:
                raise RuntimeError("分片传输提前结束")
            return written
        except Exception:
            if attempt >= RETRIES:
                raise
            time.sleep(1.5 * attempt)
    return written


def download(item: dict, meter: Meter, *, conns: int = DEFAULT_CONNS,
             log: Callable[[str], None] | None = None,
             stop: threading.Event | None = None,
             progress_cb: Callable[[dict], None] | None = None) -> dict:
    """下载一个文件；支持镜像回落、分块并发、断点续传、大小/哈希校验。

    返回 {"ok", "path", "bytes", "seconds", "mbps", "source", "error"}
    """
    stop = stop or threading.Event()
    log = log or (lambda s: None)
    name = item.get("name") or Path(item.get("dest", "file")).name
    dest = Path(item["dest"])
    dest.parent.mkdir(parents=True, exist_ok=True)
    urls = [u for u in ([item.get("url")] + list(item.get("mirrors") or [])) if u]
    if not urls:
        return {"ok": False, "error": "没有 url", "name": name}

    # 已存在且大小对得上 → 直接跳过（重跑安装不重复下载）
    want = int(item.get("size") or 0)
    if dest.is_file() and not want and not item.get("sha256"):
        return {"ok": False, "error": "已有文件缺少可用的大小或哈希，无法验证；已保留原文件", "name": name}
    if dest.is_file() and (not want or dest.stat().st_size == want):
        if item.get("sha256"):
            with dest.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            if digest.lower() != str(item["sha256"]).lower():
                return {"ok": False, "error": "已有文件 sha256 不符，已保留原文件", "name": name}
        return {"ok": True, "path": str(dest), "bytes": dest.stat().st_size,
                "seconds": 0.0, "mbps": 0.0,
                "source": "已有文件（哈希已验证）" if item.get("sha256") else "已有文件（仅大小相符）",
                "skipped": True}
    if dest.exists():
        return {"ok": False, "error": "目标文件已存在但大小不符，已保留原文件", "name": name}

    t0 = time.time()
    errors = []
    for url in urls:
        host = re.sub(r"^https?://([^/]+).*", r"\1", url)
        try:
            size, ranges, etag = _head(url)
            if size <= 0:
                size = want
            if size <= 0:
                raise RuntimeError("无法确定下载文件大小")
            etag = etag.strip()
            if etag.startswith("W/"):
                etag = ""
            identity = f"{url}\n{etag}\n{size}\n{conns}" if etag else uuid.uuid4().hex
            suffix = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]
            part = dest.with_name(f".{dest.name}.ff-{suffix}.part")
            if part.is_symlink() or getattr(part, "is_junction", lambda: False)():
                raise RuntimeError("分片路径是链接，拒绝使用")
            # 清单给了大小、服务器也给了大小 → 做**合理性**校验，不是逐字节相等：
            # 国内下载最常见的坑是镜像返回 200 的 HTML 错误页（几 KB），
            # 不校验就会把网页存成"权重"。清单里的 bytes_hint 是估算值（±5%），
            # 所以用容差判：差太多就换镜像；调用方要严格相等可传 exact_size。
            if want and size > 0:
                tol = 0 if item.get("exact_size") else max(1024 * 1024, want // 20)
                if abs(size - want) > tol:
                    raise RuntimeError(f"大小不合理：服务器 {size:,} vs 清单 {want:,}（容差 {tol:,}）")
            log(f"[{name}] {host} size={size/1024/1024:.0f}MB ranges={ranges}")
            # 不预分配：truncate 出来的稀疏文件 st_size 立刻等于目标值，
            # 校验就失效了（实测 1.99 GB 的包在没下完时就报"大小正确"）。
            # 但也不能清空已有 .part —— 断点续传就靠它（2026-11-28 修）
            # 2026-11-28：.part 已满 → 只有在 sidecar 也证明"每块都写完"时才能直接收尾。
            # 只看文件大小不安全：多连接 seek+write 可能留下空洞（实测出图全是噪点）。
            if not part.exists():
                part.write_bytes(b"")
            progress = {"done": 0, "total": size}
            if ranges and etag and size > 32 * 1024 * 1024 and conns > 1:
                step = size // conns
                spans = []
                for i in range(conns):
                    s = i * step
                    e = size - 1 if i == conns - 1 else (s + step - 1)
                    spans.append((s, e))
                saved = _load_spans(part, size)
                state: dict[tuple[int, int], int] = {}
                todo: list[tuple[int, int, int, int]] = []  # (start, end, span_s, span_e)
                already = 0
                for s, e in spans:
                    pos = saved.get((s, e), s)
                    if not s <= pos <= e + 1:
                        pos = s
                    state[(s, e)] = pos
                    if pos > e:          # 这块已完整
                        already += e - s + 1
                        continue
                    todo.append((pos, e, s, e))
                if already:
                    log(f"[{name}] 续传：已有 {already/1024/1024:.0f} MB，"
                        f"剩 {(size-already)/1024/1024:.0f} MB")

                stop_flush = threading.Event()

                def _flusher():
                    while not stop_flush.wait(2.0):
                        _save_spans(part, size, state)

                flusher = threading.Thread(target=_flusher, daemon=True)
                flusher.start()
                written_total = already
                try:
                    if todo:
                        with ThreadPoolExecutor(max_workers=len(todo)) as ex:
                            futs = [ex.submit(_range_worker, url, part, st, en, meter, stop,
                                              progress, state, (ss, se), etag, size)
                                    for st, en, ss, se in todo]
                            for f in as_completed(futs):
                                written_total += int(f.result() or 0)
                finally:
                    stop_flush.set()
                    _save_spans(part, size, state)
                # 用"绝对偏移"重算总量：续传时已写的前缀也算进去（之前漏算导致误报没下完）
                total_now = sum(max(0, min(pos, e + 1) - s) for (s, e), pos in state.items())
                for s, e in spans:
                    if (s, e) not in state:
                        total_now += e - s + 1
                if total_now < size:
                    raise RuntimeError(f"分段没下完：{total_now:,} / {size:,} 字节（已存 sidecar，重跑会续）")
                written_total = total_now
            else:
                saved0 = _load_spans(part, size)
                pos0 = next(iter(saved0.values()), 0) if saved0 else 0
                if pos0:
                    log(f"[{name}] 续传：从 {pos0/1024/1024:.0f} MB 继续")
                st0 = {(0, -1): pos0}
                stop_flush0 = threading.Event()

                def _flush0():
                    while not stop_flush0.wait(2.0):
                        _save_spans(part, size, st0)

                threading.Thread(target=_flush0, daemon=True).start()
                if not ranges or not etag:
                    pos0 = 0
                    st0[(0, -1)] = 0
                try:
                    _range_worker(url, part, pos0, -1, meter, stop, progress, st0, (0, -1), etag, size)
                finally:
                    stop_flush0.set()
                    _save_spans(part, size, st0)

            got = part.stat().st_size
            if size > 0 and got != size:
                raise RuntimeError(f"大小不符 {got} != {size}")
            if item.get("sha256"):
                h = hashlib.sha256()
                with open(part, "rb") as f:
                    for b in iter(lambda: f.read(8 << 20), b""):
                        h.update(b)
                if h.hexdigest().lower() != str(item["sha256"]).lower():
                    raise RuntimeError("sha256 不符")
            if dest.exists():
                raise RuntimeError("目标文件在下载期间出现，已保留")
            _safe_replace(part, dest)
            try:
                _sidecar_path(part).unlink()
            except Exception:
                pass
            el = time.time() - t0
            return {"ok": True, "path": str(dest), "bytes": got,
                    "seconds": round(el, 1), "mbps": round(got / el / 1024 / 1024, 2),
                    "source": host, "name": name}
        except Exception as e:
            errors.append(f"{host}: {type(e).__name__}: {str(e)[:120]}")
            log(f"[{name}] ✗ {host}: {e}")
    return {"ok": False, "name": name, "error": "; ".join(errors)[-400:],
            "seconds": round(time.time() - t0, 1)}


def download_all(items: list[dict], *, workers: int = DEFAULT_WORKERS,
                 conns: int = DEFAULT_CONNS, log: Callable[[str], None] | None = None,
                 on_progress: Callable[[dict], None] | None = None) -> list[dict]:
    """并发下载一批文件，返回每个文件的结果。

    workers 控同时下几个文件，conns 控单文件几条连接：
    总连接数 ≈ workers × conns，家用宽带 30–100 Mbps 建议 6×4，
    千兆上行可以 8×6。
    """
    paths = [os.path.normcase(str(Path(it["dest"]).expanduser().resolve())) for it in items]
    if len(paths) != len(set(paths)):
        raise ValueError("下载清单包含重复目标路径，无法安全并发")
    meter = Meter()
    log = log or (lambda s: None)
    stop = threading.Event()
    results: list[dict] = []

    def _watch() -> None:
        while not stop.wait(1.0):
            v = meter.mbps()
            if on_progress:
                on_progress({"mbps": round(v, 2), "mb": round(meter.bytes / 1024 / 1024, 1),
                             "peak": round(meter.peak, 2)})

    threading.Thread(target=_watch, daemon=True).start()
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        futs = {ex.submit(download, it, meter, conns=conns, log=log,
                          progress_cb=on_progress): it for it in items}
        for f in as_completed(futs):
            r = f.result()
            results.append(r)
            log(f"  {'✓' if r.get('ok') else '✗'} {r.get('name') or futs[f].get('name')}: "
                f"{r.get('bytes', 0)/1024/1024:.0f}MB {r.get('seconds', 0)}s "
                f"{r.get('mbps', 0)}MB/s {r.get('error', '')}")
    stop.set()
    el = time.time() - t0
    total = sum(r.get("bytes") or 0 for r in results)
    log(f"  汇总：{sum(1 for r in results if r.get('ok'))}/{len(results)} 成功 · "
        f"{total/1024/1024:.0f}MB · {el:.0f}s · 平均 {total/el/1024/1024:.1f}MB/s · "
        f"峰值 {meter.peak:.1f}MB/s")
    return results


# ───────────────────────── CLI ─────────────────────────

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="并行下载（多文件 × 多连接）")
    ap.add_argument("--manifest", required=True, help="JSON 清单文件")
    ap.add_argument("--workers", type=int, default=DEFAULT_WORKERS)
    ap.add_argument("--conns", type=int, default=DEFAULT_CONNS)
    ns = ap.parse_args(argv)

    items = json.loads(Path(ns.manifest).read_text(encoding="utf-8"))
    print(f"  文件 {len(items)} 个 · 并发 {ns.workers} 文件 × {ns.conns} 连接", flush=True)
    results = download_all(items, workers=ns.workers, conns=ns.conns,
                           log=lambda s: print("  " + s, flush=True),
                           on_progress=lambda p: None)
    bad = [r for r in results if not r.get("ok")]
    for r in bad:
        print(f"  ✗ {r.get('name')}: {r.get('error')}", flush=True)
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
