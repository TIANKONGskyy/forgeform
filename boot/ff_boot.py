# -*- coding: utf-8 -*-
"""铸想一键安装器的下载/解压引擎（被 boot/install.ps1 调用）。

为什么要单独一个 Python 文件
---------------------------
Windows 上"双击即装"需要并行下载（多连接）、边下边解与镜像回退。
PowerShell 写这些会很啰嗦，而且路径/编码坑多；用 Python 写清楚得多。

模式
----
    python ff_boot.py plan                 # 只做环境探测，输出 JSON 给 ps1 读
    python ff_boot.py install --tag v3.14.3 --dest D:\ff [--local FILE]
                                          # 下载 + 边下边解 + 解压到 dest

设计要点
--------
- 优先下载 **tar**（asset 名 forgeform-<tag>.tar）：tar 是顺序格式，可以边下边解
- 只有 zip 时才退化为"下完再解"
- 多连接用 HTTP Range（8 段），每段写自己的偏移，最后校验总字节数
- 镜像顺序：gh-proxy → ghfast → 直连；任一可用即停
"""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import zipfile
from pathlib import Path

# GBK consoles cannot encode check marks/emoji; degrade to '?' instead of crashing.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(errors="replace")
    except Exception:
        pass

UA = {"User-Agent": "ForgeForm-Boot/1.0"}
# 2026-12-07 实测：国内代理全不通，直连且 codeload 是唯一可用通道
# 实测（2026-12-17 本机）：站点 CF 隧道单连接会卡尾（5.7MB 也可能 30s+）；Gitee/gh-proxy 稳定 ~1.8MB/s。
MIRRORS = ["https://gh-proxy.com/", "https://ghproxy.net/", "https://ghfast.top/", ""]
REPO = "TIANKONGskyy/forgeform"
SITE_MANIFEST = "https://zykt.space/downloads/forgeform-latest.json"
SITE_DOWNLOADS = "https://zykt.space/downloads"
CHUNK = 1 << 20


def log(msg: str) -> None:
    print(msg, flush=True)


try:
    from urllib.request import urlopen as _route_open  # 2026-12-06：自包含，不依赖 tools/
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from urllib.request import urlopen as _route_open  # 2026-12-06：自包含，不依赖 tools/


class _Resp:
    """统一 requests / urllib 两种响应。"""

    def __init__(self, status: int, headers: dict, body=None, raw=None):
        self.status_code = status
        self.headers = {k.lower(): v for k, v in (headers or {}).items()}
        self._body = body
        self._raw = raw

    @property
    def content(self) -> bytes:
        return self._body or b""

    def json(self):
        import json as _j
        return _j.loads(self.content.decode("utf-8"))

    def iter_content(self, size: int = 1 << 20):
        if self._raw is not None:
            while True:
                chunk = self._raw.read(size)
                if not chunk:
                    break
                yield chunk
            return
        body = self._body or b""
        for i in range(0, len(body), size):
            yield body[i:i + size]

    def __enter__(self):
        return self

    def __exit__(self, *a):
        if self._raw is not None:
            try:
                self._raw.close()
            except Exception:
                pass
        return False


def _req(url: str, method: str = "GET", headers=None, stream: bool = False, timeout=60):
    h = dict(UA)
    if headers:
        h.update(headers)
    # Keep the boot path independent of third-party packages.
    import urllib.error
    import urllib.request
    req = urllib.request.Request(url, headers=h, method=method)
    try:
        r = _route_open(req, timeout=timeout if isinstance(timeout, (int, float)) else 60)
        if stream:
            return _Resp(r.status, dict(r.headers), raw=r)
        body = r.read()
        return _Resp(r.status, dict(r.headers), body=body)
    except urllib.error.HTTPError as e:
        return _Resp(e.code, dict(e.headers or {}), body=e.read() if not stream else b"")
    except Exception as e:
        raise RuntimeError(f"{type(e).__name__}: {e}")


def mirror_urls(path: str) -> list[str]:
    """把仓库内路径拼成各镜像的完整 URL。

    测试时可用环境变量 FF_GH_BASE 指向本地 HTTP 服务（例如 http://127.0.0.1:8799），
    线上默认是 GitHub 仓库地址。
    """
    override = os.environ.get("FF_GH_BASE", "").strip()
    if override:
        return [f"{override.rstrip('/')}/{path.lstrip('/')}"]
    out = []
    # 下载优先 Gitee（国内稳定）；站点 CF 隧道作最后兜底（会卡尾）。
    if path.startswith("releases/download/"):
        out.append(f"https://gitee.com/zyktspace/forgeform/{path.lstrip('/')}")
    base = f"https://github.com/{REPO}/{path.lstrip('/')}"
    for m in MIRRORS:
        out.append((m + base) if m else base)
    if path.startswith("releases/download/"):
        name = path.rsplit("/", 1)[-1]
        if name:
            out.append(f"{SITE_DOWNLOADS}/{name}")
    return out


def probe() -> dict:
    """环境探测（给 ps1 决定要不要下 Python）。"""
    info = {
        "python": sys.version.split()[0],
        "python_exe": sys.executable,
        "cuda": False,
        "gpu": "",
        "vram_gb": 0,
        "disk_free_gb": 0,
        "ps": "",
    }
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"],
            text=True, timeout=8).strip().splitlines()
        if out:
            name, mem = [x.strip() for x in out[0].split(",")]
            info["gpu"] = name
            info["vram_gb"] = round(float(mem.split()[0]) / 1024, 1)
            info["cuda"] = True
    except Exception:
        pass
    try:
        info["disk_free_gb"] = round(shutil.disk_usage(os.path.abspath(os.sep)).free / 1024**3, 1)
    except Exception:
        pass
    return info


def resolve_tag(mirror: str | None = None) -> str:
    """拿最新 tag：站点清单优先，Gitee/GitHub 兜底。"""
    try:
        r = _req(SITE_MANIFEST, timeout=12)
        if r.status_code == 200:
            d = r.json() or {}
            tag = str(d.get("tag") or "").strip()
            if not tag and d.get("version"):
                tag = "v" + str(d.get("version")).lstrip("v")
            if tag:
                return tag
    except Exception:
        pass
    try:
        r = _req("https://gitee.com/api/v5/repos/zyktspace/forgeform/releases/latest", timeout=12)
        if r.status_code == 200:
            tag = (r.json() or {}).get("tag_name") or ""
            if tag:
                return tag
    except Exception:
        pass
    base = f"https://api.github.com/repos/{REPO}/releases?per_page=5"
    for prefix in ([mirror] if mirror is not None else MIRRORS):
        try:
            r = _req(prefix + base, timeout=12)
            if r.status_code == 200:
                for rel in r.json():
                    if not rel.get("draft") and not rel.get("prerelease") and rel.get("tag_name"):
                        return rel["tag_name"]
        except Exception:
            continue
    return ""


def _head(url: str) -> tuple[int, bool]:
    try:
        r = _req(url, "HEAD", timeout=8)
        if r.status_code >= 400:
            return -1, False
        headers = {k.lower(): v for k, v in r.headers.items()}
        size = int(headers.get("content-length") or 0)
        return size, (headers.get("accept-ranges") or "").lower() == "bytes"
    except Exception:
        return -1, False


def _pick_asset(tag: str, dest_dir: Path, local: str = "") -> Path:
    """下载主包到本地，返回文件路径。优先 tar（可边下边解）。"""
    if local:
        p = Path(local)
        if not p.is_file():
            raise SystemExit(f"本地文件不存在：{p}")
        log(f"  使用本地包：{p.name}")
        return p

    names = [f"forgeform-{tag}.tar", f"forgeform-{tag}.zip"]
    for name in names:
        for url in mirror_urls(f"releases/download/{tag}/{name}"):
            size, ranges = _head(url)
            if size <= 0:
                continue
            host = url.split("/")[2]
            log(f"  源：{host} / {name}（{size/1024/1024:.1f} MB，range={ranges}）")
            out = dest_dir / name
            if out.is_file() and out.stat().st_size == size:
                log("  已存在且大小一致，直接用")
                return out
            try:
                _download(url, out, size, ranges, conns=int(os.environ.get("FF_CONNS", "8")))
                return out
            except Exception as exc:
                log(f"  下载失败（{type(exc).__name__}），切换下载源")
    raise SystemExit("所有镜像都拿不到主包（检查网络或换时间重试）")


def _manifest_asset(name: str) -> dict:
    """站点清单里的资产 bytes/sha256；拿不到就返回空（仍可用 zip CRC 校验）。"""
    try:
        r = _req(SITE_MANIFEST, timeout=8)
        if r.status_code == 200:
            a = ((r.json() or {}).get("assets") or {}).get(name) or {}
            if a.get("bytes") and a.get("sha256"):
                return {"bytes": int(a["bytes"]), "sha256": str(a["sha256"]).lower()}
    except Exception:
        pass
    return {}


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _zip_ok(path: Path) -> bool:
    try:
        with zipfile.ZipFile(path) as z:
            if z.testzip() is not None:
                return False
            names = z.namelist()
            return any(n.endswith("/VERSION") or n == "VERSION" for n in names)
    except Exception:
        return False


def _head_many(urls: list[str]) -> list[tuple[str, int, bool]]:
    if not urls:
        return []
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(urls))) as pool:
        res = list(pool.map(lambda u: (u,) + _head(u), urls))
    return [(u, s, r) for u, s, r in res if s > 0]


def _probe_speed(url: str, size: int, timeout: float = 6, sample: int = 262144) -> float:
    """用 256KB Range 探测单连接速度；站点/代理卡住时快速放弃。"""
    t = time.time()
    try:
        with _req(url, headers={"Range": f"bytes=0-{sample - 1}"}, stream=True, timeout=timeout) as r:
            hdrs = {k.lower(): v for k, v in r.headers.items()}
            if r.status_code != 206 or f"/{size}" not in hdrs.get("content-range", ""):
                return 0.0
            got = 0
            for chunk in r.iter_content(65536):
                got += len(chunk)
                if got >= sample:
                    break
            dt = max(time.time() - t, 0.05)
            return got / dt if got > 32768 else 0.0
    except Exception:
        return 0.0


def _rank_sources(cands: list[tuple[str, int, bool]]) -> list[tuple[float, str, int, bool]]:
    scored = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(6, max(1, len(cands)))) as pool:
        fut = {pool.submit(_probe_speed, u, s): (u, s, r) for u, s, r in cands if r}
        for f in concurrent.futures.as_completed(fut):
            u, s, r = fut[f]
            try:
                sp = f.result()
            except Exception:
                sp = 0.0
            if sp > 0:
                scored.append((sp, u, s, r))
    scored.sort(key=lambda x: x[0], reverse=True)
    return scored


def _install_fast(tag: str, dest: Path) -> Path | None:
    """优先 zip（约 3MB 精简包）：探测最快源、单连接下载、SHA/CRC 校验、快速解压。

    不再默认用 47MB tar 单连接边下边解；tar/流式退到 install() 的旧兜底。
    """
    dest.mkdir(parents=True, exist_ok=True)
    name = f"forgeform-{tag}.zip"
    urls = mirror_urls(f"releases/download/{tag}/{name}")
    meta = _manifest_asset(name)
    # 快速路径：清单给了 bytes/sha，Gitee/站点资产与清单一致，直接下（不等慢镜像 HEAD）。
    if meta and meta.get("bytes"):
        direct = [u for u in urls if "gitee.com" in u] + [u for u in urls if u.startswith(SITE_DOWNLOADS)]
        for url in direct:
            out = dest / name
            log(f"  源：{url.split('/')[2]} / {name}（{meta['bytes']/1024/1024:.1f} MB）")
            try:
                _download(url, out, int(meta["bytes"]), False, conns=1)
                if _sha256(out) != meta.get("sha256", ""):
                    raise RuntimeError("SHA256 不匹配")
                if not _zip_ok(out):
                    raise RuntimeError("zip 校验失败")
                root = _extract(out, dest)
                out.unlink(missing_ok=True)
                return _flatten(root, dest)
            except Exception as exc:
                log(f"  失败（{type(exc).__name__}: {str(exc)[:60]}），换源")
                try:
                    out.unlink(missing_ok=True)
                except Exception:
                    pass
    cands = _head_many(urls)
    if not cands:
        return None
    # 清单 sha 匹配的源优先；GitHub 重建包大小不同，只在无匹配时作为校验 CRC 的兜底。
    expected = meta.get("sha256", "")
    preferred = [c for c in cands if not expected or c[1] == meta.get("bytes")]
    fallback = [c for c in cands if c not in preferred]
    for group in (preferred, fallback):
        if not group:
            continue
        # 站点资产放最后：探针快但整包容易卡尾；先试 Gitee/gh-proxy/GitHub。
        cdn = [c for c in group if not c[0].startswith(SITE_DOWNLOADS)]
        site = [c for c in group if c[0].startswith(SITE_DOWNLOADS)]
        ranked = _rank_sources(cdn) if cdn else []
        ordered = [r[1] for r in ranked] + [c[0] for c in cdn if c[0] not in {r[1] for r in ranked}]
        ordered += [c[0] for c in site]
        for url in ordered:
            size, ranges = next(((c[1], c[2]) for c in group if c[0] == url), (0, False))
            if size <= 0:
                continue
            out = dest / name
            log(f"  源：{url.split('/')[2]} / {name}（{size/1024/1024:.1f} MB）")
            try:
                if out.is_file() and _zip_ok(out):
                    if not expected or _sha256(out) == expected:
                        log("  已有完整压缩包，直接解压")
                        root = _extract(out, dest)
                        out.unlink(missing_ok=True)
                        return _flatten(root, dest)
                _download(url, out, size, ranges, conns=1)
                if expected and _sha256(out) != expected:
                    raise RuntimeError("SHA256 不匹配")
                if not _zip_ok(out):
                    raise RuntimeError("zip 校验失败")
                root = _extract(out, dest)
                out.unlink(missing_ok=True)
                return _flatten(root, dest)
            except Exception as exc:
                log(f"  失败（{type(exc).__name__}: {str(exc)[:60]}），换源")
                try:
                    out.unlink(missing_ok=True)
                except Exception:
                    pass
    return None


def _download(url: str, dest: Path, size: int, ranges: bool, conns: int = 8) -> None:
    tmp = dest.with_suffix(dest.suffix + ".part")
    tmp.parent.mkdir(parents=True, exist_ok=True)
    # A previous sparse or interrupted file is not proof of completed ranges.
    tmp.write_bytes(b"")

    done = [0]
    lock = threading.Lock()
    t0 = time.time()

    def worker(start: int, end: int) -> None:
        headers = {"Range": f"bytes={start}-{end}"} if end >= 0 else {}
        for attempt in range(3):
            try:
                with _req(url, headers=headers, stream=True, timeout=(20, 120)) as r:
                    if end >= 0:
                        content_range = r.headers.get('content-range', '')
                        if r.status_code != 206 or content_range != f'bytes {start}-{end}/{size}':
                            raise RuntimeError('服务器未返回请求的分片')
                    elif r.status_code != 200:
                        raise RuntimeError(f"HTTP {r.status_code}")
                    pos = start
                    with open(tmp, "r+b") as f:
                        f.seek(pos)
                        for chunk in r.iter_content(CHUNK):
                            if not chunk:
                                continue
                            limit = end + 1 if end >= 0 else size
                            if pos + len(chunk) > limit:
                                raise RuntimeError('服务器返回的数据超出预期')
                            f.write(chunk)
                            pos += len(chunk)
                            with lock:
                                done[0] += len(chunk)
                    if pos != (end + 1 if end >= 0 else size):
                        raise RuntimeError('下载内容不完整')
                return
            except Exception:
                if attempt == 2:
                    raise
                time.sleep(1.5)

    if ranges and conns > 1 and size > 16 * CHUNK:
        step = size // conns
        spans = [(i * step, size - 1 if i == conns - 1 else (i + 1) * step - 1)
                 for i in range(conns)]
    else:
        spans = [(0, -1)]
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(spans)) as pool:
        futures = [pool.submit(worker, start, end) for start, end in spans]
        pending = set(futures)
        while pending:
            _, pending = concurrent.futures.wait(pending, timeout=1)
            mb = min(done[0], size) / 1024 / 1024
            sys.stdout.write(f"\r  下载 {mb:.1f} / {size/1024/1024:.1f} MB")
            sys.stdout.flush()
        for future in futures:
            future.result()
    sys.stdout.write("\n")
    got = tmp.stat().st_size
    if size and got != size:
        raise RuntimeError(f"下载字节不符：{got:,} / {size:,}")
    os.replace(tmp, dest)
    log(f"  ✓ 下载完成：{dest.name}（{(time.time()-t0):.0f}s）")


def _stream_tar(url: str, size: int, dest: Path) -> Path:
    """边下边解：下载端写进管道，tar 端顺序读取并解压。"""
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    r_fd, w_fd = os.pipe()
    err: list[BaseException] = []
    done = [0]
    t0 = time.time()

    def pump() -> None:
        try:
            with _req(url, stream=True, timeout=(20, 180)) as r:
                if r.status_code != 200:
                    raise RuntimeError(f"HTTP {r.status_code}")
                with os.fdopen(w_fd, "wb", closefd=True) as w:
                    for chunk in r.iter_content(CHUNK):
                        if not chunk:
                            continue
                        w.write(chunk)
                        done[0] += len(chunk)
                        pct = (done[0] / size * 100) if size else 0
                        mb = done[0] / 1024 / 1024
                        sp = mb / max(time.time() - t0, 0.1)
                        sys.stdout.write(f"\r  下载+解压 {mb:7.1f} / {size/1024/1024:.1f} MB  "
                                         f"{sp:5.1f} MB/s  {pct:5.1f}%")
                        sys.stdout.flush()
        except BaseException as e:  # 传回主线程
            err.append(e)
            try:
                os.close(w_fd)
            except Exception:
                pass

    th = threading.Thread(target=pump, daemon=True)
    th.start()
    try:
        with os.fdopen(r_fd, "rb", closefd=True) as rp:
            with tarfile.open(fileobj=rp, mode="r|*") as tf:
                tf.extractall(dest)
    except BaseException:
        th.join(timeout=1)
        raise
    th.join()
    sys.stdout.write("\n")
    if err:
        raise err[0]
    if size and done[0] != size:
        raise RuntimeError(f"下载字节不符：{done[0]:,} / {size:,}")
    kids = [q for q in dest.iterdir() if q.is_dir()]
    return next((q for q in kids if (q / "VERSION").is_file()), kids[0] if kids else dest)


def _extract(pkg: Path, dest: Path) -> Path:
    """解压；tar 走流式（边读边写），zip 直接解。返回项目根目录。"""
    dest.mkdir(parents=True, exist_ok=True)
    if pkg.suffix == ".tar":
        log("  解压（tar，顺序读取）…")
        with tarfile.open(pkg, "r:*") as tf:
            tf.extractall(dest)
    else:
        log("  解压（zip）…")
        with zipfile.ZipFile(pkg) as z:
            z.extractall(dest)
    kids = [p for p in dest.iterdir() if p.is_dir()]
    root = next((p for p in kids if (p / "VERSION").is_file()), kids[0] if kids else dest)
    return root


_PRESERVE = {"config.json", "outputs", "projects", "logs", "models",
             "temp", ".venv", "node_modules", ".git"}


def _merge_into(root: Path, dest: Path) -> Path:
    """把 root 的内容合并进已存在的 dest；用户数据目录不动。"""
    import shutil
    for item in list(root.iterdir()):
        target = dest / item.name
        if item.name in _PRESERVE and target.exists():
            continue
        if item.is_dir():
            if target.exists() and target.is_dir():
                _merge_into(item, target)
                continue
            if target.exists():
                shutil.rmtree(target, ignore_errors=True)
            shutil.copytree(item, target)
        else:
            try:
                shutil.copy2(item, target)
            except PermissionError:
                # 2026-12-18：升级时目标文件可能被正在运行的服务/杀软锁住。
                # 同大小视为未变内容（如 motion_pack.py），跳过；其余仍报错。
                if target.exists() and target.is_file() and target.stat().st_size == item.stat().st_size:
                    log(f"  ⚠ 文件被占用，内容大小相同，跳过：{item.name}")
                    continue
                raise
    # 内容都合并过去了，剩下的空壳/副本整棵删掉
    import shutil as _sh
    _sh.rmtree(root, ignore_errors=True)
    return dest


def _flatten(root: Path, dest: Path) -> Path:
    """如果解压出来只有一层 forgeform-vX 目录，把内容摊平到 dest。"""
    root, dest = Path(root), Path(dest)
    try:
        if root.resolve() == dest.resolve():
            return root
        # 2026-11-29：已装过 → 合并覆盖（保留用户数据），不要套一层新目录
        if (dest / "app.py").is_file():
            print("  覆盖安装：合并源码，保留 config/outputs/projects/logs/models")
            return _merge_into(root, dest)
        kids = [q for q in dest.iterdir() if q.name != root.name]
        if kids:
            return root
        for item in list(root.iterdir()):
            item.rename(dest / item.name)
        root.rmdir()
        return dest
    except Exception:
        return root


def _same_path(a, b) -> bool:
    try:
        return os.path.normcase(os.path.abspath(str(a))) == os.path.normcase(os.path.abspath(str(b)))
    except Exception:
        return False


def _desktop_dir() -> Path:
    """Best-effort real Desktop (handles common OneDrive redirection)."""
    cands = []
    for env in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        base = os.environ.get(env)
        if base:
            cands.append(Path(base) / "Desktop")
    cands.append(Path.home() / "Desktop")
    for p in cands:
        try:
            if p.is_dir():
                return p
        except Exception:
            pass
    return cands[-1]


def normalize_dest(dest, desktop=None, home=None) -> Path:
    """Never install into a drive root or the Desktop root.

    Desktop -> Desktop/ForgeForm (one folder, no scattered app dirs);
    D:\\ -> D:\\ForgeForm; <user profile> -> <profile>/ForgeForm.
    """
    p = Path(dest).expanduser()
    if not p.is_absolute():
        p = Path.cwd() / p
    p = Path(os.path.abspath(str(p)))
    if p.parent == p:  # drive root / filesystem root
        return p / "ForgeForm"
    desktop = _desktop_dir() if desktop is None else Path(desktop)
    home = Path.home() if home is None else Path(home)
    if desktop and _same_path(p, desktop):
        return p / "ForgeForm"
    if home and _same_path(p, home):
        return p / "ForgeForm"
    return p


def _local_drives() -> list[tuple[str, float]]:
    """[(letter, free_gb)] for local fixed/removable drives; excludes CD/network."""
    if os.name != "nt":
        return []
    out = []
    import string
    for letter in string.ascii_uppercase:
        root = f"{letter}:\\"
        try:
            if not os.path.exists(root):
                continue
            kind = 0
            try:
                import ctypes
                kind = int(ctypes.windll.kernel32.GetDriveTypeW(root))
            except Exception:
                kind = 3
            if kind not in (2, 3):  # removable / fixed
                continue
            out.append((letter, round(shutil.disk_usage(root).free / (1024 ** 3), 1)))
        except Exception:
            pass
    return out


def choose_default_dest(drives=None, home=None) -> Path:
    """Non-C first; C only when no non-C drive has usable space."""
    items = list(_local_drives() if drives is None else drives)
    home = Path.home() if home is None else Path(home)
    norm = []
    for d in items:
        if isinstance(d, dict):
            name, free = str(d.get("name") or d.get("Name") or "").rstrip(":\\").upper(), float(d.get("free") or d.get("Free") or 0)
        else:
            name, free = str(d[0]).rstrip(":\\").upper(), float(d[1])
        norm.append((name, free))
    # 1) D: with >=30 GB is the preferred default.
    for name, free in norm:
        if name == "D" and free >= 30:
            return Path("D:/ForgeForm")
    # 2) any non-C with >=30 GB, largest free.
    nonc = [(n, f) for n, f in norm if n != "C"]
    best = max((x for x in nonc if x[1] >= 30), key=lambda x: x[1], default=None)
    if not best:
        # 3) non-C with >=10 GB is still better than filling C.
        best = max((x for x in nonc if x[1] >= 10), key=lambda x: x[1], default=None)
    if best:
        return Path(f"{best[0]}:/ForgeForm")
    # 4) only C has usable space.
    return home / "ForgeForm"


def install(tag: str, dest: Path, local: str = "") -> int:
    dest = normalize_dest(Path(dest)) if dest else choose_default_dest()
    dest.mkdir(parents=True, exist_ok=True)
    if not tag:
        tag = resolve_tag()
        if not tag:
            raise SystemExit("解析不到最新版本（网络问题），请稍后重试")
    log(f"  目标版本：{tag}")
    if not local:
        # 新主路径：精简 zip（约 3MB）+ 最快源 + 单连接，避免 47MB tar 单连接卡慢。
        fast = _install_fast(tag, dest)
        if fast is not None:
            log(f"  ✓ 已解压到：{fast}")
            print("RESULT_ROOT=" + str(fast), flush=True)
            return 0
        # 旧兜底：tar 逐源流式（或下完再解）
        for url in mirror_urls(f"releases/download/{tag}/forgeform-{tag}.tar"):
            size, _ranges = _head(url)
            if size <= 0:
                continue
            log(f"  源：{url.split('/')[2]} / tar {size/1024/1024:.1f} MB → 边下边解")
            try:
                root = _stream_tar(url, size, dest)
                root = _flatten(root, dest)
                log(f"  ✓ 已解压到：{root}")
                print("RESULT_ROOT=" + str(root), flush=True)
                return 0
            except Exception as e:
                log(f"  ✗ 流式失败（{type(e).__name__}），改用下载后解压")
                break
    pkg = _pick_asset(tag, dest, local)
    root = _extract(pkg, dest)
    root = _flatten(root, dest)
    log(f"  ✓ 已解压到：{root}")
    print("RESULT_ROOT=" + str(root), flush=True)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["plan", "install", "tag"])
    ap.add_argument("--tag", default="")
    ap.add_argument("--dest", default="", help="安装目录；留空自动选非 C 盘（桌面会自动归到 桌面/ForgeForm）")
    ap.add_argument("--local", default="")
    ns = ap.parse_args()

    if ns.action == "plan":
        print(json.dumps(probe(), ensure_ascii=False))
        return 0
    if ns.action == "tag":
        print(resolve_tag())
        return 0
    return install(ns.tag, Path(ns.dest) if ns.dest else None, ns.local)


if __name__ == "__main__":
    raise SystemExit(main())
