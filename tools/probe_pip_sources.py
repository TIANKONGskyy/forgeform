# -*- coding: utf-8 -*-
"""补测：pip / torch 各源下载**真实 wheel** 的速度（索引页太小，不算数）。"""
from __future__ import annotations

import concurrent.futures as cf
import json
import re
import socket
import time
import urllib.error
import urllib.request

CHUNK = 512 * 1024
TIMEOUT = 20
UA = {"User-Agent": "Mozilla/5.0 ForgeForm/1.0"}

MIRRORS = [
    ("pypi 官方", "https://pypi.org/simple", ""),
    ("阿里云", "https://mirrors.aliyun.com/pypi/simple", ""),
    ("清华", "https://pypi.tuna.tsinghua.edu.cn/simple", ""),
    ("中科大", "https://mirrors.ustc.edu.cn/pypi/simple", ""),
    ("腾讯云", "https://mirrors.cloud.tencent.com/pypi/simple", ""),
]
PKG = "hy3dgen"


def latest_wheel(base: str, host: str) -> str:
    idx = f"{base.rstrip('/')}/{PKG}/"
    req = urllib.request.Request(idx, headers=UA)
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        html = r.read().decode("utf-8", "ignore")
    files = re.findall(r'href="([^"]+\.whl)[^"]*"', html)
    if not files:
        return ""
    url = files[-1]
    if url.startswith("/"):
        url = f"https://{host}{url}"
    elif url.startswith("./") or url.startswith("../"):
        url = idx.rstrip("/") + "/" + url.lstrip("./")
    return url


def timed(url: str) -> dict:
    req = urllib.request.Request(url, headers={**UA, "Range": f"bytes=0-{CHUNK - 1}"})
    t0 = time.perf_counter()
    got = 0
    err = ""
    status = 0
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            status = getattr(r, "status", 200) or 200
            while got < CHUNK:
                b = r.read(65536)
                if not b:
                    break
                got += len(b)
    except urllib.error.HTTPError as exc:
        status, err = exc.code, f"HTTP {exc.code}"
    except (urllib.error.URLError, socket.timeout, TimeoutError) as exc:
        err = f"{type(exc).__name__}: {getattr(exc, 'reason', exc)}"[:70]
    except Exception as exc:                       # noqa: BLE001
        err = f"{type(exc).__name__}: {exc}"[:70]
    el = max(time.perf_counter() - t0, 0.001)
    return {"status": status, "bytes": got, "seconds": round(el, 2),
            "mbps": round((got / 1048576) / el, 2), "error": err, "url": url[:70]}


def main() -> int:
    jobs = []
    with cf.ThreadPoolExecutor(max_workers=5) as pool:
        for name, base, host in MIRRORS:
            jobs.append((name, base, host, pool.submit(lambda b=base, h=host: latest_wheel(b, h))))
        rows = []
        for name, base, host, fut in jobs:
            try:
                url = fut.result()
            except Exception as exc:               # noqa: BLE001
                rows.append((name, url := "", {"status": 0, "bytes": 0, "seconds": 0,
                                               "mbps": 0, "error": f"index: {type(exc).__name__}",
                                               "url": ""}))
                continue
            rows.append((name, url, timed(url) if url else {"status": 0, "bytes": 0,
                                                            "seconds": 0, "mbps": 0,
                                                            "error": "no wheel", "url": ""}))
        for name, url, r in rows:
            print(f"{name:<10} {r['status']:>4} {r['bytes'] / 1024:>7.0f} KB {r['seconds']:>6.2f}s "
                  f"{r['mbps']:>6.2f} MB/s {r['error']}")
    # torch 源 —— 直接拉 wheel 前 512KB
    torch_rows = []
    for name, url in (
        ("阿里云 torch", "https://mirrors.aliyun.com/pytorch-wheels/cu126/torch/"),
        ("官方 torch", "https://download.pytorch.org/whl/cu126/torch/"),
    ):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                html = r.read().decode("utf-8", "ignore")
            wheels = re.findall(r'href="([^"]+\.whl)[^"]*"', html)
            cand = [w for w in wheels if "cp312" in w and "win_amd64" in w]
            target = (cand or wheels)[-1] if (cand or wheels) else ""
            full = target if target.startswith("http") else url.rstrip("/") + "/" + target.rsplit("/", 1)[-1]
            torch_rows.append((name, full, timed(full) if full else {"status": 0, "bytes": 0,
                                                                     "seconds": 0, "mbps": 0,
                                                                     "error": "no wheel", "url": ""}))
        except Exception as exc:                   # noqa: BLE001
            torch_rows.append((name, "", {"status": 0, "bytes": 0, "seconds": 0, "mbps": 0,
                                          "error": f"{type(exc).__name__}", "url": ""}))
    print()
    for name, url, r in torch_rows:
        print(f"{name:<12} {r['status']:>4} {r['bytes'] / 1024:>7.0f} KB {r['seconds']:>6.2f}s "
              f"{r['mbps']:>6.2f} MB/s {r['error']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
