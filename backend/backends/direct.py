# -*- coding: utf-8 -*-
"""DirectBackend —— 不用 ComfyUI，直接从 Python 跑推理。

设计约束（很重要）：

1. **对 `pipeline.py` 零侵入**。它只会调 9 个方法，而且习惯「提交 → 轮询 → 拿 URL 下载」
   这套 ComfyUI 协议。所以这里伪造同一套协议：产物落盘后起一个本地 HTTP 服务，
   返回和 ComfyUI `/view?filename=...` 一样的 URL。
2. **默认不启用**。`config.json → backend.mode` 不写就是 comfyui，行为与以前完全一致。
3. **能力分级**：出图 / 3D 能跑；视频明确不支持（没有可用的独立实现）。

`config.json` 里怎么配：

    "backend": { "mode": "direct" },
    "models": {
      "image": {
        "z_image": { "backend": "z_image", "path": "D:/models/z-image-turbo-diffusers" }
      },
      "3d": {
        "hunyuanmini": { "backend": "hy3dgen", "path": "D:/models/hunyuan3d-2mini",
                         "octree": 256, "steps": 30 }
      }
    },
    "stages": { "image": {"default_model": "z_image"}, "3d": {"default_model": "hunyuanmini"} }

`path` 可以是本地 diffusers 目录，也可以是 HF repo id（那样会走 huggingface_hub 缓存）。
"""
from __future__ import annotations

import os
import threading
import time
import uuid
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote

from . import MODE_DIRECT


# backend 字段 → diffusers 类名（插件没写 pipeline 时的兜底）
_PIPELINE_BY_BACKEND = {
    "flux": "FluxPipeline",
    "flux2": "Flux2Pipeline",
    "flux2klein": "Flux2KleinPipeline",
    "flux2_klein": "Flux2KleinPipeline",
    "qwen_image": "QwenImagePipeline",
    "qwen": "QwenImagePipeline",
    "z_image": "ZImagePipeline",
    "sdxl": "StableDiffusionXLPipeline",
    "sd": "StableDiffusionPipeline",
    "sd_turbo": "StableDiffusionPipeline",
}

# 噪声判定阈值。FLUX 一类实测：正常出图 0.0022–0.0029，量化坏掉的噪声 0.041–0.044。
# ★ 2026-12-04（笔记本 #25 实测）：SD1.5 合法出图在 CFG 7.5 下就是 0.0161 —— 比 0.015 高，
#   被这个闸当成"量化坏了"。像素级方差跟模型族强相关，所以按 pipeline 分档，
#   并且允许模型/插件用 `noise_threshold` 覆盖。
NOISE_THRESHOLD = 0.015
NOISE_THRESHOLD_BY_PIPE = {"StableDiffusionPipeline": 0.08}
_INFERENCE_LOCK = threading.Lock()


def _accepts_negative_prompt(pipe) -> bool:
    """Some guidance-distilled pipelines have no negative-prompt input."""
    import inspect
    try:
        parameters = inspect.signature(pipe.__call__).parameters
        return ("negative_prompt" in parameters or
                any(p.kind == inspect.Parameter.VAR_KEYWORD for p in parameters.values()))
    except (TypeError, ValueError):
        return False


def _compact_image_settings(key, params, opts):
    """Keep the desktop quality presets from overriding distilled model limits."""
    if key == "sd_turbo":
        return (2 if params.get("reference_image") else 1), 512, 512, 0.0
    steps = int(params.get("steps") or opts.get("steps") or 20)
    width = int(params.get("width") or opts.get("width") or 1024)
    height = int(params.get("height") or opts.get("height") or 1024)
    if key == "tiny_sd":
        ratio = min(1., 512 / max(1, width, height))
        width, height = [max(64, int(x * ratio / 8) * 8) for x in (width, height)]
    return steps, width, height, opts.get("guidance")


def _experimental_weights_ready(key, ref) -> bool:
    """Experimental presets must not trigger a surprise multi-GB HF download."""
    if key not in ("sd_turbo", "tiny_sd"):
        return True
    local = Path(str(ref)).expanduser()
    if local.exists():
        return True
    try:
        from huggingface_hub import snapshot_download
        snapshot_download(repo_id=str(ref), local_files_only=True)
        return True
    except Exception:
        return False


def _fit_sd15_prompt(prompt: str, tokenizer) -> str:
    """Keep subject and requested white backdrop inside CLIP's actual token window."""
    import re
    if not prompt or tokenizer is None:
        return prompt
    try:
        limit = int(tokenizer.model_max_length)
        if limit < 8 or limit > 512:
            return prompt
        def ids(text):
            return tokenizer.encode(text, add_special_tokens=False, verbose=False)
        budget = limit - int(tokenizer.num_special_tokens_to_add(pair=False))
        if len(ids(prompt)) <= budget:
            return prompt
        head, _, tail = prompt.partition(',')
        head_ids = ids(head)
        if len(head_ids) > budget // 2:
            head = tokenizer.decode(head_ids[:budget // 2], skip_special_tokens=True).strip(' ,.')
        white = bool(re.search(r'\bwhite\b[^,.]{0,45}\bbackground\b|\bbackground\b[^,.]{0,45}\bwhite\b', prompt, re.I))
        prefix = head + (', white background' if white and not re.search(r'\bwhite\b[^,.]*\bbackground\b', head, re.I) else '')
        combined = prefix + (', ' + tail.strip() if tail.strip() else '')
        tokens = ids(combined)
        while len(tokens) > budget:
            combined = tokenizer.decode(tokens[:budget], skip_special_tokens=True).strip(' ,.')
            shortened = ids(combined)
            if len(shortened) >= len(tokens):
                break
            tokens = shortened
        return combined
    except (AttributeError, TypeError, ValueError):
        return prompt


def _noise_score(img) -> float:
    """拉普拉斯方差：结构越清晰越低，纯噪声极高。用来挡"量化坏了但没报错"。"""
    try:
        import numpy as np
        a = np.asarray(img.convert("L"), dtype=np.float32) / 255.0
        if a.shape[0] < 3 or a.shape[1] < 3:
            return 0.0
        lap = (a[1:-1, 1:-1] * 4 - a[:-2, 1:-1] - a[2:, 1:-1]
               - a[1:-1, :-2] - a[1:-1, 2:])
        return float(lap.var())
    except Exception:
        return 0.0


# ────────────────────────────────────────────────────────────────
# 本地产物 HTTP 服务：伪造 ComfyUI 的 /view?filename=
# ────────────────────────────────────────────────────────────────
class _ArtifactServer:
    """把产物目录暴露成 http://127.0.0.1:{port}/view?filename=... 。

    为什么不用 file:// —— pipeline 里是 `requests.get(url)` 下载，requests 不认 file://。
    为什么不用改 pipeline —— 返回值形状和 ComfyUI 一致，业务层就完全不用知道后端换了。
    """

    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.port = 0

    def start(self) -> int:
        if self._httpd is not None:
            return self.port
        root = self.root

        class Handler(SimpleHTTPRequestHandler):
            def __init__(self, *a, **kw):
                super().__init__(*a, directory=str(root), **kw)

            def do_GET(self):  # noqa: N802
                # /view?filename=images%2Fx.png → 在 root 下按相对路径找
                if self.path.startswith("/view"):
                    qs = self.path.split("?", 1)[1] if "?" in self.path else ""
                    name = ""
                    for part in qs.split("&"):
                        if part.startswith("filename="):
                            name = part[len("filename="):]
                    from urllib.parse import unquote
                    self.path = "/" + unquote(name)
                return super().do_GET()

            def log_message(self, *_args):
                pass

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self._httpd.server_address[1]
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        return self.port

    def url_for(self, path: Path) -> str:
        self.start()
        p = Path(path).resolve()
        try:
            rel = p.relative_to(self.root.resolve()).as_posix()
        except ValueError:
            rel = p.name
        return f"http://127.0.0.1:{self.port}/view?filename={quote(rel, safe='/')}"

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd = None


# ────────────────────────────────────────────────────────────────
# 模型加载器：同一时刻只留一个，切换先卸载
# ────────────────────────────────────────────────────────────────
def _ram_gb() -> float:
    """总内存（GB）。拿不到就返回 0（当无限）。"""
    try:
        import psutil
        return psutil.virtual_memory().total / (1024 ** 3)
    except Exception:
        return 0.0


def low_memory_mode(threshold_gb: float = 20.0) -> bool:
    """内存小到需要特殊照顾吗。

    16 GB 机器跑建模时进程 RSS 能到 10.8 GB，加上系统就贴着上限。
    这种机器上每次阶段切换都要主动 gc + 清 CUDA 缓存，否则碎片会累积到换页。
    """
    total = _ram_gb()
    return 0 < total < threshold_gb


def use_low_memory(config: dict) -> bool:
    """Honor the chosen profile and adapt to current available system RAM."""
    if (config.get("runtime") or {}).get("low_memory") or low_memory_mode():
        return True
    try:
        import psutil
        return psutil.virtual_memory().available < 20 * 1024 ** 3
    except Exception:
        return False


def _trim_working_set() -> None:
    """Windows：把本进程工作集压回去，让"卸了模型但 RSS 不降"能真的降下来。

    ★ 2026-12-04（笔记本 #41）：同一进程连跑四档，第一档卸载后 RSS 仍高 1.5–2 GB，
      后三档全被"空闲内存不足"挡掉。gc + empty_cache 只还 Python 对象和显存，
      **进程堆占用的物理页不会自动还给系统**；SetProcessWorkingSetSize(-1,-1)
      会触发一次工作集裁剪，把已释放的页交还，RSS 立刻下来。
    """
    if os.name != "nt":
        return
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetCurrentProcess()
        kernel32.SetProcessWorkingSetSize(ctypes.c_void_p(handle),
                                          ctypes.c_size_t(-1), ctypes.c_size_t(-1))
    except Exception:
        pass


def _ram_decision(est_gb: float, ram_free_gb: float) -> str:
    """"够 / 只能内存卸载 / 不够"。抽出来是为了能单测，不用真加载模型。

    ★ 2026-12-04（笔记本 #50）：6 GB 机器上 sd15 要求 "6.1 GB 空闲内存"，实测
      5.5 GB 就直接失败，用户得手动去停 Ollama 才能出图。只要差得不多，
      改成走 CPU offload（慢一点但能跑）比直接报错有用得多。
    """
    if not est_gb:
        return "ok"
    if est_gb * 1.2 <= ram_free_gb:
        return "ok"
    if est_gb * 0.9 <= ram_free_gb:
        return "offload"
    return "fail"


def purge(tag: str = "") -> None:
    """把能放的全放掉：Python 垃圾 + CUDA 缓存 + Windows 工作集。低内存机器上每阶段调用一次。"""
    import gc
    gc.collect()
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
            torch.cuda.ipc_collect()
    except Exception:
        pass
    _trim_working_set()
    if tag:
        print(f"[direct] 已回收内存/显存 {tag}", flush=True)


def free_vram_gb() -> float:
    """当前可用显存（GB）。拿不到返回 0，让调用方按"保守=全部卸载"处理。"""
    try:
        from .quant import probe_vram, torch_free_vram
        _total, free, _gpu = probe_vram()
        if free <= 0:
            free = torch_free_vram()
        return float(free)
    except Exception:
        return 0.0


class _ModelKeeper:
    """模型驻留管理：显存够就留着，不够才按 LRU 卸。

    ★ 2026-12-04（用户："模型的加载卸载驻留，优化好了"）：
      原来这里只有一个槽位 —— 换成不同的模型（甚至同一个模型的另一档参数）就把
      上一个卸掉。实际代价：6 GB 笔记本每次切换要重新加载 12–15 秒（笔记本 #54 实测），
      出图→建模→再出图整条链路白等半分钟。

      现在的规则（policy 可配 `runtime.model_residency`）：
        * auto（默认）：装得下就并存，装不下才按"最久没用"逐个卸载；
        * keep：尽量都留着，只在真的塞不下时卸；
        * single：老行为，任何时刻只留一个。
      每次都打一行日志说明"留了哪个 / 卸了哪个 / 腾出多少"，方便归因。
    """

    def __init__(self, log=print, policy: str = "auto", reserve_gb: float = 0.6):
        self._entries: dict[str, dict] = {}
        self._last_key = ""
        self.log = log
        self.policy = (policy or "auto").strip().lower()
        self.reserve_gb = max(0.0, float(reserve_gb))
        self.loads = 0          # 累计加载次数（用来衡量优化效果）

    @property
    def key(self) -> str:
        return self._last_key

    @property
    def keys(self) -> list[str]:
        return [k for k, v in sorted(self._entries.items(), key=lambda kv: kv[1]["used"])]

    def __len__(self) -> int:
        return len(self._entries)

    def _touch(self, key: str) -> None:
        if key in self._entries:
            self._entries[key]["used"] = time.time()
            self._last_key = key

    def get(self, key: str, builder, need_gb: float = 0.0):
        if key in self._entries:
            self._touch(key)
            self.log(f"[direct] 复用已驻留的 {key}")
            return self._entries[key]["obj"]
        self._make_room(key, float(need_gb or 0.0))
        self.log(f"[direct] 加载 {key}")
        obj = builder()
        self.loads += 1
        self._entries[key] = {"obj": obj, "gb": float(need_gb or 0.0), "used": time.time()}
        self._last_key = key
        # 加载刚结束时是内存峰值 —— safetensors 的原始 dict、按层缓存的中间对象
        # 大多已经没用了，这里回收一次能把峰值压下来（16G 机器上差几百 MB）。
        purge(f"（加载完 {key}）")
        return obj

    def _make_room(self, key: str, need_gb: float) -> None:
        if not self._entries:
            return
        if self.policy == "single":
            self.unload(keep=[])
            return
        if self.policy == "keep":
            # 大显存机器：宁可交给 offload / swap，也不主动卸掉热模型
            self.log("[direct] keep 策略：不主动卸载已驻留模型")
            return
        free = free_vram_gb()
        if free <= 0:
            # 探测不到显存：保守，全部卸掉（宁可慢，不要 OOM）
            self.unload()
            return
        target = need_gb + self.reserve_gb if need_gb else 0.0
        if target and free >= target:
            self.log(f"[direct] 显存够（可用 {free:.1f} GB ≥ 需要 {target:.1f} GB），保留已驻留模型")
            return
        for old in self.keys:
            if target and free >= target:
                break
            entry = self._entries.pop(old, None)
            if entry is None:
                continue
            gb = entry.get("gb") or 0.0
            self._drop(entry)
            free = free_vram_gb() or (free + gb)
            self.log(f"[direct] 卸载 {old}（腾出约 {gb:.1f} GB 给 {key}）")
        if target and free and free < target:
            self.log(f"[direct] 卸完仍只有 {free:.1f} GB（需要 {target:.1f} GB），继续加载并依赖 offload")

    def _drop(self, entry: dict) -> None:
        try:
            del entry["obj"]
        except Exception:
            pass
        purge("（卸载后）")

    def unload(self, keep: list[str] | None = None) -> None:
        """释放模型；keep 里的保留（默认全释放）。"""
        keep = list(keep or [])
        for key in list(self._entries):
            if key in keep:
                continue
            entry = self._entries.pop(key)
            self._drop(entry)
            self.log(f"[direct] 已卸载 {key}")
        if keep:
            self._last_key = keep[-1]
        elif not self._entries:
            self._last_key = ""

    def trim(self, keep_last: int = 1) -> None:
        """只保留最近用过的 N 个（低内存机器每个阶段结束时调）。"""
        if self.policy == "single":
            keep_last = min(keep_last, 1)
        order = self.keys
        if len(order) <= keep_last:
            return
        drop = order[:-keep_last] if keep_last > 0 else order
        for key in drop:
            entry = self._entries.pop(key)
            self._drop(entry)
            self.log(f"[direct] 已卸载 {key}（只保留最近 {keep_last} 个）")

    def stats(self) -> dict:
        return {"policy": self.policy, "resident": self.keys,
                "gb": {k: v.get("gb", 0.0) for k, v in self._entries.items()},
                "loads": self.loads, "free_gb": free_vram_gb()}


# ────────────────────────────────────────────────────────────────
# 主类
# ────────────────────────────────────────────────────────────────
class DirectBackend:
    """不依赖 ComfyUI 的后端。接口与 ComfyUIClient 等价。"""

    name = "direct"

    def release_image_models(self) -> bool:
        """Release only owned image models when no direct inference is active."""
        if not _INFERENCE_LOCK.acquire(blocking=False):
            return False
        try:
            keeper = self._keeper
            keys = keeper.keys
            if any(key.startswith('image:') for key in keys):
                keeper.unload(keep=[key for key in keys if not key.startswith('image:')])
                purge('（建模前释放出图模型）')
            return True
        finally:
            _INFERENCE_LOCK.release()

    def release_3d_models(self) -> bool:
        """出图前把建模模型卸掉（与本文件 release_image_models 对称）。

        2026-12-07 用户要求：「点击生图时把 ollama 和所有铸想的别的在内存中和
        显存中的模型卸载，点击建模时同理」。6 GB 显存/16 GB 内存的机器上，
        3D 模型（hunyuan 权重 3.5 GB 起）留着会直接把出图挤到 CPU offload。
        只卸**本进程自己拥有**的 3D 模型，不碰共享服务。
        """
        if not _INFERENCE_LOCK.acquire(blocking=False):
            return False
        try:
            keeper = self._keeper
            keys = keeper.keys
            if any(key.startswith('3d:') for key in keys):
                keeper.unload(keep=[key for key in keys if not key.startswith('3d:')])
                purge('（出图前释放建模模型）')
            return True
        finally:
            _INFERENCE_LOCK.release()

    def __init__(self, config: dict):
        self.config = config or {}
        self._paths = self.config.get("paths") or {}
        out = Path(self._paths.get("output") or "outputs")
        self.out_root = out
        for sub in ("images", "videos", "3d"):
            (out / sub).mkdir(parents=True, exist_ok=True)

        self._server = _ArtifactServer(out)
        _runtime = self.config.get("runtime") or {}
        try:
            _reserve = float(_runtime.get("vram_reserve_gb") or 0.6)
        except (TypeError, ValueError):
            _reserve = 0.6
        # ★ 2026-12-04：显存够就并存，不够才按 LRU 卸（runtime.model_residency）
        self._keeper = _ModelKeeper(log=self._log,
                                    policy=str(_runtime.get("model_residency") or "auto"),
                                    reserve_gb=_reserve)
        self._jobs: dict[str, list[Path]] = {}
        self._job_metadata: dict[str, dict] = {}
        self._lock = threading.Lock()
        self._current: dict | None = None   # 正在执行的 spec（interrupt 用）
        self._interrupted = False

    # ── 基础 ──────────────────────────────────────────────────
    def _log(self, msg: str) -> None:
        print(msg, flush=True)

    def is_running(self) -> bool:
        # 没有外部服务要探活；能 import 出推理库就算可用
        try:
            import torch  # noqa: F401
            return True
        except Exception:
            return False

    def interrupt(self) -> bool:
        self._interrupted = True
        return True

    def get_gpu_temp(self, gpu_index: int | None = None):
        try:
            import subprocess
            from ..nvparse import to_int
            out = subprocess.run(
                ["nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader"],
                capture_output=True, text=True, errors="replace", timeout=6,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            # 旧代码用 isdigit() 过滤，笔记本的 "74.16" 会被整列丢掉 → 返回 None
            vals = [v for v in (to_int(x) for x in out.stdout.strip().splitlines())
                    if v is not None]
            if gpu_index is not None and gpu_index < len(vals):
                return vals[gpu_index]
            return max(vals) if vals else None
        except Exception:
            return None

    def upload_image(self, image_path: str, stage: str = "image") -> str:
        """ComfyUI 那边要上传到 input 目录；这边不需要，原样返回路径。"""
        p = Path(image_path)
        if not p.exists():
            raise FileNotFoundError(f"图片不存在: {image_path}")
        return str(p)

    # ── 伪造的作业协议 ────────────────────────────────────────
    def build_workflow(self, stage_name: str, params: dict) -> dict:
        return {"__direct__": True, "stage": stage_name, "params": dict(params or {})}

    def submit_workflow(self, workflow_data: dict, model_config: dict | None = None,
                        stage: str | None = None) -> str:
        """同步执行推理，产物落盘，返回一个 job id。"""
        stage_name = workflow_data.get("stage") or stage or "image"
        params = workflow_data.get("params") or {}
        job_id = uuid.uuid4().hex
        _INFERENCE_LOCK.acquire()
        self._interrupted = False
        self._current = {"stage": stage_name, "params": params}
        try:
            metadata = {}
            if stage_name == "image":
                produced = self._run_image(params)
                metadata = dict(getattr(self, '_last_image_metadata', {}))
            elif stage_name == "3d":
                produced = self._run_3d(params)
            elif stage_name == "video":
                raise NotImplementedError(
                    "DirectBackend 不支持视频：MiniMax H3 目前只有 ComfyUI 节点实现。"
                    "用 config.json → backend.mode = \"comfyui\" 跑视频，或关掉视频阶段。")
            else:
                raise ValueError(f"未知阶段: {stage_name}")
        finally:
            try:
                # The user requested no model residency between generation jobs.
                self._keeper.unload()
                purge('（运算结束）')
            finally:
                self._current = None
                _INFERENCE_LOCK.release()

        with self._lock:
            self._jobs[job_id] = produced
            self._job_metadata[job_id] = metadata
        return job_id

    def wait_for_completion(self, prompt_id: str, timeout: int = 600,
                            progress_callback=None, thermal_guard: bool = False) -> dict:
        # 推理在 submit 阶段已经同步做完了，这里只把产物吐出去
        files = self._jobs.get(prompt_id) or []
        return {"outputs": {"__files__": [str(p) for p in files]},
                "metadata": self._job_metadata.get(prompt_id, {}),
                "status": {"status_str": "success" if files else "error"}}

    def _first(self, outputs: dict) -> str:
        files = (outputs or {}).get("__files__") or []
        if not files:
            return ""
        p = Path(files[0])
        if not p.exists():
            return ""
        return self._server.url_for(p)

    def get_result_image(self, outputs: dict, stage: str | None = None) -> str:
        return self._first(outputs)

    def get_result_video(self, outputs: dict, stage: str | None = None) -> str:
        return self._first(outputs)

    def get_result_3d(self, outputs: dict) -> str:
        """返回**本地路径**，不是 URL。

        pipeline.generate_3d 拿到结果后直接 `shutil.copy2(model_path, output_path)`
        并 `Path(model_path).exists()` —— 传 URL 进去这两步都会失败，
        表现成"ComfyUI 未返回 3D 模型文件"，直连建模明明跑完了却报失败。
        图像那边不同（generate_images 用 requests.get），所以 get_result_image
        继续返回 URL。
        """
        for f in ((outputs or {}).get("__files__") or []):
            p = Path(f)
            if p.exists():
                return str(p)
        return ""

    # ── 模型解析：config 优先，插件补默认 ────────────────────
    def _resolve(self, stage: str, params: dict) -> tuple[str, dict, object]:
        """返回 (key, 合并后的参数, 插件或 None)。

        优先级：`config.json → models.<stage>.<key>` 显式字段 > 插件 YAML 的 defaults。
        所以 config 里只写 `{"backend": "z_image", "path": "..."}` 就够，
        步数/guidance/分辨率这些从插件继承 —— 换模型时不用把参数抄一遍。
        """
        from ..plugins.spec import resolve as find_plugin

        kind = "mesh" if stage == "3d" else stage
        stages = self.config.get("stages") or {}
        key = params.get("model_key") or (stages.get(stage) or {}).get("default_model") or ""
        table = (self.config.get("models") or {}).get(stage) or {}

        cfg = dict(table.get(key) or {}) if key in table else {}
        plugin = find_plugin(kind, key) if key else None

        if plugin is None and not cfg and table:
            key = next(iter(table))
            cfg = dict(table[key])
            plugin = find_plugin(kind, key)

        if not key:
            known = ", ".join(p.id for p in __import__("backend.plugins.spec",
                                                       fromlist=["registry"]).registry().of_kind(kind))
            raise RuntimeError(
                f"没有可用的 {stage} 模型：config.models.{stage} 是空的，"
                f"内置插件也没有匹配项（已知: {known or '无'}）")

        if plugin and plugin.unavailable_reason:
            raise ValueError(plugin.unavailable_reason)
        merged = dict(plugin.params()) if plugin else {}
        for k, v in cfg.items():
            if v not in (None, "", 0):
                merged[k] = v
        return key, merged, plugin

    def _pick(self, stage: str, params: dict) -> tuple[str, dict]:
        key, merged, _plugin = self._resolve(stage, params)
        return key, merged

    def _apply_scheduler(self, pipe, name: str):
        """按名字换 scheduler（sd15 → DPM-Solver++）。

        只换 scheduler，不动其它任何东西：`from_config` 复用现有 config，
        所以 beta/timestep 间距这些保持不变。名字写错直接报错，不静默忽略。
        """
        try:
            import diffusers
        except Exception as exc:
            raise RuntimeError('没装 diffusers，无法设置 scheduler') from exc
        cls = getattr(diffusers, name, None)
        if cls is None or not hasattr(cls, 'from_config'):
            raise ValueError(f'未知的 scheduler：{name}')
        current = getattr(pipe, 'scheduler', None)
        config = getattr(current, 'config', None)
        if config is None:
            # 不是 diffusers 的 scheduler（或自定义实现）→ 没法迁移，保持原样。
            # 这里不能抛：切不了 scheduler 不该让整张图失败。
            self._log(f"[direct] 当前 scheduler 没有 config，跳过切换为 {name}")
            return None
        pipe.scheduler = cls.from_config(config)
        return pipe.scheduler

    def _keep(self, key: str, build, need_gb: float = 0.0):
        """取模型（兼容只有 get(key, build) 的旧 keeper / 测试替身）。"""
        import inspect
        keeper = self._keeper
        try:
            takes_need = "need_gb" in inspect.signature(keeper.get).parameters
        except (TypeError, ValueError):
            takes_need = False
        return keeper.get(key, build, need_gb=need_gb) if takes_need else keeper.get(key, build)

    def _keeper_trim(self, keep_last: int = 1) -> None:
        """只保留最近 N 个；替身没有 trim 时退回全卸。"""
        trim = getattr(self._keeper, "trim", None)
        if callable(trim):
            trim(keep_last)
        else:
            self._keeper.unload()

    def _run_image(self, params: dict) -> list[Path]:
        import torch

        key, opts, plugin = self._resolve("image", params)
        cfg = (self.config.get("models") or {}).get("image", {}).get(key, {}) or {}
        ref = cfg.get("path") or cfg.get("repo") or (plugin.target if plugin else "")
        if not ref:
            raise RuntimeError(
                f"模型 {key} 没给 path/repo：config.models.image.{key}.path 或插件的 repo 至少要有一个")
        if not _experimental_weights_ready(key, ref):
            raise RuntimeError(
                f"实验预设 {key} 未预装权重。请先下载 {ref} 到本机 HuggingFace 缓存，"
                "或改用 SD 1.5；铸想不会在生成时静默拉取大模型。")

        steps, w, h, guidance = _compact_image_settings(key, params, opts)
        prompt = params.get("prompt") or ""
        negative = params.get("negative_prompt") or params.get("negative") or ""
        seed = int(params.get("seed") or -1)

        pipe_cls_name = (cfg.get("pipeline") or (plugin.pipeline if plugin else "")
                         or _PIPELINE_BY_BACKEND.get((cfg.get("backend") or "").lower(), "FluxPipeline"))

        def build():
            return self._load_pipe(pipe_cls_name, ref, opts.get("dtype") or "bfloat16",
                                   str(cfg.get("offload") or opts.get("offload") or ""),
                                   str(cfg.get("quant") or opts.get("quant") or "auto"))

        _need = 0.0
        try:
            from .quant import estimate_model_gb as _estimate_gb
            _need = float(_estimate_gb(ref) or 0)
        except Exception:
            _need = 0.0
        pipe = self._keep(f"image:{pipe_cls_name}:{ref}:{cfg.get('quant', 'auto')}:{cfg.get('offload', '')}",
                          build, need_gb=_need)
        if pipe_cls_name == 'StableDiffusionPipeline' and not params.get('reference_image'):
            fitted = _fit_sd15_prompt(prompt, getattr(pipe, 'tokenizer', None))
            if fitted != prompt:
                self._log('[direct] SD1.5 提示词已按 CLIP token 限额整理')
                prompt = fitted
            negative = _fit_sd15_prompt(negative, getattr(pipe, 'tokenizer', None))
            self._log(f'[direct] SD1.5 实际正向提示词: {prompt}')
            self._log(f'[direct] SD1.5 实际负向提示词: {negative}')
        gen = None
        if seed >= 0:
            gen = torch.Generator(device="cuda").manual_seed(seed)

        kwargs = dict(prompt=prompt, num_inference_steps=steps, width=w, height=h)
        if reference := params.get("reference_image"):
            from diffusers import AutoPipelineForImage2Image
            from PIL import Image, ImageOps

            try:
                pipe = AutoPipelineForImage2Image.from_pipe(pipe)
            except ValueError as exc:
                raise ValueError(f"当前直连出图模型不支持按图改图：{key}") from exc
            with Image.open(reference) as source:
                kwargs["image"] = ImageOps.contain(source.convert("RGB"), (w, h))
            kwargs.pop("width")
            kwargs.pop("height")
            kwargs["strength"] = 0.5 if key == "sd_turbo" else 0.65
            kwargs["num_inference_steps"] = steps if key == "sd_turbo" else max(4, steps)
        if gen is not None:
            kwargs["generator"] = gen
        if key == "sd_turbo":
            kwargs["guidance_scale"] = 0.0
            negative = ""
        elif params.get("guidance_scale") is not None:
            kwargs["guidance_scale"] = float(params["guidance_scale"])
        elif guidance is not None:
            kwargs["guidance_scale"] = float(guidance)
        elif params.get("guidance") is not None:
            kwargs["guidance_scale"] = float(params["guidance"])
        if negative and "guidance_scale" in kwargs and float(kwargs["guidance_scale"]) > 1.0 and _accepts_negative_prompt(pipe):
            kwargs["negative_prompt"] = negative
        elif negative:
            self._log("[direct] 当前模型或 CFG 不支持负面提示词；继续使用正面约束")

        # 2026-12-04：允许按模型指定 scheduler（sd15 用 DPM-Solver++，12 步以下比 PNDM 稳）
        sched_name = str(cfg.get("scheduler") or opts.get("scheduler") or "").strip()
        if sched_name:
            self._apply_scheduler(pipe, sched_name)

        actual_guidance = kwargs.get('guidance_scale')
        scheduler = type(pipe.scheduler).__name__ if getattr(pipe, 'scheduler', None) is not None else ''
        self._last_image_metadata = {'guidance_scale': actual_guidance, 'scheduler': scheduler,
                                     'backend': 'direct'}
        self._log(f"[direct] 出图 {key} ({pipe_cls_name}) {w}x{h} {steps}步 CFG={actual_guidance} scheduler={scheduler or '未知'} …")
        t0 = time.time()
        progress_cb = params.get("progress_cb")
        if callable(progress_cb):
            import inspect
            try:
                supports_callback = "callback_on_step_end" in inspect.signature(pipe.__call__).parameters
            except (TypeError, ValueError):
                supports_callback = False
            if supports_callback:
                def on_step(_pipe, step, _timestep, callback_kwargs):
                    progress_cb(step + 1, steps)
                    return callback_kwargs
                kwargs["callback_on_step_end"] = on_step
        out = pipe(**kwargs)
        img = out.images[0]

        # 出完先验一下是不是噪声。量化/加载出问题时模型会"正常"跑完、不报错、
        # 速度快得可疑，但图是纯噪声 —— 宁可直接失败，也不要静默存一张垃圾。
        threshold = NOISE_THRESHOLD_BY_PIPE.get(pipe_cls_name, NOISE_THRESHOLD)
        try:
            override = cfg.get("noise_threshold", opts.get("noise_threshold"))
            if override is not None:
                threshold = float(override)
        except (TypeError, ValueError):
            pass
        score = _noise_score(img)
        if score > threshold:
            raise RuntimeError(
                f"出图异常（拉普拉斯方差 {score:.4f} > {threshold:.3f}，"
                f"{pipe_cls_name} 这一族的正常范围见 logs）。"
                f"通常是量化后端与这个模型不兼容 —— 常见于 quant=bnb8/bnb4 加载 Flux2/Klein。"
                f"改用 quant=none + offload=model 重试；若确认模型正常，"
                f"可在模型配置里调 noise_threshold。")

        name = f"direct_{int(time.time())}_{uuid.uuid4().hex[:6]}.png"
        path = self.out_root / "images" / name
        img.save(path)
        self._log(f"[direct] 出图完成 {round(time.time()-t0,1)}s → {name}（sharpness {score:.4f}）")
        return [path]

    def _load_pipe(self, cls_name: str, ref: str, dtype_name: str = "bfloat16",
                  offload: str = "", quant_pref: str = "auto"):
        """按插件声明的类名从 diffusers 里拿 pipeline，并按显存自动选量化档。

        `quant_pref`：auto / none / fp8 / bnb8 / bnb4 / gguf
        `offload`：空 / model / sequential（显式指定时优先于自动决策）
        """
        import diffusers
        import torch

        from .quant import choose_quant, estimate_model_gb, probe_vram, summary, torch_free_vram

        dtype = getattr(torch, dtype_name, torch.bfloat16)
        cls = getattr(diffusers, cls_name, None)
        if cls is None:
            raise RuntimeError(f"diffusers 里没有 {cls_name}（版本 {diffusers.__version__}）"
                               f"—— 检查插件 YAML 的 pipeline 字段，或升级 diffusers")

        est = estimate_model_gb(ref)
        _total, free, gpu = probe_vram()
        if free <= 0:
            free = torch_free_vram()
        # Known-bad model/backend pairs are not automatic fallback candidates.
        allow_bnb = "Flux2" not in cls_name
        dec = choose_quant(quant_pref, est, free, allow_bnb=allow_bnb)
        import psutil
        ram_free = psutil.virtual_memory().available / (1024 ** 3)
        if est and est * 1.2 > ram_free:
            # ★ 2026-12-04（笔记本 #41）：上一档刚卸载时，系统"可用内存"要过几秒才刷新，
            #   直接报错会把连续换档误判成内存不足。先清一次 + 等最多 8 秒再看。
            purge("（加载前清理）")
            for _ in range(8):
                time.sleep(1)
                ram_free = psutil.virtual_memory().available / (1024 ** 3)
                if est * 1.2 <= ram_free:
                    break
        decision = _ram_decision(est, ram_free)
        if decision == "fail":
            raise RuntimeError(f"加载需要约 {est * 1.2:.1f} GB 空闲内存，目前 {ram_free:.1f} GB。请关闭其他应用或选择更小的预量化模型。")
        if decision == "offload" and not offload:
            # 差得不多：走 CPU offload 换内存（慢一点，但不用让用户先去关别的程序）
            self._log(f"[direct] 空闲内存 {ram_free:.1f} GB 偏紧（需要约 {est * 1.2:.1f} GB）"
                      f"→ 改用内存卸载加载，速度会慢一些")
            dec["offload"] = "model"
        if offload:                       # 插件显式写了就听插件的
            dec["offload"] = offload
        self._log(summary(est, free, dec) + (f"  [{gpu}]" if gpu else ""))

        def build(quant: str, off: str):
            kw = dict(torch_dtype=dtype)
            # Some local Diffusers snapshots contain only fp16 variant weights.
            # Without the variant, from_pretrained looks for absent default files.
            local = Path(str(ref))
            unet = local / "unet"
            if (unet.is_dir() and (unet / "diffusion_pytorch_model.fp16.safetensors").is_file()
                    and not (unet / "diffusion_pytorch_model.safetensors").is_file()
                    and not (unet / "diffusion_pytorch_model.bin").is_file()):
                kw["variant"] = "fp16"
            if quant == "gguf":
                if not hasattr(diffusers, "GGUFQuantizationConfig"):
                    raise RuntimeError("这个 diffusers 版本没有 GGUFQuantizationConfig")
                if not hasattr(cls, "from_single_file"):
                    raise RuntimeError(f"{cls_name} 不支持 from_single_file，不能直接加载 GGUF")
                cfg = diffusers.GGUFQuantizationConfig(compute_dtype=dtype)
                return cls.from_single_file(ref, quantization_config=cfg, **kw)
            if quant in ("bnb8", "bnb4"):
                # diffusers 0.39 要的是 PipelineQuantizationConfig（不是 transformers 的
                # BitsAndBytesConfig）—— 传错类型会报 "must be an instance of PipelineQuantizationConfig"
                #
                # ⚠️ 只量化 transformer，**不要量化 text_encoder**：实测把 Qwen3ForCausalLM
                # 一起量化后，出图是纯噪声（提示词 embedding 已经坏了，但不会报错）。
                from diffusers import PipelineQuantizationConfig
                if quant == "bnb8":
                    cfg = PipelineQuantizationConfig(
                        quant_backend="bitsandbytes_8bit",
                        quant_kwargs={"load_in_8bit": True},
                        components_to_quantize=["transformer"],
                    )
                else:
                    cfg = PipelineQuantizationConfig(
                        quant_backend="bitsandbytes_4bit",
                        quant_kwargs={"load_in_4bit": True, "bnb_4bit_quant_type": "nf4",
                                      "bnb_4bit_compute_dtype": "bfloat16"},
                        components_to_quantize=["transformer"],
                    )
                return cls.from_pretrained(ref, quantization_config=cfg,
                                           device_map="cuda", **kw)
            if quant == "fp8":
                pipe = cls.from_pretrained(ref, use_safetensors=True, low_cpu_mem_usage=True, **kw)
                component = getattr(pipe, "transformer", None) or getattr(pipe, "unet", None)
                if component is None or not hasattr(component, "enable_layerwise_casting"):
                    raise RuntimeError(f"{cls_name} 的模型组件不支持 FP8 分层存储")
                component.enable_layerwise_casting(storage_dtype=torch.float8_e4m3fn, compute_dtype=dtype)
                return pipe
            try:
                return cls.from_pretrained(ref, use_safetensors=True, low_cpu_mem_usage=True, **kw)
            except Exception:
                return cls.from_pretrained(ref, use_safetensors=False, **kw)

        # Respect an explicit choice; auto may fall back to CPU offload only.
        chain = [(dec["quant"], dec["offload"])]
        if quant_pref == "auto" and dec != {"quant": "none", "offload": "model"}:
            if ("none", "model") not in chain:
                chain.append(("none", "model"))

        pipe = None
        last_err = None
        for quant, off in chain:
            try:
                self._log(f"[direct] 加载 {cls_name} ← {ref}  (quant={quant} offload={off or 'none'})")
                pipe = build(quant, off)
                if off == "sequential":
                    pipe.enable_sequential_cpu_offload()
                elif off == "model":
                    pipe.enable_model_cpu_offload()
                elif quant not in ("bnb8", "bnb4"):
                    pipe.to("cuda")
                break
            except Exception as exc:
                last_err = exc
                self._log(f"[direct] 这一档没成（{quant}/{off or 'none'}）：{type(exc).__name__}: {str(exc)[:180]}")
                pipe = None
                purge("加载失败后释放")

        if pipe is None:
            raise RuntimeError(f"{cls_name} 加载失败，所有显存档位都试过了：{last_err}")

        for opt in ("enable_attention_slicing", "enable_vae_slicing"):
            try:
                getattr(pipe, opt)()
            except Exception:
                pass
        if cls_name == "SanaSprintPipeline":
            # Its 1024px VAE decode can exceed a 6 GB budget even for a
            # 512px request; tiling was verified with a capped CUDA process.
            try:
                pipe.vae.enable_tiling(tile_sample_min_width=512, tile_sample_min_height=512)
            except (AttributeError, TypeError) as exc:
                self._log(f"[direct] SANA 分块解码不可用：{exc}")
        return pipe

    # ── 3D ────────────────────────────────────────────────────
    def _run_3d(self, params: dict) -> list[Path]:
        import torch
        from PIL import Image

        key, opts, plugin = self._resolve("3d", params)
        cfg = (self.config.get("models") or {}).get("3d", {}).get(key, {}) or {}
        ref = cfg.get("path") or cfg.get("repo") or (plugin.target if plugin else "")
        if not ref:
            raise RuntimeError(
                f"模型 {key} 没给 path/repo：config.models.3d.{key}.path 或插件的 repo 至少要有一个")

        loader = str(cfg.get("loader") or (plugin.loader if plugin else "") or
                     "hy3dgen.shapegen.Hunyuan3DDiTFlowMatchingPipeline")

        if loader.startswith("hy3dgen.") and Path(str(ref)).is_dir():
            from ..runtime_compat import find_legacy_3d_python, legacy_dinov2_mismatch
            subfolder = str(opts.get("subfolder") or "hunyuan3d-dit-v2-0")
            checkpoint = Path(str(ref)) / subfolder / "model.fp16.safetensors"
            reason = legacy_dinov2_mismatch(checkpoint)
            if reason:
                if os.environ.get("FORGEFORM_3D_WORKER") == "1":
                    raise RuntimeError(reason)
                interpreter = find_legacy_3d_python(self.config)
                if not interpreter:
                    raise RuntimeError(reason + " 未检测到兼容的 Python 环境。")
                return self._run_3d_in_worker(interpreter, params)

        img_path = params.get("image_path") or ""
        if not img_path or not Path(img_path).exists():
            raise FileNotFoundError(f"输入图片不存在: {img_path}")
        image = Image.open(img_path).convert("RGBA")

        steps = int(params.get("steps") or opts.get("steps") or 30)
        octree = int(params.get("octree_resolution") or opts.get("octree") or 256)
        guidance = float(params.get("guidance_scale") or opts.get("guidance_scale") or opts.get("guidance") or 6.0)
        dtype = getattr(torch, str(opts.get("dtype") or "float16"), torch.float16)

        low_ram = use_low_memory(self.config)
        def build():
            from .lazy_gpu_load import local_checkpoint

            # Keep the checkpoint on CPU while constructing fp16 parameters on
            # the GPU: loading both full checkpoint and model on CUDA doubles
            # peak VRAM and fails on a 6 GiB limit. CPU RAM use still depends on
            # the runtime and must be measured on target hardware.
            # 2026-12-05（现场 0xC0000005）：先算提交内存账。
            #   job object 限制下，torch/safetensors 的原生分配不检查返回值，
            #   超限时直接访问违例而不是 MemoryError（日志里一点痕迹都没有）。
            try:
                from .. import memory_guard as _mg
                _ref_path = str(ref)
                if os.path.isdir(_ref_path):
                    _ck = os.path.join(_ref_path, str(opts.get('subfolder') or ''), 'model.fp16.safetensors')
                else:
                    _ck = _ref_path
                _info = _mg.ensure_commit(_mg.need_for_checkpoint(_mg.checkpoint_gb(_ck)),
                                          what=f'3D 模型 {key}')
                if _info:
                    self._log(f"[direct] 提交内存：上限 {_info.limit_gb:.1f} GB / 可用 {_info.available_gb:.1f} GB")
            except RuntimeError:
                raise
            except Exception:
                pass
            prev_default = torch.get_default_device() if hasattr(torch, "get_default_device") else torch.empty(0).device
            prev_dtype = torch.get_default_dtype()
            low_hy3d = low_ram and loader.startswith("hy3dgen.")
            if low_hy3d:
                subfolder = str(opts.get("subfolder") or "hunyuan3d-dit-v2-0")
                local_checkpoint(str(ref), subfolder)
            try:
                if low_hy3d:
                    self._log("[direct] 低内存模式：CPU 权重、GPU fp16 构建；系统内存占用依运行环境而定")
                    torch.set_default_device("cuda")
                    torch.set_default_dtype(dtype)
                mod, _, cls = loader.rpartition(".")
                if not mod:
                    raise RuntimeError(f"loader 要写完整路径，例如 hy3dgen.shapegen.XXX: {loader}")
                self._log(f"[direct] 加载 {cls} ← {ref}")
                M = __import__(mod, fromlist=[cls])
                load_kw = {"device": "cuda", "dtype": dtype}
                if opts.get("subfolder"):
                    load_kw["subfolder"] = opts["subfolder"]
                return getattr(M, cls).from_pretrained(ref, **load_kw)
            finally:
                if low_hy3d:
                    torch.set_default_device(prev_default)
                if low_hy3d and torch.get_default_dtype() != prev_dtype:
                    torch.set_default_dtype(prev_dtype)

        _need3d = 0.0
        try:
            from .quant import estimate_model_gb as _estimate_gb3d
            _need3d = float(_estimate_gb3d(ref) or 0)
        except Exception:
            _need3d = 0.0
        pipe = self._keep(f"3d:{loader}:{ref}", build, need_gb=_need3d)
        self._log(f"[direct] 3D 生成 {key} steps={steps} octree={octree} …")
        t0 = time.time()
        kwargs_3d = dict(image=image, num_inference_steps=steps,
                         guidance_scale=guidance, octree_resolution=octree,
                         num_chunks=2000 if low_ram else 8000, output_type="trimesh")
        text_prompt = str(params.get("prompt") or "").strip()
        if text_prompt:
            import inspect
            try:
                accepts_prompt = "prompt" in inspect.signature(pipe.__call__).parameters
            except (TypeError, ValueError):
                accepts_prompt = False
            if accepts_prompt:
                kwargs_3d["prompt"] = text_prompt
                self._log("[direct] 建模使用图片与文字条件")
            else:
                self._log("[direct] 当前建模模型不支持文字条件，本次只使用图片")
        progress_cb = params.get("progress_cb")
        if callable(progress_cb) and loader.startswith("hy3dgen."):
            def on_3d_step(step, _timestep, _outputs):
                progress_cb(step + 1, steps)
            kwargs_3d.update(callback=on_3d_step, callback_steps=1)
        meshes = pipe(**kwargs_3d)
        mesh = meshes[0] if isinstance(meshes, (list, tuple)) else meshes

        # 【2026-11-26 修】直连后端原来完全没读 params["max_facenum"]，
        # 导致 2mini@512 直接吐 327 万面（ComfyUI 那条路是 20 万）。
        # 实测（低显存账本）：面数不影响采样显存，但会影响收尾时间、内存、
        # 以及后面 STL 导出/切片器的加载时间 —— 所以这里补上 quadric 减面。
        faces_before = int(len(mesh.faces))
        max_faces = int(params.get("max_facenum") or 0)
        if max_faces > 0 and faces_before > max_faces:
            try:
                mesh = mesh.simplify_quadric_decimation(face_count=max_faces)
                self._log(f"[direct] 减面 {faces_before:,} → {len(mesh.faces):,}"
                          f"（max_facenum={max_faces:,}）")
            except Exception as e:
                self._log(f"[direct] 减面失败，保留原网格 {faces_before:,} 面：{e}")

        name = f"direct3d_{int(time.time())}_{uuid.uuid4().hex[:6]}.glb"
        path = self.out_root / "3d" / name
        mesh.export(str(path))
        self._log(f"[direct] 3D 完成 {round(time.time()-t0,1)}s "
                  f"faces={len(mesh.faces):,} → {name}")
        return [path]

    def _run_3d_in_worker(self, interpreter: str, params: dict) -> list[Path]:
        """Use a separately probed runtime without changing either environment."""
        import json
        import subprocess

        root = Path(__file__).resolve().parents[2]
        env = os.environ.copy()
        env.update(FORGEFORM_3D_WORKER="1", PYTHONUTF8="1", PYTHONIOENCODING="utf-8",
                   HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
        env["PYTHONPATH"] = str(root) + os.pathsep + env.get("PYTHONPATH", "")
        self._log(f"[direct] 当前运行时不兼容，使用已探测的独立建模环境: {interpreter}")
        try:
            result = subprocess.run([interpreter, "-m", "backend.backends.mesh_worker"],
                                    input=json.dumps({"config": self.config, "params": params}, ensure_ascii=False),
                                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                                    cwd=str(root), env=env, timeout=1800,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("独立建模进程超时，未返回模型") from exc
        marker = "FORGEFORM_WORKER_RESULT "
        lines = [line for line in result.stdout.splitlines() if line.startswith(marker)]
        if result.returncode or not lines:
            raise RuntimeError(f"独立建模进程失败（退出码 {result.returncode}）：{result.stderr[-1200:]}")
        try:
            paths = [Path(p) for p in json.loads(lines[-1][len(marker):])]
            target = (self.out_root / "3d").resolve()
            if not paths or any(not p.is_file() or target not in p.resolve().parents for p in paths):
                raise ValueError("产物不在任务输出目录或不存在")
            return paths
        except (TypeError, ValueError, OSError) as exc:
            raise RuntimeError(f"独立建模进程返回无效产物：{exc}") from exc

    # ── 生命周期 ──────────────────────────────────────────────
    def close(self) -> None:
        self._keeper.unload()
        self._server.stop()
