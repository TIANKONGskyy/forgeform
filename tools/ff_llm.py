# -*- coding: utf-8 -*-
"""星枢（XingShu）：铸想自己的本地对话推理服务（2026-12-09）。代码代号 ff-llm。

定位
----
不自己写推理内核：内核用 **llama.cpp 的 llama-server**（GGUF），这里只做
"服务 + 调度"这一层 —— 这正是 Ollama 给不了的部分：

  · 模型按需加载 / **同步卸载**（`POST /unload` 立刻还显存，出图前调用）
  · OpenAI 兼容（`/v1/chat/completions`、`/v1/models`、`/health`）→ 铸想零改造即可接
  · 模型仓库就是 `models/llm/*.gguf`：**加模型 = 丢一个 .gguf 进去**，删模型 = 删文件
  · 统一的思考开关（Qwen3.5 这类会先吐 reasoning，agent 的 JSON 会被吃掉）
  · `/metrics` 给出 tok/s、显存、上下文，出问题时不用猜

用法
----
    python tools/ff_llm.py                    # 8090 端口，空闲 300 秒自动卸载
    python tools/ff_llm.py --port 8090 --idle 600
    curl http://127.0.0.1:8090/v1/models
    curl -X POST http://127.0.0.1:8090/unload
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
MODELS_DIR = ROOT / "models" / "llm"
# CPU / Vulkan / CUDA 三套二进制，谁在就用谁（Vulkan/CUDA 会带 -ngl）
BIN_CANDIDATES = [
    ROOT / "runtime" / "llama-cuda" / "llama-server.exe",
    ROOT / "runtime" / "llama-vulkan" / "llama-server.exe",
    ROOT / "runtime" / "llama" / "llama-server.exe",
]

_state = {
    "proc": None,
    "model": "",
    "port": 8091,
    "last_used": 0.0,
    "started_at": 0.0,
    "requests": 0,
    "stream_requests": 0,
    "completion_tokens": 0,
    "prompt_tokens": 0,
    "last_ttft_ms": 0,
    # 2026-12-18：进行中的请求数。>0 时空闲循环不许卸载模型，否则会把正在
    # 生成的 llama-server 杀掉（实测 15 秒空闲卸载与对话请求撞车 → 502）。
    "busy": 0,
}
_lock = threading.RLock()
_idle_sec = 15.0
_llama_port = 8091


def _bin() -> Path:
    for p in BIN_CANDIDATES:
        if p.is_file():
            return p
    raise RuntimeError("找不到 llama-server.exe（runtime/llama*/ 下）")


def _gpu_ngl() -> int:
    """GPU 版二进制才传 -ngl；CPU 版传了也没用。"""
    b = str(_bin()).lower()
    if "vulkan" in b or "cuda" in b:
        return int(os.environ.get("FF_LLM_NGL", "99"))
    return 0


_DEVICE_CACHE: dict = {"key": "", "dev": ""}


def _pick_device() -> str:
    """Vulkan 机器上通常有两块卡：核显排第一。

    ★ 2026-12-10 实测：默认 -ngl 99 会把层铺到 **Vulkan0 = Intel UHD**（核显）上，
      速度只有 20 tok/s，nvidia-smi 里显存一动不动 —— 看着像"GPU 没用上"。
      这里先列设备，优先挑 NVIDIA/AMD 独显；挑不到就不传（交给 llama.cpp 默认）。
    `FF_LLM_DEVICE=Vulkan1` 可手动指定。
    """
    forced = os.environ.get("FF_LLM_DEVICE", "").strip()
    if forced:
        return forced
    b = str(_bin()).lower()
    if "vulkan" not in b and "cuda" not in b:
        return ""
    if _DEVICE_CACHE["key"] == b:
        return _DEVICE_CACHE["dev"]
    import subprocess
    cli = _bin().with_name("llama-cli.exe")
    dev = ""
    try:
        # ★ 2026-12-11 修（对话 503 的真凶）：PYTHONUTF8=1 时 text=True 按 UTF-8 解码，
        # 而 llama-cli/netstat 在中文 Windows 上会吐 GBK 字节 → 读线程解码失败。
        # CPython 3.11 这时**不抛异常**，而是让 subprocess.run(...).stdout 变成 None，
        # 于是 None.splitlines() → /load 返回 500 → 铸想 503（回显"[描述生成失败]"）。
        # 一律 encoding="utf-8", errors="replace"，并对 None 兜底。
        out = subprocess.run([str(cli), "--list-devices"], stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True,
                             encoding="utf-8", errors="replace", timeout=60).stdout or ""
        want = ("nvidia", "geforce", "rtx", "radeon", "arc")
        best = None
        for line in out.splitlines():
            s = line.strip()
            if ":" not in s:
                continue
            dev_id, name = s.split(":", 1)[0].strip(), s.split(":", 1)[1].strip()
            # 设备行形如 `CUDA0: Tesla ...` / `Vulkan1: NVIDIA ...`；
            # 帮助文本里的 `Available devices:` 没有名字，必须跳过。
            if not name or not (dev_id.upper().startswith(("CUDA", "VULKAN", "METAL", "ROCM"))):
                continue
            if best is None:
                best = (dev_id, name)
            if any(w in name.lower() for w in want):
                best = (dev_id, name)
                break
        if best:
            dev = best[0]
        print(f"[星枢] 计算设备: {best[1] if best else '默认'}（{dev or 'auto'}）", flush=True)
    except Exception as e:                          # noqa: BLE001
        print(f"[星枢] 列设备失败（交给默认）: {e!r}", flush=True)
    _DEVICE_CACHE.update(key=b, dev=dev)
    return dev


def models() -> list[dict]:
    out = []
    if MODELS_DIR.is_dir():
        for p in sorted(MODELS_DIR.glob("*.gguf")):
            out.append({"id": p.stem, "path": str(p),
                        "size_gb": round(p.stat().st_size / 1024 ** 3, 2)})
    return out


def _model_path(model_id: str) -> Path:
    allm = models()
    if model_id:
        for m in allm:
            if m["id"] == model_id:
                return Path(m["path"])
        raise RuntimeError(f"模型不存在：{model_id!r}（models/llm 下没有同名 .gguf）")
    if not allm:
        raise RuntimeError(f"models/llm 下没有 .gguf（{MODELS_DIR}）")
    return Path(allm[0]["path"])


def _alive() -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{_llama_port}/health", timeout=2) as r:
            return r.status == 200
    except Exception:
        return False


def _kill_stale(port: int) -> None:
    """杀掉占着 8091 但不是当前子进程的 llama-server（崩溃/重启留下的孤儿）。

    ★ 2026-12-10 实测踩坑：反复重启调度器后 8091 上堆了 3 个 llama-server
      （CPU 版 / Vulkan 无 -dev / Vulkan 带 -dev），Windows 允许重复 bind，
      请求被**最早那个 CPU 进程**接走 → 明明装了 GPU 版，速度还是 20 tok/s，
      nvidia-smi 里显存也不动。这里在每次加载/卸载前做一次端口清扫。
    """
    import subprocess
    try:
        # 同 _pick_device：别让解码失败把 stdout 变成 None（否则 out.splitlines() 炸，
        # /load 500、/unload 直接断连，表现就是对话 503）
        out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True,
                             text=True, encoding="utf-8", errors="replace",
                             timeout=25).stdout or ""
    except Exception:                                  # noqa: BLE001
        return
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[1].endswith(f":{port}") and parts[3].upper() == "LISTENING":
            pid = parts[4]
            if pid.isdigit() and int(pid) != os.getpid():
                subprocess.run(["taskkill", "/PID", pid, "/F"], capture_output=True)
                print(f"[星枢] 清掉占用 :{port} 的旧进程 {pid}", flush=True)


def load(model_id: str = "", ctx: int = 4096) -> dict:
    """按需拉起 llama-server（已加载就直接返回）。"""
    with _lock:
        if _state["proc"] and _state["proc"].poll() is None:
            if not model_id or model_id == _state["model"]:
                return {"ok": True, "model": _state["model"], "already": True}
            unload()
        try:
            return _spawn_engine(model_id, ctx)
        except Exception as exc:                       # noqa: BLE001
            # 2026-12-11：一次偶发失败（端口残留 / 内核秒退）不该让整场对话一直 503。
            # 清一次端口再试一遍，并把原因记下来给 /health 看。
            print(f"[星枢] 内核启动失败: {exc!r} —— 清理后重试一次", flush=True)
            _state["last_error"] = str(exc)
            _state.update(proc=None, model="", started_at=0.0)
            _kill_stale(_llama_port)
            time.sleep(0.5)
            return _spawn_engine(model_id, ctx)


def _spawn_engine(model_id: str, ctx: int = 4096) -> dict:
    """真正起 llama-server 并等它 ready（load() 里可重试的那一段）。"""
    _kill_stale(_llama_port)
    path = _model_path(model_id)
    alias = path.stem
    args = [_bin(), "-m", str(path), "--port", str(_llama_port),
            "--alias", alias, "-c", str(ctx), "--jinja", "--no-webui",
            # CPU 版实测（i7-11800H 8C16T）：6→20.6 / 8→21.2 / 12→22.3 / 16→19.8 tok/s
            # 超过物理核数反而掉速，所以封顶 12；GPU 版这个值基本无所谓。
            "--threads", str(int(os.environ.get("FF_LLM_THREADS", "0"))
                             or min(12, max(4, (os.cpu_count() or 8) - 2)))]
    ngl = _gpu_ngl()
    if ngl:
        args += ["-ngl", str(ngl)]
        dev = _pick_device()
        if dev:
            args += ["--device", dev]
    log_dir = ROOT / "logs"
    log_dir.mkdir(exist_ok=True)
    log = open(log_dir / "xingshu-server.log", "ab")
    proc = subprocess.Popen(args, cwd=str(ROOT), stdout=log, stderr=subprocess.STDOUT,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    # 等它 ready（模型加载 CPU 约 2-6 秒，GPU 更快）
    deadline = time.time() + 120
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"llama-server 退出（code {proc.returncode}），见 logs/xingshu-server.log")
        if _alive():
            _state.update(proc=proc, model=alias, started_at=time.time(),
                          last_used=time.time(),
                          requests=0, stream_requests=0,
                          completion_tokens=0, prompt_tokens=0, last_ttft_ms=0,
                          last_error="")
            try:
                from backend.xingshu import vram
                vram.lease("chat", path.stat().st_size / 1024 ** 3 + 0.6, alias)
            except Exception:
                pass
            return {"ok": True, "model": alias, "port": _llama_port}
        time.sleep(0.3)
    proc.terminate()
    raise RuntimeError("llama-server 120 秒内没 ready")


def unload() -> dict:
    """**同步**卸载：杀掉内核进程，等它真的退出（Ollama 的 keep_alive=0 是异步的）。"""
    with _lock:
        proc = _state.get("proc")
        _state.update(proc=None, model="", started_at=0.0)
        try:
            from backend.xingshu import vram
            vram.release("chat")
        except Exception:
            pass
        if not proc:
            _kill_stale(_llama_port)          # 不是我们的子进程也可能是孤儿，一起清
            return {"ok": True, "unloaded": False}
        try:
            proc.terminate()
            proc.wait(timeout=10)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        _kill_stale(_llama_port)
        return {"ok": True, "unloaded": True}


def _idle_tick(now: float | None = None) -> bool:
    """空闲清理一次（供 _idle_loop 与测试调用）。

    ★ 2026-12-18 修（对话/扩写偶发 502）：原来只看 last_used，而流式请求的
    last_used 要等**请求结束**才更新 → 15 秒空闲一满，循环会在请求进行中
    调 unload() 杀掉 llama-server → 正在生成的请求直接断，下一次调用 502。
    现在只要 busy>0 就不卸载。
    """
    now = time.time() if now is None else now
    with _lock:
        proc = _state.get("proc")
        if not proc or _idle_sec <= 0:
            return False
        if _state.get("busy", 0):
            return False
        if now - _state.get("last_used", 0) > _idle_sec:
            unload()
            return True
    return False


def _idle_loop():
    while True:
        time.sleep(5)
        _idle_tick()


def _upstream(payload: dict, timeout: int = 300):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(f"http://127.0.0.1:{_llama_port}/v1/chat/completions",
                                 data=body, headers={"Content-Type": "application/json"},
                                 method="POST")
    return urllib.request.urlopen(req, timeout=timeout)


def _prepare(payload: dict) -> dict:
    """补默认：关掉 thinking（否则 agent 的 JSON 被 reasoning 吃掉）。"""
    p = dict(payload or {})
    kw = dict(p.get("chat_template_kwargs") or {})
    kw.setdefault("enable_thinking", False)
    p["chat_template_kwargs"] = kw
    p.setdefault("temperature", 0.3)
    if p.get("stream"):
        # 让 llama.cpp 在最后一帧带 usage，否则 /metrics 的 token 数永远是 0。
        opt = dict(p.get("stream_options") or {})
        opt.setdefault("include_usage", True)
        p["stream_options"] = opt
    return p


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *a):        # 别刷屏
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/health":
            return self._json({"status": "ok", "loaded": bool(_state["proc"]),
                               "model": _state["model"], "engine": "llama.cpp",
                               "last_error": _state.get("last_error", "")})
        if path == "/v1/models":
            return self._json({"object": "list", "data": [
                {"id": m["id"], "object": "model", "owned_by": "zykt",
                 "size_gb": m["size_gb"]} for m in models()]})
        if path == "/metrics":
            up = time.time() - _state["started_at"] if _state["started_at"] else 0
            ct, pt = _state["completion_tokens"], _state["prompt_tokens"]
            return self._json({
                "loaded": bool(_state["proc"]), "model": _state["model"],
                "uptime_s": round(up, 1), "requests": _state["requests"],
                "stream_requests": _state["stream_requests"],
                "completion_tokens": ct, "prompt_tokens": pt,
                "last_ttft_ms": _state["last_ttft_ms"],
                "tok_per_s": round(ct / up, 1) if up > 0.5 else 0,
                "engine": "llama.cpp", "ngl": _gpu_ngl(),
            })
        if path == "/capabilities":
            # 星枢总能力：语言 + 图片 + 建模；图/形由铸想后端提供，这里汇总。
            try:
                from backend.xingshu.capabilities import payload
                return self._json(payload())
            except Exception as exc:                    # noqa: BLE001
                return self._json({"runtime": "星枢 XingShu",
                                   "error": f"{type(exc).__name__}: {exc}"}, 500)
        return self._json({"error": "not found"}, 404)

    def do_POST(self):
        path = self.path.split("?")[0]
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            payload = {}
        if path == "/unload":
            return self._json(unload())
        if path == "/load":
            try:
                return self._json(load(payload.get("model", "")))
            except Exception as exc:                    # noqa: BLE001
                return self._json({"ok": False, "error": str(exc)}, 500)
        if path not in ("/v1/chat/completions", "/v1/completions"):
            return self._json({"error": "not found"}, 404)
        # 2026-12-18：请求进行中登记 busy，空闲卸载循环就不会把正在用的 llama-server 杀掉
        with _lock:
            _state["busy"] = _state.get("busy", 0) + 1
            _state["last_used"] = time.time()
        try:
            return self._serve_chat(payload)
        finally:
            with _lock:
                _state["busy"] = max(0, _state.get("busy", 0) - 1)
                _state["last_used"] = time.time()

    def _serve_chat(self, payload):
        """一次对话请求（调用方已登记 busy）。"""
        try:
            load(payload.get("model", ""))
        except Exception as exc:                        # noqa: BLE001
            return self._json({"error": {"message": str(exc), "type": "engine_error"}}, 503)
        p = _prepare(payload)
        p["model"] = _state["model"] or p.get("model") or ""
        stream = bool(p.get("stream"))
        try:
            resp = _upstream(p)
        except urllib.error.HTTPError as exc:
            return self._json({"error": {"message": exc.read().decode("utf-8", "ignore"),
                                         "type": "upstream"}}, exc.code)
        except Exception as exc:                        # noqa: BLE001
            return self._json({"error": {"message": str(exc), "type": "upstream"}}, 502)
        if stream:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            t_first = 0.0
            t0 = time.time()
            try:
                while True:
                    chunk = resp.readline()
                    if not chunk:
                        break
                    if not t_first:
                        t_first = time.time()
                    self.wfile.write(chunk)
                    self.wfile.flush()
                    # llama.cpp 的末块可能带 usage/timings —— 顺手记下来，
                    # 否则流式请求在 /metrics 里永远是 0（实测踩过：以为没走本服务）
                    if b"usage" in chunk:
                        try:
                            body = chunk.decode("utf-8", "ignore").strip()
                            body = body[5:] if body.startswith("data:") else body
                            obj = json.loads(body)
                            u = obj.get("usage") or {}
                            if u:
                                with _lock:
                                    _state["completion_tokens"] += int(u.get("completion_tokens") or 0)
                                    _state["prompt_tokens"] += int(u.get("prompt_tokens") or 0)
                        except Exception:
                            pass
            except Exception:
                pass
            finally:
                resp.close()
                with _lock:
                    _state["requests"] += 1
                    _state["stream_requests"] += 1
                    _state["last_used"] = time.time()
                    if t_first:
                        _state["last_ttft_ms"] = int((t_first - t0) * 1000)
            self.close_connection = True
            return
        try:
            data = json.loads(resp.read().decode("utf-8", "ignore"))
        finally:
            resp.close()
        u = data.get("usage") or {}
        with _lock:
            _state["requests"] += 1
            _state["last_used"] = time.time()
            _state["completion_tokens"] += int(u.get("completion_tokens") or 0)
            _state["prompt_tokens"] += int(u.get("prompt_tokens") or 0)
        return self._json(data)


def _already_running(port: int) -> bool:
    """这个端口上已经有健康的星枢在跑吗？（用来挡掉重复实例）"""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as r:
            return r.status == 200
    except Exception:
        return False


def main(argv=None) -> int:
    global _llama_port, _idle_sec
    ap = argparse.ArgumentParser(description="铸想本地对话推理服务（llama.cpp 内核）")
    ap.add_argument("--port", type=int, default=8090)
    ap.add_argument("--llama-port", type=int, default=8091)
    ap.add_argument("--idle", type=float, default=15, help="空闲多少秒卸载模型（0=不卸，默认 15 秒）")
    args = ap.parse_args(argv)
    _llama_port = args.llama_port
    _idle_sec = args.idle
    # ★ 2026-12-11：ThreadingHTTPServer 默认 allow_reuse_address，Windows 上允许
    # **同一端口重复 bind**。铸想每次发现"模型没加载"都会再拉一个 ff_llm，于是
    # 8090 上同时挂过 3 个实例：它们各自持有 _state、互相 _kill_stale 对方的
    # llama-server → 请求时好时坏、频繁 503。这里先探活，已有实例就直接退出。
    if _already_running(args.port):
        print(f"[星枢] :{args.port} 已有实例在跑，本进程退出（不重复占端口）", flush=True)
        return 0
    threading.Thread(target=_idle_loop, daemon=True).start()
    srv = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"[星枢] http://127.0.0.1:{args.port}  engine=llama.cpp  "
          f"models={[m['id'] for m in models()]}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        unload()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
