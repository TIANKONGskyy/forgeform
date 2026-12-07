# -*- coding: utf-8 -*-
"""实测铸想会用到的所有下载源：延迟 + 真实下载速度（2026-12-07）。

只读探测：每个源取前 512 KB 测速，不落盘、不改变任何配置。
输出按「可用/慢/不可用」分组，供决定要不要换源。
"""
from __future__ import annotations

import concurrent.futures as cf
import socket
import time
import urllib.error
import urllib.request

CHUNK = 512 * 1024
TIMEOUT = 20
UA = {"User-Agent": "Mozilla/5.0 ForgeForm/1.0", "Range": f"bytes=0-{CHUNK - 1}"}

# (名称, URL, 用途)
TARGETS = [
    # ---- 更新 / 安装包 ----
    ("GitHub API (release)", "https://api.github.com/repos/TIANKONGskyy/forgeform/releases/latest", "更新检查"),
    ("gh-proxy API", "https://gh-proxy.com/https://api.github.com/repos/TIANKONGskyy/forgeform/releases/latest", "更新检查镜像"),
    ("gh-proxy 下载", "https://gh-proxy.com/https://github.com/TIANKONGskyy/forgeform/releases/download/v4.6.11/forgeform-v4.6.11.zip", "安装包镜像"),
    ("ghfast.top 下载", "https://ghfast.top/https://github.com/TIANKONGskyy/forgeform/releases/download/v4.6.11/forgeform-v4.6.11.zip", "安装包镜像"),
    ("GitHub 直连下载", "https://github.com/TIANKONGskyy/forgeform/releases/download/v4.6.11/forgeform-v4.6.11.zip", "安装包"),
    # ---- Python 包 ----
    ("pypi 官方", "https://pypi.org/simple/hy3dgen/", "pip 源"),
    ("阿里云 pypi", "https://mirrors.aliyun.com/pypi/simple/hy3dgen/", "pip 源"),
    ("清华 pypi", "https://pypi.tuna.tsinghua.edu.cn/simple/hy3dgen/", "pip 源"),
    ("中科大 pypi", "https://mirrors.ustc.edu.cn/pypi/simple/hy3dgen/", "pip 源"),
    ("腾讯云 pypi", "https://mirrors.cloud.tencent.com/pypi/simple/hy3dgen/", "pip 源"),
    # ---- torch 轮子 ----
    ("pytorch 官方 cu126", "https://download.pytorch.org/whl/cu126", "torch 源"),
    ("阿里云 pytorch-wheels", "https://mirrors.aliyun.com/pytorch-wheels/cu126/", "torch 源"),
    # ---- 模型权重 ----
    ("HF 直连", "https://huggingface.co/Comfy-Org/z_image_turbo/resolve/main/split_files/diffusion_models/z_image_turbo_bf16.safetensors", "模型下载"),
    ("hf-mirror", "https://hf-mirror.com/Comfy-Org/z_image_turbo/resolve/main/split_files/diffusion_models/z_image_turbo_bf16.safetensors", "模型下载镜像"),
    ("ModelScope", "https://www.modelscope.cn/models", "模型下载镜像"),
    # ---- 第三方组件 ----
    ("ComfyUI 源码 (gh-proxy)", "https://gh-proxy.com/https://codeload.github.com/comfyanonymous/ComfyUI/zip/refs/heads/master", "ComfyUI"),
    ("ComfyUI 源码 (ghfast)", "https://ghfast.top/https://codeload.github.com/comfyanonymous/ComfyUI/zip/refs/heads/master", "ComfyUI"),
    ("ComfyUI portable (gh-proxy)", "https://gh-proxy.com/https://github.com/comfyanonymous/ComfyUI/releases/latest/download/ComfyUI_windows_portable_nvidia.7z", "ComfyUI"),
    ("Ollama 安装包", "https://github.com/ollama/ollama/releases/latest/download/OllamaSetup.exe", "Ollama"),
    ("Ollama 模型库", "https://registry.ollama.ai/v2/library/qwen2.5/manifests/latest", "Ollama 模型"),
    ("Hunyuan3D 源码", "https://gh-proxy.com/https://github.com/Tencent-Hunyuan/Hunyuan3D-2/archive/refs/heads/main.zip", "建模组件"),
    ("rembg u2netp", "https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2netp.onnx", "抠图模型"),
]


def probe(name: str, url: str, use: str) -> dict:
    is_ollama = "registry.ollama.ai" in url
    headers = dict(UA)
    if is_ollama:
        headers.pop("Range", None)          # manifest 不支持 Range
    req = urllib.request.Request(url, headers=headers)
    t0 = time.perf_counter()
    got = 0
    status = 0
    err = ""
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            status = getattr(r, "status", 200) or 200
            while got < CHUNK:
                buf = r.read(65536)
                if not buf:
                    break
                got += len(buf)
    except urllib.error.HTTPError as exc:
        status = exc.code
        err = f"HTTP {exc.code}"
    except (urllib.error.URLError, socket.timeout, TimeoutError) as exc:
        err = f"{type(exc).__name__}: {getattr(exc, 'reason', exc)}"[:80]
    except Exception as exc:                      # noqa: BLE001
        err = f"{type(exc).__name__}: {exc}"[:80]
    el = max(time.perf_counter() - t0, 0.001)
    mbps = (got / 1048576) / el
    return {"name": name, "use": use, "status": status, "bytes": got,
            "seconds": round(el, 2), "mbps": round(mbps, 2), "error": err}


def main() -> int:
    results = []
    with cf.ThreadPoolExecutor(max_workers=10) as pool:
        futs = {pool.submit(probe, n, u, w): n for n, u, w in TARGETS}
        for f in cf.as_completed(futs):
            results.append(f.result())

    def rank(r):
        return (0 if r["bytes"] > 0 else 1, -r["mbps"])

    results.sort(key=rank)
    ok = [r for r in results if r["bytes"] >= 60000 and r["mbps"] >= 0.5]
    slow = [r for r in results if r["bytes"] > 0 and (r["mbps"] < 0.5 or r["bytes"] < 60000)]
    bad = [r for r in results if r["bytes"] == 0]

    def line(r):
        return (f"{r['name']:<28} {r['use']:<10} {r['status']:>4} "
                f"{r['bytes'] / 1024:>8.0f} KB {r['seconds']:>6.2f}s {r['mbps']:>7.2f} MB/s {r['error']}")

    print("=== 可用 ===")
    for r in ok:
        print(line(r))
    print("\n=== 慢 / 不完整 ===")
    for r in slow:
        print(line(r))
    print("\n=== 不可用 ===")
    for r in bad:
        print(line(r))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
