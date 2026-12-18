# -*- coding: utf-8 -*-
"""星枢一键装：GPU 内核 + 2B GGUF，全程不需要装 Ollama。

模型直接取 Ollama registry 的 GGUF blob（公开、支持 Range、可续传），
只把文件放进 models/llm/，不安装 Ollama 运行时。

用法：
    python tools/fetch_xingshu.py                 # 引擎 + 模型 + 写配置 + 验证
    python tools/fetch_xingshu.py --dry-run
    python tools/fetch_xingshu.py --engine-only
    python tools/fetch_xingshu.py --model-only

退出码：0 成功；2 下载/安装失败（可重跑续传）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODEL_ID = "qwen3.5-2b-q4_K_M"
# 2026-12-18（邮箱 #167 后续）：Ollama registry 只有 1.36MB/s（1.27GB 要 16 分钟）。
# 改用同一模型同量化的 unsloth Q4_K_M GGUF：ModelScope 实测 34MB/s、hf-mirror 18.7MB/s。
MODEL_BYTES = 1_280_835_840
MODEL_SHA = "aaf42c8b7c3cab2bf3d69c355048d4a0ee9973d48f16c731c0520ee914699223"
MODEL_URL = ("https://modelscope.cn/models/unsloth/Qwen3.5-2B-GGUF/resolve/master/"
             "Qwen3.5-2B-Q4_K_M.gguf")
FALLBACK_URLS = [
    "https://hf-mirror.com/unsloth/Qwen3.5-2B-GGUF/resolve/main/Qwen3.5-2B-Q4_K_M.gguf",
]
# 老版本（Ollama blob）已装可继续用；--url 指向 registry 时仍按老字节/SHA 校验。
LEGACY_BYTES = 1_274_396_992
LEGACY_SHA = "20cb277f0967ace47b0b5d5658e5e494a88937f7378b74b5a266496400938f4c"
LEGACY_URL = ("https://registry.ollama.ai/v2/library/qwen3.5/blobs/"
              "sha256:" + LEGACY_SHA)
DEST = ROOT / "models" / "llm" / f"{MODEL_ID}.gguf"
OPENAI_URL = "http://127.0.0.1:8090/v1"
OPENAI_ROOT = "http://127.0.0.1:8090"


def say(msg: str) -> None:
    print(msg, flush=True)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(8 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _download(url: str, dest: Path, expected: int = 0) -> None:
    """走 fetch_model 的断点/多连接下载器（ModelScope 4 线程；Ollama 自动单线程）。"""
    from tools.fetch_model import download_file

    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and expected and dest.stat().st_size != expected:
        dest.unlink()
    if not download_file(url, dest, expected, threads=4, retries=2):
        raise RuntimeError(f"下载未完成：{url}")


def ensure_model(dry: bool = False, url: str = MODEL_URL) -> bool:
    legacy = url == LEGACY_URL or "registry.ollama.ai" in url
    expected, sha = (LEGACY_BYTES, LEGACY_SHA) if legacy else (MODEL_BYTES, MODEL_SHA)
    if DEST.is_file() and DEST.stat().st_size in (MODEL_BYTES, LEGACY_BYTES):
        want = LEGACY_SHA if DEST.stat().st_size == LEGACY_BYTES else MODEL_SHA
        if _sha256(DEST).lower() == want:
            say(f"模型已存在：{DEST}（{DEST.stat().st_size / 1024 ** 3:.2f} GB）")
            return True
    say(f"下载 2B GGUF（{expected / 1024 ** 3:.2f} GB，ModelScope/hf-mirror 多源，不装 Ollama）")
    if dry:
        say(f"  [dry-run] {url} -> {DEST}")
        return True
    sources = [url] + ([] if legacy else list(FALLBACK_URLS))
    errors: list[str] = []
    for src in sources:
        try:
            if DEST.exists():
                DEST.unlink()
            _download(src, DEST, expected)
            if DEST.stat().st_size != expected:
                raise RuntimeError(f"大小不对：{DEST.stat().st_size} != {expected}")
            got = _sha256(DEST)
            if got.lower() != sha:
                raise RuntimeError(f"SHA256 不对：{got}")
            say(f"模型就绪：{DEST}（来源 {src.split('/')[2]}）")
            return True
        except Exception as exc:                    # noqa: BLE001
            errors.append(f"{src.split('/')[2]}: {type(exc).__name__}: {exc}")
            DEST.unlink(missing_ok=True)
            say(f"  源失败（{src.split('/')[2]}）：{type(exc).__name__}: {exc}")
    raise RuntimeError("所有 GGUF 源都失败：" + "；".join(errors))


def ensure_engine(dry: bool = False) -> bool:
    for name in ("llama-cuda", "llama-vulkan", "llama"):
        exe = ROOT / "runtime" / name / "llama-server.exe"
        if exe.is_file():
            say(f"引擎已存在：{exe}")
            return True
    say("安装 llama.cpp GPU 内核（自动 CUDA/Vulkan，走镜像）")
    if dry:
        say("  [dry-run] tools/install_llama_gpu.ps1")
        return True
    script = ROOT / "tools" / "install_llama_gpu.ps1"
    if not script.is_file():
        raise RuntimeError(f"找不到 {script}")
    cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)]
    rc = subprocess.call(cmd)
    if rc != 0:
        raise RuntimeError(f"引擎安装失败（exit {rc}）")
    for name in ("llama-cuda", "llama-vulkan", "llama"):
        if (ROOT / "runtime" / name / "llama-server.exe").is_file():
            return True
    raise RuntimeError("引擎装完但没找到 llama-server.exe")


def write_config() -> None:
    cfg_path = ROOT / "config.json"
    cfg = {}
    if cfg_path.is_file():
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
        except Exception:
            cfg = {}
    agent = cfg.setdefault("agent", {})
    agent["provider"] = "openai"
    agent["openai_url"] = OPENAI_URL
    agent["openai_model"] = MODEL_ID
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    say(f"配置已写入：provider=openai / {MODEL_ID}")


def _http_json(url: str, payload: dict | None = None, timeout: int = 30) -> dict:
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data,
                                 headers={"Content-Type": "application/json"},
                                 method="POST" if data is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def _wait_service(timeout: float = 30) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            _http_json(OPENAI_ROOT + "/health", timeout=2)
            return True
        except Exception:
            time.sleep(0.5)
    return False


def verify() -> None:
    if not _wait_service(2):
        say("启动星枢服务…")
        subprocess.Popen([sys.executable, str(ROOT / "tools" / "ff_llm.py"),
                          "--port", "8090"], cwd=str(ROOT),
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if not _wait_service(30):
            raise RuntimeError("星枢服务 30 秒内没起来")
    say("加载模型…")
    load = _http_json(OPENAI_ROOT + "/load", {"model": MODEL_ID}, timeout=300)
    say(f"  {load}")
    body = {"model": MODEL_ID, "messages": [{"role": "user", "content": "只回复两个字：你好"}],
            "max_tokens": 16, "stream": False}
    t0 = time.time()
    r = _http_json(OPENAI_URL + "/chat/completions", body, timeout=300)
    answer = ((r.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    say(f"  {time.time() - t0:.2f}s -> {answer[:40]}")
    say(f"  metrics: {_http_json(OPENAI_ROOT + '/metrics', timeout=10)}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="星枢一键装：llama.cpp 引擎 + 2B GGUF，不装 Ollama")
    ap.add_argument("--engine-only", action="store_true")
    ap.add_argument("--model-only", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-verify", action="store_true")
    ap.add_argument("--url", default=MODEL_URL, help="GGUF 下载地址（默认 ModelScope Q4_K_M）")
    ns = ap.parse_args(argv)
    try:
        if not ns.model_only:
            ensure_engine(ns.dry_run)
        if not ns.engine_only:
            ensure_model(ns.dry_run, ns.url)
        if ns.dry_run:
            say("[dry-run] 未写配置、未启动服务")
            return 0
        write_config()
        if not ns.no_verify:
            verify()
        return 0
    except Exception as e:                              # noqa: BLE001
        say(f"失败：{e}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
