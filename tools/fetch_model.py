# -*- coding: utf-8 -*-
"""模型下载器 —— 铸想自己把权重拉下来，不依赖 ComfyUI 的目录约定。

    python tools/fetch_model.py --repo Tongyi-MAI/Z-Image-Turbo \
        --dest D:/models/z-image-turbo-diffusers --exclude "assets/*"

为什么自己写而不直接用 `hf download`：

  · 这台机器上 `huggingface_hub.snapshot_download` 会卡在元数据阶段不动（实测 20 分钟 0 字节）
  · 国内单线程 0.4–0.8 MB/s，多线程分片能到 ~1.5 MB/s
  · 需要断点续传（20 GB 断一次不能从头来）

支持：HF 官方 / hf-mirror / 自建反代；多线程分片；断点续传；落盘前校验大小。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import queue
import re
import shutil
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
try:
    from network_route import urlopen as _route_open
except ImportError:
    from tools.network_route import urlopen as _route_open

# 下载链路：多留几个源。国内直连 HF 经常在最后几 MB 断掉或者返回 5xx，
# 只配一个镜像的话就只能整段重下。这里按优先级排，探测到哪个通用哪个。
MIRRORS = {
    # 2026-11-13：国内优先。官方 HF 在国内实测经常 0.1 MB/s 或直接超时，
    # 镜像通常快 2-5 倍。探测时按这个顺序试，第一个通的就用。
    "mirror": "https://hf-mirror.com",
    "mirror2": "https://hf-api.gitee.com",
    "hf": "https://huggingface.co",
    # 社区反代，2026-11 实测 /api/models 返回真 JSON，可用
    "mirror2": "https://hf-api.gitee.com",
    # 注意：不要加 modelscope.cn —— 它没有 HF 兼容的 /api/models，
    # 探测会拿到 HTML 当 JSON 解析失败，只会拖慢启动。
}
# ModelScope 国内源（2026-12-18 实测：4 连接 2.77MB/s；HF 直连 16 连接 3.22MB/s）。
# 只对确认存在的仓库启用；文件清单仍走 HF API，下载 URL 用 ModelScope master。
MS_REPOS = {
    "black-forest-labs/FLUX.2-klein-base-4B": "black-forest-labs/FLUX.2-klein-base-4B",
    "tencent/Hunyuan3D-2mini": "AI-ModelScope/Hunyuan3D-2mini",
    "tencent/Hunyuan3D-2.1": "AI-ModelScope/Hunyuan3D-2.1",
    "stable-diffusion-v1-5/stable-diffusion-v1-5": "AI-ModelScope/stable-diffusion-v1-5",
    # 2026-12-18：SSD-1B 不在映射里 → 只能走 hf-mirror（实测 1.8–2 MB/s）
    # 或 huggingface.co（超时）。ModelScope 同名仓库实测 7.5–15.8 MB/s 且支持 Range。
    "segmind/SSD-1B": "AI-ModelScope/SSD-1B",
}
# Gitee hf-models 镜像作为第三主机：Hunyuan3D-2mini 实测 LFS ~5.3MB/s（无 Range，单连接）；
# FLUX.2 的 Gitee 镜像实测仅 0.01–0.19MB/s，不启用。
GITEE_REPOS = {
    "tencent/Hunyuan3D-2mini": "hf-models/Hunyuan3D-2mini",
    "tencent/Hunyuan3D-2.1": "hf-models/Hunyuan3D-2.1",
    "stable-diffusion-v1-5/stable-diffusion-v1-5": "hf-models/stable-diffusion-v1-5",
}


def _source_url(base: str, repo: str, revision: str, path: str) -> str:
    if base.startswith("ms:"):
        return f"https://modelscope.cn/models/{base[3:]}/resolve/master/{path}"
    if base.startswith("gt:"):
        return f"https://gitee.com/{base[3:]}/raw/main/{path}"
    return f"{base}/{repo}/resolve/{revision or 'main'}/{path}"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) forgeform-fetch/1.0"


# ────────────────────────────────────────────────────────────────
# 元数据
# ────────────────────────────────────────────────────────────────
def _get(url: str, timeout: int = 30) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with _route_open(req, timeout=timeout) as r:
        return r.read()


def list_files(repo: str, base: str, revision: str = "main") -> list[tuple[str, int]]:
    """返回 [(rfilename, size)]。

    HF 的 tree API 有的镜像不支持 expand / recursive 参数，会直接 400；
    所以逐个降级，最后回落到 `/api/models/<repo>` 的 siblings（只有名字、没有大小）。
    """
    api = f"{base}/api/models/{repo}/tree/{revision}"
    last = None
    for qs in ("?recursive=true&expand=true", "?recursive=true", ""):
        try:
            data = json.loads(_get(f"{api}{qs}"))
            if not isinstance(data, list):
                raise ValueError("不是文件列表")
            out = []
            for item in data:
                if item.get("type") != "file":
                    continue
                size = item.get("size") or (item.get("lfs") or {}).get("size") or 0
                out.append((item["path"], int(size)))
            if out:
                return out
        except Exception as exc:
            last = exc
            continue

    # 最后一条路：siblings（只有文件名，大小靠下载时 HEAD 补）
    try:
        info = json.loads(_get(f"{base}/api/models/{repo}"))
        if revision != "main" and info.get("sha") != revision:
            raise ValueError("仓库版本已变化，不能使用未固定版本的文件列表")
        sib = info.get("siblings") or []
        out = [(s["rfilename"], 0) for s in sib if s.get("rfilename")]
        if out:
            print(f"  (用 siblings 列表，{len(out)} 个文件，大小未知)")
            return out
    except Exception as exc:
        last = exc

    raise RuntimeError(f"列文件失败: {last}")


def list_files_modelscope(repo: str) -> list[tuple[str, int]]:
    """用 ModelScope 的 files API 列出文件（HF API 429/超时时的兜底）。

    2026-12-18（邮箱 #174 续）：SSD-1B 的 hf-mirror API 偶发 429、HF 直连超时；
    即使文件能走 ModelScope 下载，列文件仍卡在 HF API → 整单失败。这里直接走
    `https://modelscope.cn/api/v1/models/<repo>/repo/files?Revision=master&Root=`
    递归列目录；返回 [(path, size)]，与 HF list_files 同形状。
    """
    ms_repo = MS_REPOS[repo]
    api = ("https://modelscope.cn/api/v1/models/" + ms_repo + "/repo/files"
           "?Revision=master&Root=")
    out: list[tuple[str, int]] = []
    seen_dirs: set[str] = set()

    def walk(root: str, depth: int = 0) -> None:
        if root in seen_dirs or depth > 6:
            return
        seen_dirs.add(root)
        data = json.loads(_get(api + urllib.parse.quote(root), timeout=15))
        files = ((data or {}).get("Data") or {}).get("Files") or []
        for item in files:
            path = str(item.get("Path") or "")
            if not path:
                continue
            if item.get("Type") == "tree":
                walk(path, depth + 1)
            else:
                out.append((path, int(item.get("Size") or 0)))

    walk("")
    if not out:
        raise RuntimeError("ModelScope 列文件为空")
    return sorted(out)


def resolve_revision(repo: str, base: str) -> str:
    """Return a verified commit id, or empty when the mirror cannot supply one."""
    try:
        info = json.loads(_get(f"{base}/api/models/{repo}", timeout=8))
        revision = str(info.get("sha") or "")
        return revision if re.fullmatch(r"[a-fA-F0-9]{40,64}", revision) else ""
    except Exception:
        return ""


def probe_mirrors(repo: str, timeout: int = 8) -> tuple[str, float]:
    """按配置顺序选择第一个 API 可达的源。返回 (base_url, 秒)。

    探的是 `/api/models/<repo>`，不是某个具体文件 —— 仓库里不一定有 model_index.json
    （hy3dgen 那种格式就没有），拿文件探测会把好镜像误判成不可用。
    """
    # ★ 2026-11-13 改：**优先用国内镜像**，不再按 API 响应时间挑。
    #
    # 为什么不比时间：`/api/models` 的往返延迟和**大文件下载速度**不成正比。
    # 实测在这台机器上官方 API 0.85s、hf-mirror 2.1s，看着官方快；
    # 但同一时刻下载权重，官方 0.17 MB/s、镜像 0.4–0.5 MB/s。按延迟挑会选错。
    #
    # 所以策略是：**按 MIRRORS 的顺序（国内在前）试，第一个通了就用**。
    # 国内确实不通（超时/解析失败）才退到官方。
    tried = []
    for name, base in MIRRORS.items():
        t0 = time.time()
        try:
            _get(f"{base}/api/models/{repo}", timeout=timeout)
            dt = time.time() - t0
            print(f"  [{name}] {base}  {dt*1000:.0f} ms  OK")
            return base, dt
        except Exception as exc:
            print(f"  [{name}] {base}  不可用 ({type(exc).__name__})")
            tried.append(name)
    return "", 999.0


def rank_file_sources(repo: str, revision: str, files: list[tuple[str, int]], bases: list[str],
                      with_rates: bool = False):
    """Compare bounded real-file ranges concurrently; retain unmeasured fallbacks.

    with_rates=True 时额外返回 {base: 采样字节/秒 或 None}，让调用方能把"测不到"的源
    排到最后（2026-12-18：实测 hf-api.gitee.com 502、huggingface.co 超时，
    以前按文件轮转时会把它们排在第一位，每个文件先白等 10 次重试）。
    """
    sample = max(files, key=lambda item: item[1], default=None)
    if not revision or len(bases) < 2 or not sample or sample[1] < 1024 * 1024:
        return (bases, {b: None for b in bases}) if with_rates else bases
    path, total = sample
    size = 256 * 1024

    def probe(base):
        url = _source_url(base, repo, revision, path)
        req = urllib.request.Request(url, headers={'User-Agent': UA, 'Range': f'bytes=0-{size - 1}'})
        t0 = time.monotonic()
        try:
            with _route_open(req, timeout=6) as response:
                status = getattr(response, 'status', 200)
                content_range = response.headers.get('Content-Range', '')
                if status != 206 or content_range != f'bytes 0-{size - 1}/{total}':
                    return None
                data = response.read(size)
            if len(data) != size:
                return None
            return size / max(time.monotonic() - t0, .001)
        except (OSError, ValueError):
            return None

    with ThreadPoolExecutor(max_workers=min(4, len(bases))) as pool:
        rates = list(pool.map(probe, bases))
    ranked = sorted(range(len(bases)), key=lambda i: (rates[i] is None, -(rates[i] or 0), i))
    # Gitee LFS 不支持 Range 探测（返回 200），但实测大文件 5MB/s；已知映射的 Gitee 源优先。
    ranked = [i for i in ranked if bases[i].startswith("gt:")] + [i for i in ranked if not bases[i].startswith("gt:")]
    for i in ranked:
        if rates[i] is not None:
            print(f"  下载源 {bases[i]}：抽样 {rates[i] / 1024**2:.2f} MiB/s", flush=True)
    if with_rates:
        return [bases[i] for i in ranked], {bases[i]: rates[i] for i in range(len(bases))}
    return [bases[i] for i in ranked]


# ────────────────────────────────────────────────────────────────
# 分片下载
# ────────────────────────────────────────────────────────────────
def _content_length(url: str) -> int:
    req = urllib.request.Request(url, headers={"User-Agent": UA}, method="HEAD")
    with _route_open(req, timeout=20) as r:
        return int(r.headers.get("Content-Length") or 0)


def _publish_new_file(source: Path, dest: Path) -> None:
    """Publish atomically without replacing a destination created by another job."""
    os.link(source, dest)
    source.unlink()


def _identity(url: str) -> tuple[int, str]:
    """HEAD metadata used to bind partial data to one remote object revision."""
    req = urllib.request.Request(url, headers={"User-Agent": UA}, method="HEAD")
    try:
        with _route_open(req, timeout=20) as response:
            length = int(response.headers.get("Content-Length") or 0)
            # ModelScope CDN HEAD 常不给 ETag/Content-Length，但给 X-Linked-Etag；
            # 用它绑定分片，长度由 HF 文件清单提供。否则会被当成“无 ETag”退化成单连接。
            etag = (response.headers.get("ETag") or response.headers.get("X-Linked-Etag") or "").strip()
            # Weak validators cannot establish byte-for-byte identity.
            return length, "" if etag.startswith("W/") else etag
    except (OSError, ValueError):
        return 0, ""


def _fetch_range(url: str, start: int, end: int, part: Path, stop: threading.Event,
                 total: int = 0, etag: str = "") -> None:
    """下 [start, end] 到 part，支持从 part 已有长度续传。"""
    have = part.stat().st_size if part.exists() else 0
    want = end - start + 1
    if have > want:
        part.unlink()
        have = 0
    if have == want:
        return
    rng = f"bytes={start + have}-{end}"
    headers = {"User-Agent": UA, "Range": rng}
    if etag:
        headers["If-Match"] = etag
    req = urllib.request.Request(url, headers=headers)
    with _route_open(req, timeout=60) as r:
        if etag and r.headers.get("ETag", "").strip() != etag:
            raise RuntimeError("服务器文件标识已变化，拒绝续传")
        if r.status == 206:
            expected = f'bytes {start + have}-{end}/{total}' if total else f'bytes {start + have}-{end}/'
            value = r.headers.get('Content-Range', '')
            if (value != expected if total else not value.startswith(expected)):
                raise RuntimeError('服务器返回了错误的分片范围')
        elif r.status != 200 or start + have != 0 or r.headers.get('Content-Length') != str(want):
            raise RuntimeError('服务器不支持此断点范围，保留分片等待重试')
        with open(part, "ab") as f:
            remaining = want - have
            while remaining and not stop.is_set():
                chunk = r.read(min(1 << 20, remaining))
                if not chunk:
                    break
                f.write(chunk)
                remaining -= len(chunk)
            if remaining:
                raise RuntimeError('分片传输提前结束')


_PERMANENT_HTTP = {400, 401, 403, 404, 405, 410, 451}
_RETRY_CAPPED_HTTP = {408, 425, 429, 500, 502, 503, 504}


def _http_code(exc: BaseException) -> int:
    code = getattr(exc, "code", None)
    return code if isinstance(code, int) else 0


def _retry_cap(exc: BaseException) -> int:
    """连接级失败 / 网关错误最多试 3 次；中途断流仍按 retries 重试。

    2026-12-18（笔记本实测）：huggingface.co 直连 21 秒超时、hf-api.gitee.com 秒 502，
    这两种源以前每个文件都要重试 10 次（URLError 最多 3 分钟/文件）才肯换源。
    """
    if isinstance(exc, urllib.error.HTTPError):
        return 3 if exc.code in _RETRY_CAPPED_HTTP else 10 ** 6
    if isinstance(exc, urllib.error.URLError):
        return 3
    return 10 ** 6


def _retry_delay(exc: BaseException, attempt: int) -> float:
    """429 尊重 Retry-After；其它错误固定 2 秒，给镜像/CDN 喘口气。"""
    if _http_code(exc) == 429:
        headers = getattr(exc, "headers", None)
        raw = headers.get("Retry-After") if headers is not None else None
        try:
            return max(1.0, min(30.0, float(raw)))
        except (TypeError, ValueError):
            return 3.0
    return 2.0


def _stream_download(url: str, dest: Path, size: int, retries: int = 10,
                     part: Path | None = None, etag: str = "") -> bool:
    """单线程流式下载（不用多线程分片，但**会用 Range 续传**）。

    ## 为什么不用多线程分片

    2026-11-13：hf-mirror 在大文件上 Range 行为不稳定 —— 有时返回 200（整个文件）
    而不是 206，导致分片被写进远超预期的数据。实测 4.7 GB 的文件下到
    "170%" 还报"分片传输提前结束"。

    ## 2026-11-15 的三处修正（笔记本用户卡在 15% 的根因）

    ① `read(n)` → `read1(n)`
       read(n) 会等收满 n 字节；慢速链路 30 秒只到几百 KB，直接超时，
       **一个字节都写不进 .stream** —— 这才是"进度条永远停在同一处"的技术原因。

    ② 每次 write 后 flush
       看门狗强制 close 时，文件缓冲区里的数据不 flush 就丢。

    ③ 30 秒无数据看门狗
       socket timeout 只防"完全不动"，防不住"每隔几十秒挤一点"的心跳式慢速发送
       —— 那种情况连接永远不断、read() 永远阻塞。

    ## 续传

    中断后从 `.stream` 已下字节数发 `Range: bytes=N-`。
    hf-mirror 实测支持 206 + Content-Range（2026-11-15 验证）。
    如果镜像不支持 Range（返回 200），只重试 1 次就放弃换镜像 ——
    否则会陷入"每次从头开始 → 又被掐断 → 又从头"的死循环。
    """
    part = part or dest.with_suffix(dest.suffix + ".stream")

    # ★ 2026-11-15：加"无数据看门狗"。
    #
    # 症状（用户笔记本实测）：下载卡在 15% 超过 30 分钟不动，也不报错。
    # 根因：`urlopen(timeout=90)` 的 timeout 是 **socket 超时**，只要服务器
    #   还肯发**一个字节**就不算超时。hf-mirror 在某些节点上会进入
    #   "心跳式慢速发送" —— 每隔几十秒挤一点，连接永远不断，
    #   read() 永远阻塞，进度条永远停在原地。
    # 修法：起一个看门狗线程，**N 秒没读到新数据就强制 r.close()**，
    #   让 read() 抛异常退出，然后走已有的"续传"逻辑（.stream 文件保留）。
    STALL_SECONDS = 30
    for attempt in range(retries):
        have = part.stat().st_size if part.exists() else 0
        if have and not etag:
            # With no strong validator even a reconnect in this run might
            # return a different revision of the object.
            part.write_bytes(b"")
            have = 0
        if size and have >= size:
            break
        headers = {"User-Agent": UA}
        if have:
            headers["Range"] = f"bytes={have}-"
        if etag:
            headers["If-Match"] = etag
        resp_holder = {"r": None, "last": time.time(), "closed": False}
        stop_wd = threading.Event()

        def _watchdog():
            while not stop_wd.is_set():
                time.sleep(3)
                if stop_wd.is_set():
                    return
                idle = time.time() - resp_holder["last"]
                if idle > STALL_SECONDS and not resp_holder["closed"]:
                    resp_holder["closed"] = True
                    try:
                        resp_holder["r"].close()
                    except Exception:
                        pass
                    print(f"    ⚠ {idle:.0f}s 没收到数据，强制重连", flush=True)
                    return

        try:
            req = urllib.request.Request(url, headers=headers)
            wd = threading.Thread(target=_watchdog, daemon=True)
            wd.start()
            with _route_open(req, timeout=STALL_SECONDS) as r:
                resp_holder["r"] = r
                if etag and r.headers.get("ETag", "").strip() != etag:
                    raise RuntimeError("服务器文件标识已变化，拒绝续传")
                if r.status == 206:
                    expected = f"bytes {have}-{size - 1}/{size}"
                    if not have or r.headers.get("Content-Range", "") != expected:
                        raise RuntimeError("服务器返回了错误的续传范围")
                # 服务器忽略 Range 时只能从头写，把已有分片清掉。
                # ★ 2026-11-15：这时**必须把重试次数降到 1**，否则会死循环 ——
                #   每次重连都从头开始、又被看门狗掐断、又从头开始，
                #   永远到不了 100%。实测慢速服务器（不支持 Range）跑了 184 秒
                #   三次全失败，.stream 还是 0 字节。
                if have and r.status != 206:
                    have = 0
                    if attempt == 0:
                        print("    ℹ 服务器不支持断点续传，本次只能一次下完"
                              "（断了就得从头来）", flush=True)
                    if attempt >= 1 and r.status != 206:
                        # 已经从头试过一次还是断，说明这条链路撑不住整文件
                        print("    ✗ 该镜像不支持续传且单次下完会断，换镜像重试", flush=True)
                        return False
                mode = "ab" if have else "wb"
                with open(part, mode) as f:
                    done = have
                    progress_started = time.monotonic()
                    progress_last = 0.0
                    while True:
                        # read1 = 有多少拿多少；read(n) 会等收满 n 字节，
                        # 慢速链路上等不满就超时，一个字节都拿不到。
                        chunk = r.read1(1 << 20) if hasattr(r, "read1") else r.read(1 << 20)
                        if not chunk:
                            break
                        resp_holder["last"] = time.time()
                        f.write(chunk)
                        f.flush()          # 看门狗 close 时缓冲区别丢
                        done += len(chunk)
                        now = time.monotonic()
                        if size and (now - progress_last >= 2 or done == size):
                            speed = (done - have) / max(now - progress_started, .001) / 1048576
                            print(f"    {done / size * 100:5.1f}%  "
                                  f"{done / 1024 / 1024:8.1f}/{size / 1024 / 1024:.1f} MB  "
                                  f"{speed:.2f} MB/s  ({dest.name})", flush=True)
                            progress_last = now
        except Exception as exc:
            # 2026-12-18：HTTP 错误分类，别再对 404/451/502 一律重试 10 次。
            code = _http_code(exc)
            name = f"{type(exc).__name__}{f' HTTP {code}' if code else ''}"
            if code in _PERMANENT_HTTP:
                print(f"    ✗ {name}（不可重试，换源）: {dest.name}", flush=True)
                return False
            limit = min(retries, _retry_cap(exc))
            if attempt + 1 >= limit:
                print(f"    ✗ {name}（{attempt + 1} 次后放弃，换源）: {dest.name}", flush=True)
                return False
            if resp_holder["closed"]:
                print(f"    重连（第 {attempt + 1}/{retries} 次），从 "
                      f"{part.stat().st_size / 1024 / 1024:.1f} MB 续传…", flush=True)
            else:
                print(f"    中断: {name}（第 {attempt + 1}/{retries} 次），续传…", flush=True)
            time.sleep(_retry_delay(exc, attempt))
            continue
        finally:
            stop_wd.set()
        if not size or part.stat().st_size == size:
            _publish_new_file(part, dest)
            return True
    if part.exists() and (not size or part.stat().st_size == size):
        _publish_new_file(part, dest)
        return True
    print(f"    ✗ 未完成 {part.stat().st_size if part.exists() else 0}/{size} 字节")
    return False


def prioritize_partial_sources(bases, repo, revision, path, dest, size, threads):
    """Prefer a matching, verified partial over starting again on a faster mirror."""
    prefix = dest.name + '.parts-'
    try:
        partials = {p.name: p for p in dest.parent.iterdir()
                    if p.name.startswith(prefix) and p.is_dir() and not p.is_symlink()
                    and not getattr(p, 'is_junction', lambda: False)()}
    except OSError:
        return bases
    if not partials:
        return bases
    scores = {}
    for base in bases:
        url = _source_url(base, repo, revision or "main", path)
        try:
            remote_size, etag = _identity(url)
            actual_size = size or remote_size
            if not etag or not actual_size or (remote_size and remote_size != actual_size):
                continue
            per_threads = max(1, min(4 if base.startswith(("ms:", "gt:")) else threads, 16))
            identity = f"{url}\n{etag}\n{actual_size}\n{per_threads}"
            suffix = hashlib.sha256(identity.encode('utf-8')).hexdigest()[:24]
            partial = partials.get(prefix + suffix)
            if partial:
                scores[base] = sum(p.stat().st_size for p in partial.iterdir()
                                   if p.is_file() and not p.is_symlink())
        except (OSError, ValueError):
            continue
    return sorted(bases, key=lambda base: -scores.get(base, 0))


def download_file(url: str, dest: Path, size: int, threads: int = 8,
                  retries: int = 3) -> bool:
    """多线程分片下载一个文件。断点续传靠 .part/<index> 目录里的小块。"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    # Resolve unknown size before checking an existing completed download. A
    # previous run may have finished this file while a parallel file was paused.
    remote_size, etag = _identity(url)
    if not size:
        size = remote_size or _content_length(url)
    if remote_size and size and remote_size != size:
        raise RuntimeError(f"服务器大小 {remote_size} 与清单大小 {size} 不一致")
    if dest.exists():
        if dest.is_file() and size and dest.stat().st_size == size:
            print(f"    skip  {dest.name} (大小相符，未验证文件身份)")
            return True
        print(f"    ✗ 已有文件 {dest.name} 大小不符，保留原文件，请先处理")
        return False

    if size <= 0:
        raise RuntimeError(f"拿不到文件大小: {url}")
    threads = max(1, min(threads, 16))
    # ModelScope CDN / Gitee LFS：HEAD 的 X-Linked-Etag 与 GET 分片的 ETag 不一致，
    # 发 If-Match 会被 CDN 以 412 拒绝（2026-12-18 xingshu 1.28GB 实测）。
    # 分片目录仍按 HEAD 的 etag 绑定版本；分片请求本身不再带 If-Match。
    range_etag = "" if ("modelscope.cn" in url or "gitee.com" in url) else etag
    if not etag:
        # Multiple independent requests cannot be tied to one revision.
        threads = 1
        print("    服务器未提供强 ETag，本次使用单连接且中断后从头下载。")
    # Never reuse legacy unverified partials; without a strong ETag each run
    # receives a fresh directory and cannot combine data from two revisions.
    identity = f"{url}\n{etag}\n{size}\n{threads}" if etag else uuid.uuid4().hex
    suffix = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]
    part_dir = dest.parent / (dest.name + ".parts-" + suffix)
    if part_dir.is_symlink() or getattr(part_dir, "is_junction", lambda: False)():
        raise ValueError("分片目录是链接，拒绝使用")
    part_dir.mkdir(exist_ok=True)

    # 2026-11-13：单线程走流式（不用 Range）。大文件优先用这个，
    # 因为 hf-mirror 的 Range 在 4 GB 以上不稳（实测分片涨到 170%）。
    if threads <= 1 or size < 16 << 20:
        # ★ 2026-12-18：流式那条路也要用 range_etag！ModelScope 的 HEAD 给
        #   X-Linked-Etag，但 GET 响应不带 ETag、带 If-Match 也不回显 → 原来
        #   `etag and r.headers.get("ETag") != etag` 每次必抛 RuntimeError，
        #   小文件（config.json / tokenizer）重试 10 次全部失败才换源。
        #   实测 SSD-1B 的 vae/config.json 就是这样 10 连败。
        result = _stream_download(url, dest, size, part=part_dir / "stream", etag=range_etag)
        if result:
            try:
                part_dir.rmdir()
            except OSError:
                pass
        return result
    chunk = size // threads + 1
    stop = threading.Event()
    procs = []

    def job(i: int):
        s = i * chunk
        e = min(s + chunk - 1, size - 1)
        if s > e:
            return
        for attempt in range(retries):
            try:
                _fetch_range(url, s, e, part_dir / f"{i:03d}", stop, total=size, etag=range_etag)
                return
            except Exception as exc:
                if attempt == retries - 1:
                    print(f"    part {i} 失败: {exc}")
                time.sleep(1.5)

    t0 = time.time()
    initial_done = sum(p.stat().st_size for p in part_dir.iterdir() if p.is_file())
    ts = [threading.Thread(target=job, args=(i,), daemon=True) for i in range(threads)]
    for t in ts:
        t.start()

    # 进度：每 5% 打一行（每 2 秒打一次会把日志刷爆，用户看不下去）
    last_bucket = -1
    last_report = t0
    while any(t.is_alive() for t in ts):
        time.sleep(0.6)
        done = sum((p.stat().st_size for p in part_dir.iterdir()), 0)
        now = time.time()
        pct = done / size * 100 if size else 0
        bucket = int(pct // 5)
        if bucket != last_bucket or now - last_report >= 20:
            sp = max(0, done - initial_done) / max(now - t0, 0.1) / 1024 / 1024
            print(f"    {pct:5.1f}%  {done/1024/1024:8.1f}/{size/1024/1024:.1f} MB  "
                  f"{sp:5.2f} MB/s  ({dest.name})", flush=True)
            last_bucket = bucket
            last_report = now

    stop.set()
    for t in ts:
        t.join(timeout=5)

    done = sum((p.stat().st_size for p in part_dir.iterdir()), 0)
    if any(not (part_dir / f'{i:03d}').exists() or
           (part_dir / f'{i:03d}').stat().st_size != min(chunk, size - i * chunk)
           for i in range(threads) if i * chunk < size):
        print(f"    ✗ 不完整 {done}/{size} 字节，保留 .parts 下次续传")
        return False

    # Assemble into a same-directory temporary file; keep parts and any old
    # destination if interrupted or if copying fails.
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(dir=dest.parent, prefix=".ff-assemble-", delete=False) as out:
            tmp_path = Path(out.name)
            for i in range(threads):
                p = part_dir / f"{i:03d}"
                if p.exists():
                    with p.open("rb") as segment:
                        shutil.copyfileobj(segment, out, length=1024 * 1024)
        if tmp_path.stat().st_size != size:
            raise RuntimeError("合并文件大小不符")
        _publish_new_file(tmp_path, dest)
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
    for i in range(threads):
        (part_dir / f"{i:03d}").unlink(missing_ok=True)
    try:
        part_dir.rmdir()
    except OSError:
        pass

    el = time.time() - t0
    print(f"    ✓ {dest.name}  {size/1024/1024:.1f} MB  {el:.0f}s  "
          f"({size/1024/1024/max(el,0.1):.2f} MB/s)")
    return True


# ────────────────────────────────────────────────────────────────
# 主流程
# ────────────────────────────────────────────────────────────────
def _match(path: str, includes: list[str], excludes: list[str]) -> bool:
    if includes and not any(re.search(p, path) for p in includes):
        return False
    if any(re.search(p, path) for p in excludes):
        return False
    return True


def main() -> int:
    ap = argparse.ArgumentParser(description="铸想模型下载器")
    ap.add_argument("--repo", required=True, help="例如 Tongyi-MAI/Z-Image-Turbo")
    ap.add_argument("--dest", required=True, help="本地目录")
    ap.add_argument("--include", action="append", default=[], help="只下匹配这个正则的文件")
    ap.add_argument("--exclude", action="append", default=[], help="排除匹配这个正则的文件")
    ap.add_argument("--threads", type=int, default=8)
    ap.add_argument("--file-workers", type=int, default=2, help="同时下载的文件数（1 到 4）")
    ap.add_argument("--mirror", default="auto", choices=["auto", "hf", "mirror", "mirror2"],
                    help="auto=优先使用可用源，失败时尝试其他源（不保证最快）")
    ap.add_argument("--dry-run", action="store_true", help="只列文件，不下")
    args = ap.parse_args()
    if not 1 <= args.threads <= 16:
        ap.error('--threads 必须在 1 到 16 之间')
    if not 1 <= args.file_workers <= 4:
        ap.error('--file-workers 必须在 1 到 4 之间')
    try:
        for pattern in args.include + args.exclude:
            re.compile(pattern)
    except re.error as exc:
        ap.error(f'过滤规则不是有效的正则表达式：{exc}')

    dest = Path(args.dest)
    print(f"仓库: {args.repo}\n目标: {dest}\n")

    if args.mirror == "auto":
        print("挑镜像:")
        base, _t = probe_mirrors(args.repo)
        if not base:
            # 2026-12-18：单次探活失败（如 hf-mirror 临时 429）不该直接判死刑 ——
            # 下面还会逐个源尝试列文件（带重试）。
            print("镜像探活都失败，继续逐个尝试列文件（可能只是临时 429/超时）")
    else:
        base = MIRRORS[args.mirror]
    if args.mirror == "auto":
        bases = list(dict.fromkeys(b for b in [base, *MIRRORS.values()] if b))
    else:
        bases = [base]
    ms_base = ("ms:" + MS_REPOS[args.repo]) if (args.mirror == "auto" and args.repo in MS_REPOS) else ""
    if ms_base:
        bases.append(ms_base)
    gt_base = ("gt:" + GITEE_REPOS[args.repo]) if (args.mirror == "auto" and args.repo in GITEE_REPOS) else ""
    if gt_base:
        bases.append(gt_base)
    # 列文件/取 revision 只走 HF 兼容源；ms:/gt: 仅用于下载（URL 用 master / raw main）。
    list_bases = [candidate for candidate in bases if not candidate.startswith(("ms:", "gt:"))]
    files = None
    revision = ""
    for candidate in list_bases:
        # 2026-12-18（邮箱 #167）：hf-mirror 偶发 429、HF 直连超时；同一源重试后再换源。
        # 2026-12-18 再改：429/5xx 最多 3 次并按 Retry-After 等；连接级 URLError 只试 2 次。
        for attempt in (1, 2, 3):
            try:
                revision = resolve_revision(args.repo, candidate)
                files = list_files(args.repo, candidate, revision or "main")
                base = candidate
                break
            except Exception as exc:
                code = _http_code(exc)
                retry = (code in _RETRY_CAPPED_HTTP and attempt < 3) or (
                    isinstance(exc, urllib.error.URLError) and attempt < 2)
                if retry:
                    wait = _retry_delay(exc, attempt)
                    print(f"列文件失败（{candidate}）: {type(exc).__name__}: {exc}；{wait:.0f} 秒后重试")
                    time.sleep(wait)
                    continue
                print(f"列文件失败（{candidate}）: {type(exc).__name__}: {exc}")
                break
        if files is not None:
            break
    if files is None and ms_base:
        # 2026-12-18（邮箱 #174 续）：HF API 429/超时时，用 ModelScope 文件清单兜底，
        # 否则即使映射了 ModelScope 下载，也会卡死在「所有候选源均无法列出文件」。
        try:
            files = list_files_modelscope(args.repo)
            revision = ""
            base = ms_base
            bases = [ms_base] + [candidate for candidate in bases if candidate != ms_base]
            print(f"HF 列文件失败，改用 ModelScope 文件清单（{len(files)} 个文件）")
        except Exception as exc:
            print(f"ModelScope 列文件也失败: {type(exc).__name__}: {exc}")
    if files is None:
        print("所有候选源均无法列出文件")
        return 1
    bases = [base] + [candidate for candidate in bases if candidate != base]
    if not revision:
        if base.startswith("ms:"):
            # ModelScope 清单没有 HF commit；跨源下载靠文件大小校验，失败自动换源。
            print("使用 ModelScope 文件清单（无 HF commit）；跨源下载按文件大小校验。")
        else:
            # Cannot prove that another mirror has the same object revision.
            bases = [base]
            print("无法确定仓库提交版本，本次不跨镜像切换；文件一致性需要另行验证。")
    else:
        print(f"仓库版本: {revision}")
    print(f"使用: {base}\n")

    picked = [(p, s) for p, s in files if _match(p, args.include, args.exclude)]
    targets = set()
    for path, _ in picked:
        target = dest / path
        if ':' in path or '\\' in path or '..' in Path(path).parts or not target.resolve().is_relative_to(dest.resolve()) or target.resolve() == dest.resolve():
            print(f'拒绝不安全的仓库文件路径：{path}')
            return 1
        target_key = str(target.resolve()).casefold()
        if target_key in targets:
            print(f'拒绝重复的仓库文件路径：{path}')
            return 1
        targets.add(target_key)
    if not picked:
        print("未找到匹配的模型文件，请检查仓库与过滤条件。")
        return 1
    measured_rates = None
    if args.mirror == 'auto' and not args.dry_run:
        bases, measured_rates = rank_file_sources(args.repo, revision, picked, bases, with_rates=True)
    total = sum(s for _, s in picked)
    print(f"待下载 {len(picked)} 个文件，合计 {total/1024**3:.2f} GB\n")

    # 磁盘空间预检
    free = 0
    try:
        import shutil
        probe = dest if dest.exists() else dest.parent
        while not probe.exists() and probe != probe.parent:
            probe = probe.parent
        free = shutil.disk_usage(str(probe)).free
    except Exception:
        pass
    extra = sum(sorted((s for _, s in picked if s), reverse=True)[:args.file_workers])
    required = total * 1.1 + extra
    if free and total and free < required:
        print(f"✗ 磁盘不够：含分片合并预计需要 {required/1024**3:.1f} GB，可用 {free/1024**3:.1f} GB")
        return 1
    if free:
        print(f"磁盘可用 {free/1024**3:.1f} GB（够）\n")

    if args.dry_run:
        for p, s in picked:
            print(f"  {s/1024**2:9.1f} MB  {p}")
        return 0

    t0 = time.time()
    status_lock = threading.Lock()
    # 2026-12-18：本轮各源的失败/成功次数（跨文件共享）。一个源在 2 个文件上
    # 失败过且从没成功过 → 后面所有文件都不再先试它；成功过的源只挪到最后。
    # 否则像 hf 直连（超时）会被轮转到每个文件头上，每个文件都白等 3 次重试。
    source_ok: dict[str, int] = {}
    source_failures: dict[str, int] = {}
    source_lock = threading.Lock()
    progress = {"completed": 0, "total": len(picked), "active": [], "failed": 0}

    def report():
        sys.stdout.write("FF_PROGRESS_JSON " + json.dumps(progress, ensure_ascii=False) + "\n")
        sys.stdout.flush()

    def fetch_one(index, path, size):
        with status_lock:
            progress["active"].append(path)
            report()
        success = False
        try:
            print(f"[{index}/{len(picked)}] {path}  ({size/1024**2:.1f} MB)", flush=True)
            with source_lock:
                dead = {c for c, n in source_failures.items()
                        if n >= 2 and not source_ok.get(c)}
            usable = [c for c in bases if c not in dead] or bases
            candidates = prioritize_partial_sources(usable, args.repo, revision, path,
                                                    dest / path, size, args.threads)
            if args.mirror == "auto" and len(candidates) > 1 and revision:
                # 大文件分散到不同主机（HF / ModelScope），避免单站被限速。
                k = (index - 1) % len(candidates)
                candidates = candidates[k:] + candidates[:k]

                # 2026-12-18：轮转后把"抽样测不到"或"本轮失败过"的源挪到最后，
                # 不让它们占据每个文件的第一个位置（hf 直连 21s 超时、gitee api 502
                # 之前就是被轮转到第一个位置才反复白等）。
                # 稳定排序：先按"是否有测速/已知可用"，再按本轮失败次数。
                def _source_key(c: str):
                    known = c.startswith("gt:") or (
                        measured_rates is not None and measured_rates.get(c) is not None)
                    with source_lock:
                        fails = source_failures.get(c, 0)
                    return (0 if known else 1, fails)

                candidates = sorted(candidates, key=_source_key)
            for candidate in candidates:
                url = _source_url(candidate, args.repo, revision or "main", path)
                per_threads = min(args.threads, 4) if candidate.startswith(("ms:", "gt:")) else args.threads
                try:
                    ok = bool(download_file(url, dest / path, size, threads=per_threads))
                except Exception as exc:
                    print(f"    ✗ {path}: {type(exc).__name__}: {exc}", flush=True)
                    ok = False
                if ok:
                    with source_lock:
                        source_ok[candidate] = source_ok.get(candidate, 0) + 1
                    success = True
                    break
                with source_lock:
                    source_failures[candidate] = source_failures.get(candidate, 0) + 1
                if candidate != candidates[-1]:
                    print(f"    {path}：当前源失败，尝试下一来源。", flush=True)
            return success
        finally:
            with status_lock:
                progress["active"].remove(path)
                progress["completed" if success else "failed"] += 1
                report()

    with status_lock:
        report()
    with ThreadPoolExecutor(max_workers=args.file_workers) as pool:
        futures = [pool.submit(fetch_one, i, path, size) for i, (path, size) in enumerate(picked, 1)]
        for future in as_completed(futures):
            future.result()
    ok = progress["completed"]

    el = time.time() - t0
    print(f"\n完成 {ok}/{len(picked)} 个文件，耗时 {el/60:.1f} 分钟")
    return 0 if ok == len(picked) else 1


if __name__ == "__main__":
    sys.exit(main())
