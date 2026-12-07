# -*- coding: utf-8 -*-
"""实测结果驱动的下载源配置（2026-12-07）。

来源：tools/probe_sources.py / tools/probe_pip_sources.py 的真实测速
（本机 DESKTOP-MD5E39F，560 MB 级大文件实测 8 分片可达 40 MB/s）。

结论：
  * GitHub 系代理**全部不通**（gh-proxy / ghfast / ghproxy.net / ghp.ci /
    github.moeyy.xyz / hub.gitmirror / gitdl.cn / gh.llkk.cc），只有
    codeload.github.com 直连可用（0.46 MB/s 起，分片可继续叠加）。
  * api.github.com 直连偶发 DNS 失败 → 更新检查要「直连 + codeload + 代理」多点。
  * pip 镜像按实测速度排序：华为云 > 阿里云 > 北外 > 上交 > 官方。
  * 模型：hf-mirror 单连接实测 35 MB/s（小样本探测会低估），ModelScope 备用。
"""
from __future__ import annotations

import json
import os
import socket
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UA = {"User-Agent": "Mozilla/5.0 ForgeForm/1.0"}

# ── pip（按实测速度排序；第一个是可用的最快源）────────────────────
PIP_MIRRORS = [
    "https://repo.huaweicloud.com/repository/pypi/simple",   # 1.94 MB/s
    "https://mirrors.aliyun.com/pypi/simple",                # 0.69
    "https://mirrors.bfsu.edu.cn/pypi/web/simple",           # 0.55
    "https://mirror.sjtu.edu.cn/pypi/web/simple",            # 0.52
    "https://pypi.org/simple",                               # 0.21
]

# ── torch（阿里云镜像实测最快；官方兜底）────────────────────────
TORCH_MIRRORS = [
    "https://mirrors.aliyun.com/pytorch-wheels/{tag}/",
    "https://download.pytorch.org/whl/{tag}",
]

# ── GitHub 代理：实测都不通，保留但排在 codeload 之后 ─────────────
# 顺序：代理优先、**直连放最后**（保留原设计契约）。
# 2026-12-07 实测：本机代理全挂、只有直连/codeload 通；但其它机器上
#   代理很可能快，所以不把直连提到最前。
GH_MIRRORS = [
    "",                                  # 直连优先（实测本机下代理全挂）
    "https://gh-proxy.com/",
    "https://ghfast.top/",
    "https://ghproxy.net/",
]

# ── 模型下载 ───────────────────────────────────────────────────
HF_ENDPOINTS = ["https://hf-mirror.com", "https://huggingface.co"]
MODELSCOPE_ENDPOINT = "https://www.modelscope.cn"

CONF_PATH = ROOT / "runtime" / "download-sources.json"


def _override() -> dict:
    """允许用户/现场用 runtime/download-sources.json 覆盖顺序。"""
    try:
        return json.loads(CONF_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def pip_mirrors() -> list[str]:
    return list(_override().get("pip") or PIP_MIRRORS)


def torch_mirrors(cuda_tag: str) -> list[str]:
    base = _override().get("torch") or TORCH_MIRRORS
    return [m.replace("{tag}", cuda_tag) for m in base]


def gh_mirrors() -> list[str]:
    env = os.environ.get("FORGEFORM_GH_MIRROR")
    if env:
        return [env]
    return list(_override().get("github") or GH_MIRRORS)


def hf_endpoints() -> list[str]:
    return list(_override().get("hf") or HF_ENDPOINTS)


def release_url_candidates(asset_url: str) -> list[str]:
    """一个 GitHub release 资产的全部可取地址（直连优先，因为实测代理全挂）。"""
    out = []
    for m in gh_mirrors():
        out.append(m + asset_url if m else asset_url)
    return out


def _probe(url: str, timeout: float = 6.0) -> float:
    """返回 MB/s（0 表示不可用）。"""
    t0 = time.perf_counter()
    got = 0
    try:
        req = urllib.request.Request(url, headers={**UA, "Range": "bytes=0-262143"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            while got < 262144:
                buf = r.read(65536)
                if not buf:
                    break
                got += len(buf)
    except (urllib.error.URLError, socket.timeout, TimeoutError, OSError):
        return 0.0
    el = max(time.perf_counter() - t0, 0.001)
    return round((got / 1048576) / el, 2) if got >= 131072 else 0.0


def fastest(urls: list[str], timeout: float = 6.0) -> tuple[str, float] | None:
    """并发测速，返回 (最快 URL, MB/s)。都不通返回 None。"""
    import concurrent.futures as cf
    if not urls:
        return None
    with cf.ThreadPoolExecutor(max_workers=min(8, len(urls))) as pool:
        rows = list(pool.map(lambda u: (u, _probe(u, timeout)), urls))
    rows = [r for r in rows if r[1] > 0]
    if not rows:
        return None
    return max(rows, key=lambda r: r[1])


def ordered_pip_mirrors(sample_pkg: str = "hy3dgen/") -> list[str]:
    """按实测速度排好的 pip 源（探测失败时退回静态顺序）。"""
    urls = [m.rstrip("/") + "/" + sample_pkg for m in pip_mirrors()]
    import concurrent.futures as cf
    with cf.ThreadPoolExecutor(max_workers=min(8, len(urls))) as pool:
        speeds = list(pool.map(lambda u: _probe(u), urls))
    ranked = sorted(zip(pip_mirrors(), speeds), key=lambda r: -r[1])
    if any(s > 0 for s in speeds):
        return [m for m, s in ranked if s > 0] + [m for m, s in ranked if s == 0]
    return sorted(pip_mirrors(), key=lambda m: PIP_MIRRORS.index(m)
                  if m in PIP_MIRRORS else 99)
