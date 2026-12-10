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
MODEL_SHA = "20cb277f0967ace47b0b5d5658e5e494a88937f7378b74b5a266496400938f4c"
MODEL_BYTES = 1_274_396_992
MODEL_URL = ("https://registry.ollama.ai/v2/library/qwen3.5/blobs/"
             "sha256:" + MODEL_SHA)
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
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    done = part.stat().st_size if part.exists() else 0
    if expected and done > expected:
        part.unlink()
        done = 0
    headers = {"User-Agent": "ForgeForm-XingShu/1.0"}
    if done:
        headers["Range"] = f"bytes={done}-"
        say(f"  续传：已有 {done / 1024 ** 3:.2f} GB")
    req = urllib.request.Request(url, headers=headers)
    t0 = time.time()
    last = 0.0
    with urllib.request.urlopen(req, timeout=120) as r:
        total = int(r.headers.get("Content-Length") or 0) + done
        if expected:
            total = expected
        mode = "ab" if done and r.status == 206 else "wb"
        if mode == "wb":
            done = 0
        with part.open(mode) as f:
            while True:
                chunk = r.read(1024 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                now = time.time()
                if now - last >= 2:
                    last = now
                    pct = (done * 100 / total) if total else 0
                    speed = done / max(now - t0, 0.1) / 1024 ** 2
                    say(f"  {pct:5.1f}%  {done / 1024 ** 3:5.2f} GB  {speed:5.1f} MB/s")
    part.replace(dest)


def ensure_model(dry: bool = False, url: str = MODEL_URL) -> bool:
    if DEST.is_file() and DEST.stat().st_size == MODEL_BYTES:
        say(f"模型已存在：{DEST}（{DEST.stat().st_size / 1024 ** 3:.2f} GB）")
        return True
    say(f"下载 2B GGUF（{MODEL_BYTES / 1024 ** 3:.2f} GB，Ollama registry 直取，不装 Ollama）")
    if dry:
        say(f"  [dry-run] {url} -> {DEST}")
        return True
    _download(url, DEST, MODEL_BYTES)
    if DEST.stat().st_size != MODEL_BYTES:
        raise RuntimeError(f"大小不对：{DEST.stat().st_size} != {MODEL_BYTES}")
    got = _sha256(DEST)
    if got.lower() != MODEL_SHA:
        raise RuntimeError(f"SHA256 不对：{got}")
    say(f"模型就绪：{DEST}")
    return True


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
    ap.add_argument("--url", default=MODEL_URL, help="GGUF 下载地址（默认 Ollama registry blob）")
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
