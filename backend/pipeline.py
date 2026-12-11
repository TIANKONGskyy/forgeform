"""Pipeline - 核心编排器，app.py 的全部后端接口"""
import json
import time
import shutil
import hashlib
import functools
import threading
import requests
import re
from pathlib import Path
from typing import Optional, Callable, List
from .friendly_errors import friendly as _friendly
from . import gpu_guard
from .logger import get_logger
from .env import normalize_config_paths
from .prompt_enhancer import enhance_local as llm_enhance, split_sections, is_ollama_running

logger = get_logger("pipeline")

_RELEASE_TIMERS: dict = {}


def _auto_release(kind: str, delay: float = 8.0):
    """任务返回后延迟几秒释放本进程的图片/3D 模型（星枢“不用即卸”）。"""
    def deco(fn):
        @functools.wraps(fn)
        def wrapper(self, *args, **kwargs):
            old = _RELEASE_TIMERS.pop(kind, None)
            if old:
                old.cancel()
            try:
                return fn(self, *args, **kwargs)
            finally:
                timer = threading.Timer(delay, self._release_owned, args=(kind,))
                timer.daemon = True
                _RELEASE_TIMERS[kind] = timer
                timer.start()
        return wrapper
    return deco


_VRAM_GB_CACHE: dict = {"v": None}


def _vram_gb() -> float:
    """总显存（GB）。拿不到返回 0（当作"未知"，调用方按配置走，不乱降档）。"""
    if _VRAM_GB_CACHE["v"] is not None:
        return _VRAM_GB_CACHE["v"]
    gb = 0.0
    try:
        import subprocess
        r = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        gb = round(float(r.stdout.strip().splitlines()[0].strip()) / 1024, 1)
    except Exception:
        try:
            import torch
            if torch.cuda.is_available():
                _free, total = torch.cuda.mem_get_info()
                gb = round(total / 1024 ** 3, 1)
        except Exception:
            gb = 0.0
    _VRAM_GB_CACHE["v"] = gb
    return gb


def _octree_cap_by_vram(vram_gb: float) -> int | None:
    """按显存给建模八叉树封顶（2026-12-06 首版；2026-12-09 按实测上调）。

    实测（RTX 3060 Laptop 6 GB / hunyuan_mini / 同一张参考图，2026-12-09 扫档）：
      192 →  37 s / 17.9 万面 / 峰值 3.73 GB / 水密
      256 →  47 s / 32.5 万面 / 峰值 3.80 GB / 水密
      384 → 175 s / 73.8 万面 / 峰值 4.32 GB / 有 8 个连通块、不水密
      512 → 517 s / 125.3 万面 / 峰值 5.34 GB / 26 个连通块
    显存占用几乎不随八叉树涨（3.7→5.3 GB），所以 <8 GB 完全可以跑 384；
    512 也能跑（5.34 GB），但一张要 8 分半，只适合"终稿"手动选，不做默认。

    分档：
      < 8 GB → 384（默认"快速"仍是 256，用户选"标准"才到 384）
      8–12 GB → 512
      ≥ 12 GB → 不额外封顶（交给 config）
    拿不到显存（0）时返回 None，不擅自降档。
    """
    if vram_gb <= 0:
        return None
    if vram_gb < 8:
        return 384
    if vram_gb < 12:
        return 512
    return None


def _commit_free_gb() -> float:
    """本机还能提交多少内存（GB）。0 = 读不到。

    ★ 2026-12-10 实测：15.8 GB 内存 + 4.3 GB 页面文件 → 提交上限只有 20 GB。
      hunyuan 3D 要 7.6 GB，前面出图刚释放、系统还没回收干净时只剩 3.0 GB →
      python311.dll 直接 0xc0000005（访问违例）崩掉，日志停在"3D 生成…"那行，
      用户看到的是"建模没反应"。这不是模型问题，是**提交内存不够**。
    """
    try:
        import ctypes

        class _MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong),
                        ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong),
                        ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong),
                        ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong),
                        ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

        st = _MEMORYSTATUSEX()
        st.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
            return 0.0
        return st.ullAvailPageFile / 1024 ** 3
    except Exception:
        return 0.0


def _octree_cap_by_commit(free_gb: float) -> int | None:
    """按"可用提交内存"给八叉树封顶 —— 防止 3D 直接把进程打崩。

    实测参考：octree 384 的进程提交峰值约 7.6 GB，256 约 6.4 GB，192 约 5.6 GB。
      可用 < 7.0 GB → 256
      可用 < 5.5 GB → 192
    拿不到数值（0）时返回 None，不擅自降档。
    """
    if free_gb <= 0:
        return None
    if free_gb < 5.5:
        return 192
    if free_gb < 7.0:
        return 256
    return None


def _limit_3d_octree(requested: int, config: dict) -> tuple[int, int | None]:
    """Apply a chosen runtime limit, including to explicit quality overrides."""
    raw = (config.get("runtime") or {}).get("max_3d_octree")
    caps = []
    try:
        cap = int(raw)
        if 64 <= cap <= 1024:
            caps.append(cap)
    except (TypeError, ValueError):
        pass
    by_vram = _octree_cap_by_vram(_vram_gb())
    if by_vram:
        caps.append(by_vram)
    by_commit = _octree_cap_by_commit(_commit_free_gb())
    if by_commit:
        caps.append(by_commit)
        try:
            print(f"[3d] 可用提交内存偏低 → 八叉树封顶 {by_commit}", flush=True)
        except Exception:
            pass
    if not caps:
        return requested, None
    effective = min(caps)
    return min(requested, effective), effective


def _heal_fragments(path: str) -> dict:
    """把 3D 产物的碎块并回主体并补洞（2026-12-09）。

    为什么需要：384 octree 以上，hunyuan-2mini 会把细连接（舵面、螺旋桨、薄壁）
    解析成独立壳体 —— 实测 384 出 8 块、512 出 26 块，`is_watertight` 变 False。
    以前只有导 STL 时才修，用户看到的 GLB 和预览都是"零件散着"。

    做法：保留面数 >= max(200, 最大块 1%) 的块 → 合并 → pymeshfix 补洞写回。
    少于 1% 的当碎屑丢掉（和 `_drop_debris` 同一套判据）。
    """
    import trimesh
    mesh = trimesh.load(path, force="mesh")
    if len(mesh.faces) == 0:
        return {"changed": False, "reason": "空网格"}
    # 用**面邻接**算连通块，不用 mesh.split()：80 万面以上时 split 会递归爆栈
    # （实测 RecursionError: maximum recursion depth exceeded）。
    try:
        import numpy as np
        comps = trimesh.graph.connected_components(
            mesh.face_adjacency, nodes=np.arange(len(mesh.faces)), min_len=1)
    except Exception as exc:                        # noqa: BLE001
        return {"changed": False, "reason": f"连通块计算失败: {exc!r}"}
    if len(comps) <= 1 and mesh.is_watertight:
        return {"changed": False, "components_in": len(comps), "watertight": True}
    comps = sorted(comps, key=len, reverse=True)
    keep = [c for c in comps if len(c) >= max(200, len(comps[0]) * 0.01)]
    if not keep:                                    # 极小网格：至少保住最大的那块
        keep = [comps[0]]
    keep_faces = np.concatenate(keep) if len(keep) > 1 else keep[0]
    merged = mesh.submesh([keep_faces], append=True)
    faces_in = len(merged.faces)
    try:
        import pymeshfix
        fixer = pymeshfix.MeshFix(merged.vertices, merged.faces)
        fixer.repair()
        healed = trimesh.Trimesh(vertices=fixer.points, faces=fixer.faces, process=False)
    except Exception as exc:                        # noqa: BLE001
        return {"changed": False, "reason": f"pymeshfix 失败: {exc!r}"}
    healed.export(path)
    return {"changed": True, "components_in": len(comps), "kept": len(keep),
            "faces_in": faces_in, "faces_out": len(healed.faces),
            "watertight": bool(healed.is_watertight)}


def _limit_image_dimensions(width: int, height: int, config: dict) -> tuple[int, int]:
    """Scale down to a chosen resource cap while preserving the aspect ratio.

    2026-12-06：分辨率只在显存 ≥12 GB 时才值得放宽。
    实测（#87）：标准档 512→768 耗时 30→51 s、显存 3.1→4.6 GB，
    而归一化清晰度反而从 257 降到 107（步数没跟着加）。6 GB 机器上不要放开。
    """
    try:
        cap = int((config.get("runtime") or {}).get("max_image_dimension"))
    except (TypeError, ValueError):
        return width, height
    if _vram_gb() and _vram_gb() < 12:
        cap = min(cap, 512)
    if cap < 64 or cap > 4096 or max(width, height) <= cap:
        return width, height
    factor = cap / max(width, height)
    return max(64, int(width * factor) // 8 * 8), max(64, int(height * factor) // 8 * 8)


def _shared_release_allowed() -> bool:
    """Shared services are never unloaded unless explicitly enabled by operator."""
    from .resource_policy import allow_shared_release
    return allow_shared_release()


def hd_redraw_policy(config: dict | None = None) -> str:
    """要不要做高清重绘：返回 'on' / 'off(低配)' / 'off(配置)'。

    ★ 2026-12-05 用户明确要求：底显存/底内存设备默认不开。
      实测（6 GB 显存 / 15.8 GB 内存）：1024²、37 步、denoise 0.5 会把虚拟内存打满，
      一步 47 秒、整体近 2 小时，用户看到的就是“卡死”。
    配置可强制：stages.image.hd_redraw = 'on' / 'off' / 'auto'（默认 auto）。
    """
    cfg = (config or {})
    want = str(((cfg.get('stages') or {}).get('image') or {}).get('hd_redraw') or 'auto').lower()
    if want in ('on', 'true', '1', 'yes'):
        return 'on'
    if want in ('off', 'false', '0', 'no'):
        return 'off(配置)'
    runtime = cfg.get('runtime') or {}
    if runtime.get('low_memory'):
        return 'off(低配)'
    try:
        import psutil
        ram_gb = psutil.virtual_memory().total / (1024 ** 3)
    except Exception:
        ram_gb = 0.0
    vram_gb = 0.0
    try:
        from .backends.quant import probe_vram
        total, _free, _gpu = probe_vram()
        vram_gb = float(total or 0)
    except Exception:
        vram_gb = 0.0
    if (ram_gb and ram_gb < 24.0) or (vram_gb and vram_gb < 8.0):
        return 'off(低配)'
    return 'on'


def _release_chat_gpu() -> None:
    """生成前把对话大脑让出去。

    V100 32G 只能住一个：Strata 125B 约 29.5GB、Ollama 27B 约 19GB、
    ComfyUI 出图/建模也要十几 GB。provider=strata 时先停 Strata；
    如果对话正在回答，先等它答完（最多 30s），还忙就拒绝这次生成——
    不打断回答，也不让 ComfyUI 和 Strata 抢显存。
    """
    from backend import describer, gpu_state
    provider = describer._agent_cfg_light().get("provider")
    # 2026-12-05（笔记本 #71）：以前非 strata 就整段 return，
    #   provider=ollama 的机器永远不释放：qwen3.5:2b 常驻 1.7GB，
    #   出图只剩 4.3GB → 走 CPU offload → 吃内存 → 一步 47 秒。
    if provider == "ollama":
        if not _shared_release_allowed():
            print("[pipeline] 保留共享对话服务；若显存不足请等待或手动释放。")
            return
        if gpu_state.is_chatting():
            print("[pipeline] 对话还在回答，等它结束后再让出显存…")
            if not gpu_state.wait_chat_idle(30):
                raise RuntimeError("对话还在回答，请等这一轮结束后再点生成")
        try:
            if describer.ollama_stop():
                print("[pipeline] 已卸载 Ollama 对话模型，腾出显存给生成")
            else:
                print("[pipeline] 未能确认 Ollama 模型已释放，请检查显存占用")
        except Exception as exc:
            print(f"[pipeline] 卸载 Ollama 模型失败（不影响生成）：{exc}")
        return
        return
    if provider == "openai":
        # 2026-12-09：ff-llm（llama.cpp 内核）—— 同步卸载，立刻还显存。
        if gpu_state.is_chatting():
            print("[pipeline] 对话还在回答，等它结束后再让出显存…")
            if not gpu_state.wait_chat_idle(30):
                raise RuntimeError("对话还在回答，请等这一轮结束后再点生成")
        try:
            if describer.openai_unload():
                print("[pipeline] 已卸载本地对话模型（星枢 → llama.cpp），腾出显存给生成")
        except Exception as exc:
            print(f"[pipeline] 卸载本地对话模型失败（不影响生成）：{exc}")
        return
    if provider != "strata":
        return
    if not _shared_release_allowed():
        print("[pipeline] 保留共享对话服务；若显存不足请等待或手动释放。")
        return
    if gpu_state.is_chatting():
        print("[pipeline] 对话还在回答，等它结束后再让出显存…")
        if not gpu_state.wait_chat_idle(30):
            raise RuntimeError("对话还在回答，请等这一轮结束后再点生成")
        print("[pipeline] 对话已结束，开始生成")
    describer.strata_stop()


class PipelineState:
    """Pipeline 状态追踪"""
    
    def __init__(self):
        self.reset()
    
    def reset(self):
        self.image_paths = []
        self.selected_image_path = ""
        self.current_glb_path = ""
        self.current_video_path = ""
        self.steps_done = []
        self.steps_pending = ["image", "video", "3d", "stl"]
    
    def pipeline_html(self):
        """渲染 Pipeline 进度条 HTML（含 data 属性用于 CSS 动画）"""
        all_steps = [
            ("image", "🎨", "图片"),
            ("video", "🎬", "视频"),
            ("3d", "🧊", "3D"),
            ("stl", "📦", "STL"),
        ]
        parts = []
        for i, (key, icon, name) in enumerate(all_steps):
            active = key == self.steps_pending[0] if self.steps_pending else False
            done = key in self.steps_done
            cls = "step done" if done else ("step active" if active else "step")
            data_state = "done" if done else ("active" if active else "pending")
            parts.append(
                f'<div class="{cls}" data-state="{data_state}">'
                f'<span class="si">{icon}</span>'
                f'<span class="sn">{name}</span>'
                f'</div>'
            )
            if i < len(all_steps) - 1:
                conn_cls = "conn done" if done else "conn"
                parts.append(f'<div class="{conn_cls}"></div>')
        return '<div class="pipe" role="progressbar">' + ''.join(parts) + '</div>'


class Pipeline:
    """AI 创意工坊 Pipeline"""
    
    def __init__(self, config_path: str = None):
        # 加载配置
        if config_path is None:
            config_path = str(Path(__file__).parent.parent / "config.json")
        
        # ★ 2026-11-15：用 utf-8-sig。用户拿记事本改过 config.json 就会带 BOM，
        #   而 utf-8 读 BOM 会抛 "Unexpected UTF-8 BOM" —— 应用直接起不来。
        #   utf-8-sig 对无 BOM 的文件完全等价，是安全的一刀切。
        with open(config_path, "r", encoding="utf-8-sig") as f:
            self.config = json.load(f)

        # paths.* 统一展开成绝对路径（相对值按仓库根解析，${COMFYUI_DIR} 按环境变量展开）。
        # config.example.json 只写相对值，所以这一步是"clone 下来就能跑"的关键。
        normalize_config_paths(self.config)
        
        # 兼容旧代码：如果 config 没有 stages 键，从 models 构建
        if "stages" not in self.config:
            self.config["stages"] = {}
            for stage_name, models in self.config.get("models", {}).items():
                self.config["stages"][stage_name] = {
                    "models": models,
                    "default_model": self.config.get("generation", {}).get(f"default_{stage_name}_model", "")
                }
        
        # 初始化生成后端。
        # 默认是 ComfyUI（config 里不写 backend 就完全走老路）；
        # 写 "backend": {"mode": "direct"} 就换成 diffusers / hy3dgen 直连，见 docs/BACKENDS.md。
        # 属性名仍叫 self.comfy —— 下面二十多处调用因此一行都不用改。
        from .backends import make_backend
        self.comfy = make_backend(self.config)
        self.backend_mode = getattr(self.comfy, "name", "comfyui")
        
        # 状态
        self.state = PipelineState()
        self._log_lines = []
        
        # 确保输出目录存在
        output_dir = Path(self.config["paths"]["output"])
        output_dir.mkdir(parents=True, exist_ok=True)
        (output_dir / "images").mkdir(exist_ok=True)
        (output_dir / "videos").mkdir(exist_ok=True)
        (output_dir / "3d").mkdir(exist_ok=True)
        (output_dir / "stl").mkdir(exist_ok=True)
    
    # ─── 配置查询 ───────────────────────────────────────────
    
    def get_stage_models(self, stage_name: str) -> List[tuple]:
        """返回 [(key, display_name)]"""
        # 特殊名映射
        config_key = stage_name
        if stage_name == "threed":
            config_key = "3d"
        
        models = self.config.get("models", {}).get(config_key, {})
        result = []
        for key, m in models.items():
            if isinstance(m, dict):
                result.append((key, m.get("name", key)))
        return result if result else [(stage_name, stage_name)]
    
    def get_quality_presets(self) -> List[str]:
        """返回精度预设列表"""
        return ["快速", "标准", "高质量", "极致"]
    
    def get_resolutions(self) -> dict:
        """返回分辨率选项"""
        return {
            "1024×1024 (正方形)": (1024, 1024),
            "1344×768 (推荐)": (1344, 768),
            "768×1344 (竖版)": (768, 1344),
            "1536×640 (超宽)": (1536, 640),
            "512×512 (快速)": (512, 512),
        }
    
    # ─── 服务状态 ───────────────────────────────────────────
    
    def is_comfy_running(self) -> bool:
        return self.comfy.is_running()

    def cancel_current(self) -> bool:
        """中断当前 ComfyUI 任务（2026-08-13 新增）"""
        try:
            return self.comfy.interrupt()
        except Exception:
            return False
    
    def is_ollama_running(self) -> bool:
        return is_ollama_running()
    
    def get_queue(self) -> dict:
        """获取 ComfyUI 队列状态（按 config 端口聚合；单卡时 image/media 同端口，去重）"""
        running = pending = 0
        ports_cfg = self.config.get("comfyui_ports", {})
        img_port = ports_cfg.get("image", 8188)
        media_port = ports_cfg.get("media", img_port)
        for port in sorted({img_port, media_port}):
            try:
                r = requests.get(f"http://127.0.0.1:{port}/queue", timeout=5)
                if r.status_code == 200:
                    data = r.json()
                    running += len(data.get("queue_running", []))
                    pending += len(data.get("queue_pending", []))
            except Exception:
                pass
        return {"running": running, "pending": pending}
    
    # ─── 日志 ─────────────────────────────────────────────
    
    def _log(self, msg: str):
        ts = time.strftime("%H:%M:%S")
        line = f"[{ts}] {msg}"
        self._log_lines.append(line)
        if len(self._log_lines) > 50:
            self._log_lines = self._log_lines[-50:]
        logger.info(msg)
    
    def get_log_text(self) -> str:
        return "\n".join(self._log_lines[-20:])

    def _upload_image(self, path: str, stage: str, model_config: dict) -> str:
        if self.backend_mode == "hybrid":
            return self.comfy.upload_image(path, stage=stage, model_config=model_config)
        return self.comfy.upload_image(path, stage=stage)
    
    # ─── 提示词扩写 ─────────────────────────────────────
    
    def enhance_prompt(self, prompt: str) -> str:
        """扩写提示词（IMAGE + 3D 双段）。

        2026-11-28：没有可用对话模型时不再静默返回原文 —— 改用规则扩写，
        并在日志里说清"用的是规则"，避免用户以为 LLM 生效了。
        """
        if not prompt or not prompt.strip():
            return prompt
        from . import prompt_enhance as _pe

        result = llm_enhance(prompt)
        if result and result != prompt:
            self._log(f"✨ 提示词扩写（LLM）: {len(prompt)} → {len(result)} chars")
            return result
        sections = _pe.offline_enhance(prompt)
        merged = (sections.get("image") or prompt)
        self._log(f"✨ 提示词扩写（规则兜底，无可用对话模型）: {len(prompt)} → {len(merged)} chars")
        return merged

    def enhance_sections(self, prompt: str) -> dict:
        """扩写并拆分 IMAGE/3D 分段（2026-08-11：3D 用结构段，细节更好）
        返回 {"image": str, "three_d": str}
        """
        enhanced = self.enhance_prompt(prompt)
        sections = split_sections(enhanced)
        if not sections["three_d"]:
            sections["three_d"] = enhanced  # 兼容旧模型输出
        return sections
    
    # ─── 图片生成 ─────────────────────────────────────────
    
    def _ensure_english(self, prompt: str) -> str:
        """FLUX T5 对中文理解差（实测中文直调会主题漂移，生成无关内容）。
        检测到中文自动翻译成英文再提交（2026-08-12 VLM 排查发现）
        """
        if prompt and re.search(r'[\u4e00-\u9fff]', prompt):
            from backend.prompt_enhancer import translate
            en = translate(prompt, "en")
            if en:
                self._log("🌐 中文提示词已自动翻译为英文")
                return en
        return prompt

    def _generate_images_cloud(self, prompt: str, model_key: str, mc: dict,
                               count: int, StageResult) -> List:
        """云端出图。失败返回 success=False 的结果，不抛（和本地行为一致）。"""
        from backend import cloud as _cloud
        import time as _t
        # `cloud` 允许两种写法：true（用 cloud.image 的全局配置）或
        # {"size": "...", "model": "..."}（就地覆盖几个字段）。
        _opt = mc.get("cloud")
        overlay = _opt if isinstance(_opt, dict) else {}
        # 云端配置优先取**本 pipeline 读的那份 config** 里的 cloud.<用途>，
        # 这样换 config 文件（多机部署、测试）不会意外读到别处的 key 配置。
        _cc = dict((self.config.get("cloud") or {}).get("image") or {})
        _cc.update({k: v for k, v in overlay.items() if k != "size"}) if overlay else None
        outs = []
        for i in range(max(1, int(count))):
            t0 = _t.time()
            try:
                dest = Path(self.config.get("paths", {}).get("output", "outputs")) \
                    / "images" / f"cloud_{int(_t.time())}_{i}.png"
                path = _cloud.image(prompt, str(dest),
                                    size=overlay.get("size", "1024x1024"),
                                    cfg=_cc or None)
                from .white_background import composite_white
                white_ok, white_note = composite_white(path)
                outs.append(StageResult(
                    success=True, output_path=path,
                    duration_s=_t.time() - t0,
                    metadata={"cloud": True, "model": model_key, "engine": "cloud",
                              "white_background": white_ok, "white_background_note": white_note}))
            except Exception as exc:
                outs.append(StageResult(
                    success=False, output_path="",
                    duration_s=_t.time() - t0,
                    error=f"云端出图失败: {type(exc).__name__}: {exc}"))
        return outs

    def _release_owned(self, kind: str) -> None:
        """只释放本 Pipeline 自己拥有的图片/3D 模型，不碰共享服务。"""
        try:
            bk = getattr(self, "comfy", None)
            direct = getattr(bk, "_direct", None) or bk
            fn = getattr(direct, "release_image_models" if kind == "image"
                         else "release_3d_models", None)
            if callable(fn):
                fn()
            from .xingshu import vram
            vram.release(kind)
        except Exception:
            pass

    @_auto_release("image")
    def generate_images(self, prompt: str, count: int = 1,
                       model_key: str = "flux", quality_name: str = "标准",
                       resolution: str = "1024×1024", seed: int = -1,
                       negative: str = "", progress_cb: Callable = None,
                       skip_cache: bool = False,
                       steps_override: int = 0,
                       reference_image: str = None,
                       guidance_override: float = None) -> List:
        """生成图片，返回 StageResult 列表。

        steps_override：>0 时覆盖质量档位计算的步数，让 UI 步数滑块生效。
        reference_image：ComfyUI 使用 Qwen-Image-2.1，直连使用已选模型的 img2img。
        """
        from .stages.base import StageResult

        # 星枢显存档本：出图前记一笔；真正卸载仍由下面的 release_3d_models 等完成。
        try:
            from .xingshu import vram
            from .xingshu.catalog import estimate_gb
            vram.release("mesh")
            vram.lease("image", estimate_gb("image", model_key), model_key)
        except Exception:
            pass

        # ★ 2026-12-07（本机）：出图前把**建模模型**卸掉 —— 与 generate_3d 里
        #   「建模前释放出图模型」对称。用户原话：「点击生图时把 ollama 和所有
        #   铸想的别的在内存中和显存中的模型卸载，点击建模时同理」。
        #   只卸本进程自己拥有的直连模型，不碰共享服务。
        try:
            _bk = self.comfy
            _direct = getattr(_bk, '_direct', None) if getattr(_bk, 'name', '') == 'hybrid' else _bk
            _release3d = getattr(_direct, 'release_3d_models', None)
            if callable(_release3d):
                _release3d()
        except Exception as _e:
            print(f"[DSH] 出图前释放建模模型跳过：{_e!r}", flush=True)

        # Physical print sizes/settings stay in project state and export, not
        # as unverifiable pixel-level conditions for the image model.
        from .prompt_enhance import visual_reference_prompt
        prompt = visual_reference_prompt(prompt)

        # ★ 2026-11-15：模型配置里写了 cloud 就走云端（本地没装权重也能出图）。
        #   形状与本地 StageResult 保持一致，上层代码不用改。
        img_models = (self.config.get("models") or {}).get("image") or {}
        _mc = img_models.get(model_key) or {}
        model_cfg = img_models.get(model_key, next(iter(img_models.values()), {}))
        if _mc.get("cloud"):
            if reference_image:
                return [StageResult(False, error="当前云端模型未接入参考图修改")]
            from .describer import _ensure_clean_background, _strip_negations
            from .prompt_enhance import requests_multiple_subjects
            prompt = _ensure_clean_background(_strip_negations(prompt, force_single=not requests_multiple_subjects(prompt)))
            return self._generate_images_cloud(prompt, model_key, _mc, count, StageResult)

        _release_chat_gpu()
        direct_edit = bool(reference_image and self.backend_mode == "direct")
        if reference_image and self.backend_mode == "hybrid":
            direct_edit = getattr(self.comfy.pick("image", model_cfg), "name", "comfyui") == "direct"
        sdxl_edit = False
        if reference_image and not direct_edit:
            try:
                from . import model_manager
                installed = {row["key"] for row in model_manager.list_models()
                             if row.get("kind") == "image" and row.get("installed")}
                sdxl = img_models.get("sdxl") or {}
                if "qwen21_ref" not in installed and "sdxl" in installed and str(sdxl.get("family", "")).lower() == "sdxl":
                    model_key, model_cfg, sdxl_edit = "sdxl", sdxl, True
                    self._log("参考图专用模型未就绪，使用 SDXL 图生图近似重绘；未指定细节可能改变。")
            except Exception:
                pass
        _release_chat_gpu()
        # Qwen 图像编辑可以直接处理中文；其余模型保留原来的翻译流程。
        if not reference_image or direct_edit or sdxl_edit:
            prompt = self._ensure_english(prompt)
        if "【IMAGE】" in prompt:
            sections = split_sections(prompt)
            if sections.get("image"):
                prompt = sections["image"]

        # ★★ 2026-10-15 加：把**真正提交给模型**的提示词打出来 ★★
        #
        # 为什么必须打这一行：用户的报障是"要浣熊/大象，出的是卡通小人"，
        # 而界面上显示的英文扩写**一直是对的** —— 光看扩写日志永远分不清
        # "扩写写错了" 还是 "送进去的根本不是它"。实测这两种情况长得一模一样：
        #   · 日志有 "✨ 生图提示词扩写+英译: 17→138 字符"（扩写正确、长度也合理）
        #   · 但出图完全跑题
        # 只有把最终交给 ComfyUI 的那串字打出来，才能一眼定位是上游写错、
        # 中途被替换、还是这里读到的压根是另一个变量。
        #
        # 注意：这里已经是**最终值**（翻译 + 分节提取都做完了），
        # 所以它和 CLIPTextEncode 里收到的文本是一致的。
        # 注意：用 print 不用 self._log —— 实测 self._log 不写到这个 stdout，
        # 加了等于没加（排查时会被误导成"这行代码没执行"）。print 才真的落盘。

        # ══════════════════════════════════════════════════════════
        # ★★ 最后一道兜底：否定词清除 + 单物体强制（2026-10-17）★★
        #
        # 为什么必须放在**这里**（而不是只在 describer 里）：
        #   实测发现有路径**绕过** _clean_image_prompt 直接把字符串送到这里 ——
        #   「带洞洞的拖鞋」最后提交的是 "Slippers with holes..."（复数），
        #   说明上游某条分支没走后处理，规则写了却不生效 ✗
        #   放在真正提交前这一行，无论上游几条路径，都一定被清一遍 ✓
        #
        # 为什么在 print 之前：
        #   打出来的日志就是**真正送进模型的那串字**，
        #   否则日志和实际不一致，下次排查又会被误导。
        # ══════════════════════════════════════════════════════════
        try:
            from .describer import (_ensure_clean_background, ensure_view_clause,
                                    fit_clip_budget, fit_negative_budget, _strip_negations)
            from .prompt_enhance import requests_multiple_subjects
            prompt = visual_reference_prompt(prompt)
            _before = prompt
            if not reference_image:
                prompt = _strip_negations(prompt, force_single=not requests_multiple_subjects(prompt))
            if prompt != _before:
                print(f"[prompt] 🧹 否定词/单物体兜底: {_before[:80]} → {prompt[:80]}")
            # 补干净背景（必须在 _strip_negations 之后：它会把 "no shadow" 删掉）。
            # 参考图的灰底+投影是 2mini 重建出"底部地毯"的根因，见 docs/MODEL-BENCH.md。
            _bg_before = prompt
            if not reference_image:
                prompt = _ensure_clean_background(prompt)
            if prompt != _bg_before:
                print(f"[prompt] 🧼 补干净背景: +{len(prompt) - len(_bg_before)} 字符")
            # ★ 2026-12-09：压进 CLIP 77 token。超长时 CLIP 从**尾部**截断，
            #   而"纯白背景/无阴影"恰好写在尾部 → 模型拿不到白底要求。
            # ★ 2026-12-10：图生 3D 需要"看得出厚度"的斜视参考。正面平视只能挤出半片，
            #   实测齿轮变半圆饼、台灯变半开圆筒（潜水艇侧视就没问题）。
            if not reference_image:
                prompt = ensure_view_clause(prompt)
            _fit_before = prompt
            prompt = fit_clip_budget(prompt)
            if prompt != _fit_before:
                print(f"[prompt] ✂️ 压进 CLIP 预算: {len(_fit_before)} → {len(prompt)} 字符")
        except Exception as _e:
            print(f"[prompt] ⚠️ 兜底清理异常（忽略）: {_e!r}")

        print(f"[prompt] 实际提交给模型({len(prompt)}字符): {prompt[:300]}")

        # 负向提示词回退
        if not negative:
            negative = self.config.get("stages", {}).get("image", {}).get("default_negative", "")
        try:
            from .describer import fit_negative_budget as _fit_neg
            negative = _fit_neg(negative)
        except Exception:
            pass

        # 解析分辨率
        res_map = self.get_resolutions()
        if resolution in res_map:
            width, height = res_map[resolution]
        else:
            import re
            match = re.fullmatch(r"\s*(\d{2,4})\s*[x×X]\s*(\d{2,4})\s*", str(resolution or ""))
            if match:
                width, height = map(int, match.groups())
                if not (64 <= width <= 4096 and 64 <= height <= 4096 and width % 8 == 0 and height % 8 == 0):
                    raise ValueError("图片宽高须在 64–4096 之间且为 8 的倍数")
            else:
                width, height = 1024, 1024

        chosen = (width, height)
        width, height = _limit_image_dimensions(width, height, self.config)
        if (width, height) != chosen:
            self._log(f"🎨 已按低资源方案限制图片尺寸：{chosen[0]}×{chosen[1]} → {width}×{height}。")

        # ── 参考图分支（2026-09-23 新增）──────────────────────────────
        # 有参考图时**必须**用 Qwen-Image-2.1 的参考图工作流：纯文字生图对 IP 角色只能猜 ✗
        # （实测 Z-Image 6B / FLUX.2 Klein 9B 都出"标准卡通棕熊"而不是熊大）。
        # 这一步要把图上传到 ComfyUI 的 input 目录，LoadImage 才找得到。
        ref_name = ""
        if direct_edit:
            ref_name = str(Path(reference_image).resolve())
        elif reference_image and sdxl_edit:
            ref_name = self._upload_image(reference_image, "image", model_cfg)
        elif reference_image:
            if not img_models.get("qwen21_ref"):
                raise RuntimeError("config.json 里缺 models.image.qwen21_ref（参考图生图配置）")
            model_cfg = img_models["qwen21_ref"]
            model_key = "qwen21_ref"
            steps = int(model_cfg.get("steps", 20))          # 参考图分支不套质量倍率（会掉步数）
            ref_name = self._upload_image(reference_image, "image", model_cfg)
            self._log(f"🖼 参考图已上传 ComfyUI: {ref_name} → Qwen-Image-2.1 参考图工作流")

        # 质量 → 步数 / guidance
        step_mult = {"快速": 0.5, "标准": 1.0, "高质量": 1.5, "极致": 2.0}
        base_steps = model_cfg.get("steps", 20)
        steps = int(base_steps * step_mult.get(quality_name, 1.0))
        if steps_override and steps_override > 0:
            steps = int(steps_override)
        if reference_image and not direct_edit and not sdxl_edit:
            steps = int(model_cfg.get("steps", 20))       # 参考图分支固定用模型自带步数

        quality_guidance = {"快速": 3.0, "标准": 3.5, "高质量": 3.5, "极致": 4.0}
        guidance = float(guidance_override) if guidance_override is not None else quality_guidance.get(quality_name, 3.5)
        if not 0 <= guidance <= 30:
            raise ValueError('guidance 必须在 0 到 30 之间')

        # ★ 2026-12-04（笔记本 #25 实测）：上面这套 3.0–4.0 的档位是给 FLUX 一类调的，
        #   而且以前只写进 `params["guidance"]`，direct 后端里被插件默认值盖住 ——
        #   sd15 的"快速/标准"实际都是 CFG 7.5，档位形同虚设。
        #   现在：**模型自己声明档位表才生效**（plugins/image/sd15.yaml → defaults.guidance_tiers），
        #   声明了就用它并显式写 `guidance_scale`（direct 里优先级最高）；
        #   没声明就维持插件默认 —— z_image 固定 1.0 这类不能被档位改掉。
        tier_guidance = None
        try:
            from .plugins.spec import resolve as _resolve_plugin
            _plugin = _resolve_plugin('image', model_key)
            _tiers: dict = {}
            if _plugin is not None:
                _tiers.update((_plugin.params() or {}).get('guidance_tiers') or {})
            _tiers.update(model_cfg.get('guidance_tiers') or {})
            if quality_name in _tiers:
                tier_guidance = float(_tiers[quality_name])
                if not 0 <= tier_guidance <= 30:
                    raise ValueError('guidance 必须在 0 到 30 之间')
        except ValueError:
            raise
        except Exception:
            tier_guidance = None

        # 缓存
        cache_dir = Path(self.config["paths"]["output"]) / ".cache" / "images"
        cache_dir.mkdir(parents=True, exist_ok=True)

        results = []
        for i in range(count):
            if progress_cb:
                progress_cb(f"生成第 {i+1}/{count} 张...")

            img_seed = seed + i if seed > 0 else -1
            self._log(f"🎨 生成图片 {i+1}/{count}: {model_key} {width}x{height} {steps}步")

            # 缓存命中
            cache_key = None
            if img_seed > 0 and not skip_cache and not reference_image:
                from .plugins.spec import resolve as resolve_plugin
                plugin = resolve_plugin('image', model_key)
                cache_backend = self.backend_mode
                if cache_backend == 'hybrid':
                    cache_backend = getattr(self.comfy.pick('image', model_cfg), 'name', 'unknown')
                cache_key = hashlib.md5(json.dumps({
                    "schema": 3, "model_config": model_cfg,
                    "plugin_defaults": plugin.params() if plugin else {},
                    "backend_mode": cache_backend, "guidance_override": guidance_override,
                    "prompt": prompt, "negative": negative,
                    "model": model_key, "resolution": f"{width}x{height}",
                    "quality": quality_name, "steps": steps, "seed": img_seed,
                    "teacache_thresh": model_cfg.get("teacache_thresh", 0),
                    "teacache_enabled": model_cfg.get("teacache", False),
                }, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()
                cached = cache_dir / f"{cache_key}.png"
                cache_metadata = cache_dir / f"{cache_key}.json"
                if cached.exists() and cache_metadata.is_file():
                    try:
                        actual_metadata = json.loads(cache_metadata.read_text(encoding='utf-8'))
                        if not isinstance(actual_metadata, dict):
                            raise ValueError('invalid cache metadata')
                    except (OSError, ValueError):
                        actual_metadata = None
                else:
                    actual_metadata = None
                if actual_metadata is not None:
                    self.state.image_paths.append(str(cached))
                    self._log(f"⚡ 命中缓存: {cached.name}")
                    results.append(StageResult(True, str(cached), metadata={
                        "seed": img_seed, "cached": True,
                        # ★ 2026-10-15：把真实参数带回去。UI 那句「（qwen21_ref 8步 turbo）」
                        #   原来是**写死的字面量**，和实际用的模型/步数/分辨率毫无关系
                        #   （实测：显示 8 步，而 qwen21_ref 配置是 20 步、且预览只跑 512）。
                        #   用户拿这个判断"到底细不细"，编的数字等于骗人。
                        "model": model_key, "steps": steps,
                        "resolution": f"{width}x{height}", "quality": quality_name,
                        **actual_metadata,
                    }))
                    continue

            params = {
                "model_config": model_cfg,
                "model_key": model_key,
                "progress_cb": progress_cb,
                "prompt": prompt,
                "negative_prompt": negative,
                "width": width,
                "height": height,
                "steps": steps,
                "seed": img_seed,
                "guidance": guidance,
            }
            if guidance_override is not None:
                # An explicit user/API choice takes precedence over the quality tier.
                params["guidance"] = guidance
                params["guidance_scale"] = guidance
            elif tier_guidance is not None:
                params["guidance"] = tier_guidance
                params["guidance_scale"] = tier_guidance
            if ref_name:
                if sdxl_edit:
                    params["init_image"] = ref_name
                    raw_denoise = ((self.config.get("stages") or {}).get("image") or {}).get("reference_fallback_denoise", 0.8)
                    try:
                        params["denoise"] = max(0.1, min(1.0, float(raw_denoise)))
                    except (TypeError, ValueError):
                        params["denoise"] = 0.8
                else:
                    params["reference_image"] = ref_name
                    params["resolution_px"] = max(width, height)   # 2.1 的 TextEncodeQwenImage21 要 INT

            # GPU 降温检查（每张生成前查一次）
            self._wait_gpu_cool()

            try:
                workflow_data = self.comfy.build_workflow("image", params)
                prompt_id = self.comfy.submit_workflow(workflow_data, stage="image")
                self._log(f"任务已提交: {prompt_id[:8]}...")

                # 等待完成（带温度看门狗）
                result = self.comfy.wait_for_completion(
                    prompt_id, timeout=600, progress_callback=progress_cb, thermal_guard=True)
                outputs = result.get("outputs", {})

                image_url = self.comfy.get_result_image(outputs, stage="image")
                if image_url:
                    output_path = Path(self.config["paths"]["output"]) / "images" / f"img_{int(time.time())}_{i}.png"
                    resp = requests.get(image_url, timeout=60)
                    if resp.status_code == 200:
                        with open(output_path, "wb") as f:
                            f.write(resp.content)
                        actual_metadata = dict(result.get('metadata') or {'backend': 'unknown'})
                        if not reference_image:
                            from .white_background import composite_white
                            white_ok, white_note = composite_white(str(output_path))
                            actual_metadata.update(white_background=white_ok, white_background_note=white_note)
                            self._log(white_note)
                        if cache_key:
                            try:
                                shutil.copy2(output_path, cache_dir / f"{cache_key}.png")
                                (cache_dir / f"{cache_key}.json").write_text(json.dumps(actual_metadata, ensure_ascii=False), encoding='utf-8')
                            except Exception:
                                pass
                        self.state.image_paths.append(str(output_path))
                        self._log(f"✅ 图片已保存: {output_path}")
                        results.append(StageResult(True, str(output_path), metadata={
                            "seed": img_seed,
                            # ★ 2026-10-15：同上面缓存分支 —— 把真实参数带回去给 UI 显示
                            "model": model_key, "steps": steps,
                            "resolution": f"{width}x{height}", "quality": quality_name,
                            **actual_metadata,
                            "edit_mode": "sdxl_img2img" if sdxl_edit else "",
                            "edit_denoise": params.get("denoise") if sdxl_edit else None,
                        }))
                    else:
                        results.append(StageResult(False, error="下载图片失败"))
                else:
                    # 2026-11-28：把 ComfyUI 那边的具体原因带出来（掉线/任务丢失/参数错），原先一律「未返回图片」
                    _detail = str((result or {}).get("error") or "").strip()
                    results.append(StageResult(False, error=_friendly(_detail) if _detail
                                                   else "ComfyUI 未返回图片（可能被别的任务挤掉了，重试一次）"))
            except Exception as e:
                self._log(f"❌ 图片生成失败: {e}")
                results.append(StageResult(False, error=_friendly(e)))

        return results
    
    def select_image(self, idx: int) -> str:
        """选择图片"""
        if 0 <= idx < len(self.state.image_paths):
            path = self.state.image_paths[idx]
            self.state.selected_image_path = path
            self._log(f"选中图片 #{idx}: {path}")
            return path
        return ""

    # ─── 高清重绘（2026-08-12：低精度候选 → 选中后 img2img 提精度）───

    def enhance_image(self, image_path: str, prompt: str, model_key: str = "flux",
                      quality_name: str = "标准", resolution: str = "1024×1024",
                      negative: str = "", seed: int = -1, denoise: float = 0.5,
                      progress_cb: Callable = None, steps_override: int = 0,
                      width_override: int = 0, height_override: int = 0,
                      force_hd: bool = False) -> str:
        """img2img 高清重绘：把候选低精度图提升到目标分辨率/质量
        返回新图路径，失败返回空字符串
        steps_override（2026-08-14）：>0 时覆盖质量档位步数，让步数滑块对高清重绘也生效
        """
        from .stages.base import StageResult  # noqa
        import shutil

        # ★ 2026-12-05 用户明确要求：低显存/低内存设备**默认不做高清重绘**。
        #   实测（RTX 3060 Laptop 6GB / 15.8GB）：1024×1024、37 步、denoise 0.5 会把
        #   虚拟内存打到 30.1/30.4 GB，一步 47 秒，整体近 2 小时，用户看到的是"假死"。
        decision = hd_redraw_policy(self.config)
        if decision != "on" and not force_hd:
            self._log(f"⏭️ 跳过高清重绘（{decision}）：直接用已选候选图建模")
            return ""

        _release_chat_gpu()          # 重绘也要显存：先停 Strata，否则 img2img 会 OOM 出白图
        # FLUX 中文漂移修复
        prompt = self._ensure_english(prompt)
        try:
            # 1. 解析分辨率
            res_map = self.get_resolutions()
            if resolution in res_map:
                width, height = res_map[resolution]
            else:
                width, height = 1024, 1024
            if width_override > 0 and height_override > 0:
                # ROI 修复要保留裁剪区域的长宽比；只放大、不拉成正方形。
                width = max(64, int(round(width_override / 8) * 8))
                height = max(64, int(round(height_override / 8) * 8))

            # 2. 模型配置
            img_models = self.config.get("models", {}).get("image", {})
            model_cfg = img_models.get(model_key, list(img_models.values())[0] if img_models else {})

            # 3. 质量 → 步数
            step_mult = {"快速": 0.5, "标准": 1.0, "高质量": 1.5, "极致": 2.0}
            base_steps = model_cfg.get("steps", 20)
            steps = int(base_steps * step_mult.get(quality_name, 1.0))
            steps = max(steps, 8)
            # 步数手动覆盖（UI 步数滑块）
            if steps_override and steps_override > 0:
                steps = max(int(steps_override), 8)

            # 4. 候选图复制到 ComfyUI input 目录（LoadImage 只认 input 下的文件名）
            if not image_path or not Path(image_path).exists():
                self._log("❌ 高清重绘：候选图不存在")
                return ""
            input_dir = Path(self.config["paths"]["comfyui"]) / "input"
            input_dir.mkdir(parents=True, exist_ok=True)
            in_name = f"hd_src_{int(time.time())}.png"
            shutil.copy2(image_path, input_dir / in_name)

            # 5. 构建 img2img 工作流
            img_seed = seed if seed > 0 else -1
            params = {
                "model_config": model_cfg,
                "model_key": model_key,
                "prompt": prompt,
                "negative_prompt": negative,
                "width": width,
                "height": height,
                "steps": steps,
                "seed": img_seed,
                "init_image": in_name,
                "denoise": denoise,
            }
            self._log(f"🔍 高清重绘: {width}x{height} {steps}步 denoise={denoise}")
            # [patch 2026-08-18] 重绘前等 GPU 降温（83°C 墙）
            self._wait_gpu_cool()
            workflow_data = self.comfy.build_workflow("image", params)

            # 6. 提交 + 等待 + 下载
            prompt_id = self.comfy.submit_workflow(workflow_data)
            self._log(f"高清任务已提交: {prompt_id[:8]}...")
            # 出图等待时长可配（stages.image.timeout_s，默认 600）。
            # 实测：ComfyUI 刚重启、Flux2+编码器冷加载时，一张 1024² 会超过 600s 被判超时。
            _ti = 600
            try:
                _ti = int(((self.config.get("stages") or {}).get("image") or {})
                          .get("timeout_s") or 600)
            except Exception:
                pass
            result = self.comfy.wait_for_completion(prompt_id, timeout=_ti, progress_callback=progress_cb, thermal_guard=True)
            outputs = result.get("outputs", {})

            image_url = self.comfy.get_result_image(outputs)
            if image_url:
                output_path = Path(self.config["paths"]["output"]) / "images" / f"hd_{int(time.time())}.png"
                resp = requests.get(image_url, timeout=60)
                if resp.status_code == 200:
                    with open(output_path, "wb") as f:
                        f.write(resp.content)
                    self._log(f"✅ 高清图已保存: {output_path}")
                    # OOM 时 ComfyUI 可能返回一张几乎纯色的图（实测 15:14 那张米白方块），
                    # 它会被当成"重绘成功"喂给 Hunyuan → 建出一块平板。纯色一律按失败处理。
                    try:
                        from PIL import Image
                        import numpy as np
                        arr = np.asarray(Image.open(output_path).convert("RGB"), dtype=np.float32)
                        std = float(arr.std())
                        if std < 6.0:
                            self._log(f"⚠️ 高清图几乎是纯色（std={std:.1f}），按失败处理")
                            output_path.unlink(missing_ok=True)
                            return ""
                    except Exception:
                        pass
                    return str(output_path)
                else:
                    self._log("❌ 高清图下载失败")
                    return ""
            else:
                self._log("❌ ComfyUI 未返回高清图")
                return ""
        except Exception as e:
            self._log(f"❌ 高清重绘失败: {e}")
            return ""

    # ─── 定向修改·局部重绘（2026-08-12：涂抹勾画 + inpaint）───

    def inpaint_image(self, image_path: str, mask_path: str, prompt: str,
                      model_key: str = "flux", quality_name: str = "标准",
                      resolution: str = "1024×1024", negative: str = "",
                      seed: int = -1, denoise: float = 1.0,
                      progress_cb: Callable = None) -> str:
        """局部重绘：mask 白色区域按 prompt 重绘，其余保持
        返回新图路径，失败返回空字符串
        """
        import shutil
        # FLUX 中文漂移修复
        prompt = self._ensure_english(prompt)
        try:
            res_map = self.get_resolutions()
            if resolution in res_map:
                width, height = res_map[resolution]
            else:
                width, height = 1024, 1024

            img_models = self.config.get("models", {}).get("image", {})
            model_cfg = img_models.get(model_key, list(img_models.values())[0] if img_models else {})

            step_mult = {"快速": 0.5, "标准": 1.0, "高质量": 1.5, "极致": 2.0}
            base_steps = model_cfg.get("steps", 20)
            steps = int(base_steps * step_mult.get(quality_name, 1.0))
            steps = max(steps, 8)

            if not image_path or not Path(image_path).exists() or not mask_path or not Path(mask_path).exists():
                self._log("❌ 定向修改：原图或遮罩不存在")
                return ""
            input_dir = Path(self.config["paths"]["comfyui"]) / "input"
            input_dir.mkdir(parents=True, exist_ok=True)
            ts = int(time.time())
            in_img = f"ip_src_{ts}.png"
            in_mask = f"ip_mask_{ts}.png"
            shutil.copy2(image_path, input_dir / in_img)
            shutil.copy2(mask_path, input_dir / in_mask)

            img_seed = seed if seed > 0 else -1
            params = {
                "model_config": model_cfg,
                "model_key": model_key,
                "prompt": prompt,
                "negative_prompt": negative,
                "width": width,
                "height": height,
                "steps": steps,
                "seed": img_seed,
                "init_image": in_img,
                "mask_file": in_mask,
                "denoise": denoise,
            }
            self._log(f"🛠 局部重绘: {width}x{height} {steps}步 mask={in_mask}")
            # [patch 2026-08-18] 局部重绘前等 GPU 降温（83°C 墙）
            self._wait_gpu_cool()
            workflow_data = self.comfy.build_workflow("image", params)

            prompt_id = self.comfy.submit_workflow(workflow_data)
            self._log(f"局部重绘已提交: {prompt_id[:8]}...")
            # 出图等待时长可配（stages.image.timeout_s，默认 600）。
            # 实测：ComfyUI 刚重启、Flux2+编码器冷加载时，一张 1024² 会超过 600s 被判超时。
            _ti = 600
            try:
                _ti = int(((self.config.get("stages") or {}).get("image") or {})
                          .get("timeout_s") or 600)
            except Exception:
                pass
            result = self.comfy.wait_for_completion(prompt_id, timeout=_ti, progress_callback=progress_cb, thermal_guard=True)
            outputs = result.get("outputs", {})
            image_url = self.comfy.get_result_image(outputs)
            if image_url:
                output_path = Path(self.config["paths"]["output"]) / "images" / f"edit_{ts}.png"
                resp = requests.get(image_url, timeout=60)
                if resp.status_code == 200:
                    with open(output_path, "wb") as f:
                        f.write(resp.content)
                    self._log(f"✅ 修改结果已保存: {output_path}")
                    return str(output_path)
                else:
                    self._log("❌ 修改结果下载失败")
                    return ""
            else:
                self._log("❌ ComfyUI 未返回修改结果")
                return ""
        except Exception as e:
            self._log(f"❌ 定向修改失败: {e}")
            return ""
    
    # ─── 视频生成 ─────────────────────────────────────────
    
    def generate_video(self, model_key: str = "h3", quality_name: str = "标准",
                       prompt: str = "", resolution=None) -> object:
        """从选中图片生成视频（prompt/resolution 可选覆盖）。"""
        from .stages.base import StageResult
        _release_chat_gpu()
        
        input_image = self.state.selected_image_path
        if not input_image or not Path(input_image).exists():
            return StageResult(False, error="未选择图片或图片不存在")
        
        # 获取模型配置
        vid_models = self.config.get("models", {}).get("video", {})
        model_cfg = dict(vid_models.get(model_key, list(vid_models.values())[0] if vid_models else {}))
        if resolution:
            model_cfg["resolution"] = list(resolution)
        
        self._log(f"🎬 视频生成: {model_key}")
        
        # 释放 VRAM（视频生成需要大量显存）
        self._free_vram()
        
        # [patch 2026-08-18] 视频生成前紧急冗余（90°C 才等；渐进降频由 thermal_governor 负责）
        self._wait_gpu_cool()
        
        # 上传图片到 ComfyUI（video 阶段 → 8189 实例/GPU1）
        try:
            uploaded_name = self._upload_image(input_image, "video", model_cfg)
        except Exception as e:
            return StageResult(False, error=f"上传图片失败: {e}")
        
        params = {
            "model_config": model_cfg,
            "model_key": model_key,
            "input_image": uploaded_name,
            "image_path": str(input_image),
            "prompt": prompt or getattr(self.state, "base_prompt", "") or getattr(self.state, "user_prompt", "") or "",
            "seed": -1,
        }
        # 精度档接线（2026-08-14 调研：6-8 步最优，turbo 强度官方调教点 1.0）
        vid_quality = {
            "快速": {"steps": 4, "turbo": True},       # turbo 4 步，2x 快，草稿
            "标准": {"steps": 6, "turbo": True},       # turbo 6 步，官方 6-8 步甜点
            "高质量": {"steps": 8, "turbo": False},    # 8 步无 turbo，画质优先
            "极致": {"steps": 10, "turbo": False},     # 10 步，极限画质
        }
        q = vid_quality.get(quality_name, {"steps": 6, "turbo": True})
        params["steps"] = q["steps"]
        params["turbo_enabled"] = q["turbo"]
        self._log(f"🎬 视频精度档: {quality_name} → {q['steps']}步 turbo={q['turbo']}")
        
        try:
            workflow_data = self.comfy.build_workflow("video", params)
            prompt_id = self.comfy.submit_workflow(workflow_data, stage="video")
            self._log(f"视频任务已提交: {prompt_id[:8]}...")
            
            result = self.comfy.wait_for_completion(prompt_id, timeout=1800, thermal_guard=True)
            outputs = result.get("outputs", {})
            
            video_url = self.comfy.get_result_video(outputs, stage="video")
            if video_url:
                output_path = Path(self.config["paths"]["output"]) / "videos" / f"vid_{int(time.time())}.mp4"
                resp = requests.get(video_url, timeout=120)
                if resp.status_code == 200:
                    with open(output_path, "wb") as f:
                        f.write(resp.content)
                    self.state.current_video_path = str(output_path)
                    self.state.steps_done.append("video")
                    self._log(f"✅ 视频已保存: {output_path}")
                    return StageResult(True, str(output_path))
            
            _vd = str((result or {}).get("error") or "").strip()
            return StageResult(False, error=_friendly(_vd) if _vd
                               else "ComfyUI 未返回视频（重试一次；仍失败看 ComfyUI 日志）")
            
        except Exception as e:
            self._log(f"❌ 视频生成失败: {e}")
            return StageResult(False, error=str(e))
    
    # ─── 3D 产物质量闸 ────────────────────────────────────

    def _drop_debris(self, path: str, min_faces: int = 200,
                     min_ratio: float = 0.002) -> dict:
        """把"碎屑级"连通块从 3D 产物里删掉，写回原路径（2026-11-26）。

        为什么单独做一步：Direct3D-V3 / 部分 voxel 输出的典型形态是
        「1 个大块 + 上千个 <100 面碎壳」（实测 1290 块里 1275 块是碎壳，合计 0.86% 面）。
        `_mesh_parts` 只数块数 → 会把它当碎块云拒掉；切片器里这些碎壳会变成一堆浮尘。

        只删同时满足「面数 < 绝对下限」和「占比 < min_ratio」的块 ——
        机翼下浮筒、眼镜腿这类**有意义的分离件**面数够多，能留下。

        返回 {"removed": bool, "removed_parts": int, "removed_faces": int,
              "kept_parts": int, "faces": int}
        """
        import numpy as np
        import trimesh
        out = {"removed": False, "removed_parts": 0, "removed_faces": 0,
               "kept_parts": 0, "faces": 0}
        m = trimesh.load(path, force="mesh")
        total = len(m.faces)
        out["faces"] = total
        if total == 0:
            return out
        comps = trimesh.graph.connected_components(m.face_adjacency, min_len=1)
        out["kept_parts"] = len(comps)
        if len(comps) <= 1:
            return out

        floor = max(int(min_faces), int(total * float(min_ratio)))
        keep = [c for c in comps if len(c) >= floor]
        drop = [c for c in comps if len(c) < floor]
        if not keep or not drop:
            return out

        keep_idx = np.concatenate(keep) if len(keep) > 1 else keep[0]
        m.update_faces(np.isin(np.arange(total), keep_idx))
        m.remove_unreferenced_vertices()
        m.export(path)
        out.update({"removed": True, "removed_parts": len(drop),
                    "removed_faces": int(sum(len(c) for c in drop)),
                    "kept_parts": len(keep), "faces": int(len(m.faces))})
        return out

    def _mesh_parts(self, path: str) -> tuple:
        """(连通块数, 面数)；读不动返回 (-1, -1)"""
        try:
            import trimesh
            m = trimesh.load(path, force="mesh")
            return len(m.split(only_watertight=False)), len(m.faces)
        except Exception:
            return -1, -1

    def _mesh_is_flat_slab(self, path: str) -> tuple:
        """是不是"物体 + 一大片背景板"？

        2026-09-23 实测：Hunyuan ShapeGen 设成不去背景时，产物 = 小熊形体 + 一片碎片板，
        而且板与熊连成一个连通块 → 只数连通块的闸门被骗过（1 块 / 4 万面，看着"通过"）。
        这里补一条几何判定：包围盒最薄的那一边远小于最长边 → 判为夹带了背景板。

        ★ 2026-10-17 收紧：原判据 `最薄 < 5% 最长` 会**漏判**。
          实测菠萝兜底产物 extents=[0.24, 1.33, 1.99]：
            最薄 0.24 / 最长 1.99 = 12% → 大于 5% → 判"不薄"→ 通过 ✗
          但它肉眼就是"一块带碎片的板"：物体本身有厚度(0.24)，
          背后贴的碎片板把包围盒撑成了 8:1，于是躲过了 5% 的线。

        ★★ 我试过两条"更聪明"的几何判据，**都被实测数据否掉了**，别再走回头路：
            ① 顶点在最薄轴上的集中度（认为板 = 顶点挤在一薄层）
               实测：菠萝最薄2%层 2.5% 顶点，钢铁侠 1.0% —— 差别太小，
                     设任何阈值都会把正常模型一起拦下 ✗
            ② 体积填充率（认为板 = 填充率低）
               实测：菠萝 54.3%、钢铁侠 13.4%、拖鞋 6.0% —— 方向**完全相反**，
                     菠萝反而最"实心" ✗
           结论：一个"贴着碎片的薄板"在**包围盒/体积/顶点分布**上都可能
                 长得像正常模型。纯几何判据区分不了。
                 目前只保留确定有效的 5% 极端薄片判据。
                 更好的办法是看**渲染轮廓**或让用户在预览图上确认，
                 那需要视觉模型/人工，不在这个函数的能力范围内。
        """
        try:
            import trimesh
            m = trimesh.load(path, force="mesh")
            ext = sorted(float(x) for x in m.extents)
            if not ext or ext[-1] <= 0:
                return False, "无法量尺寸"
            ratio = ext[-1] / max(ext[0], 1e-9)
            flat = ext[0] < 0.05 * ext[-1] and len(m.faces) > 5000
            return flat, f"包围盒 {[round(x, 1) for x in ext]} 最长/最薄={ratio:.0f}"
        except Exception:
            return False, "无法判定"

    def _finalize_3d(self, output_path: str, model_key: str, quality_name: str,
                     input_image: str, fallback_tried: bool,
                     max_facenum: int = 0, octree_override: int = 0) -> object:
        """3D 产物出厂前的质量闸 + 自动兜底。

        实测（2026-09-23）：TripoSplat 采样参数不对时，8 组产物全是 2000~15500 个连通块的
        "碎块云"、无一水密——渲染出来是漂浮碎块而非模型，但流程会一路当成成功（随后
        mesh_optimizer 把它糊成一个石头状块体，用户看到的就是"建模有大问题"）。
        闸门：碎块云不许出厂，自动改用 HunyuanD3D 2.1（VoxelToMesh surface-net 出水密单体）
        重建一次，两个里挑连通块少的那个。
        """
        from .stages.base import StageResult

        # ★ 2026-11-13：先试着把 2mini 重建出来的"底部背景板"切掉，再做质量闸。
        #   参考图是产品摄影风格（灰底 + 地面阴影）时，2mini 会把背景和阴影
        #   一起重建成几何，模型底下多一块带纹理的平板。实测四件艺术品全中
        #   （见 outputs/art/art_inputs.png）。
        #   切法是纯几何判断：最底层三角形占比 > 12% 视为"盘子"，沿转折处切。
        #   切完再判质量，能救回一批本来会被判碎块云的产物。
        try:
            from tools.trim_base import trim as _trim_base
            import tempfile as _tf
            _tmp = _tf.NamedTemporaryFile(suffix=".glb", delete=False).name
            _info = _trim_base(output_path, _tmp, dry=False)
            trimmed = _info.get("cut_z") is not None
            small_fragments = (1 < _info.get("components_in", 0) <= 200
                               and _info.get("faces_out", 0) < _info.get("faces_in", 0)
                               and _info.get("removed_pct", 0) <= 5)
            if (trimmed or small_fragments) and _info.get("faces_out", 0) > 100:
                import shutil as _sh
                _sh.move(_tmp, output_path)
                self._log(f"🧹 已清理底部背景板或孤立碎片: 面数 {_info['faces_in']:,} → "
                          f"{_info['faces_out']:,}（小 -{_info['removed_pct']}%）")
            else:
                Path(_tmp).unlink(missing_ok=True)
        except Exception as _e:
            self._log(f"[trim] 跳过（{type(_e).__name__}: {_e}）")

        # ★ 2026-12-04（用户）：建模后自动切底座 + 回正 + 落地。
        #   trim_base 只数"最底层三角形占比"，平板三角形稀疏时会漏；这里再按
        #   **水平截面面积随高度骤降**判一次（平板宽而薄 → 截面远大于中上部）。
        #   回正只看"最大朝下平面"，没有明确底面就只做居中落地，不强扭。
        try:
            from .mesh_pose import normalize_file as _normalize_pose
            _pose = _normalize_pose(output_path)
            if _pose.get("cut_z") is not None or _pose.get("leveled"):
                self._log("🧭 摆放归一化: " + "；".join(_pose.get("log") or []))
            else:
                self._log("🧭 摆放归一化: "
                          + "；".join(_pose.get("log") or ["未切底座、未回正"]))
        except Exception as _e:
            self._log(f"[pose] 跳过（{type(_e).__name__}: {_e}）")

        # ★ 2026-12-09：高 octree 产物会散成多个壳体（细连接被解析断），
        #   以前只在导 STL 时才修 —— GLB/预览是散的。这里先并块+补洞，
        #   让它出厂就是"一个水密实体"。实测 384 的 8 块（其中 7 块 <700 面）
        #   合并后 736,690 面、水密，pymeshfix 耗时 8.9 s。
        try:
            _heal = _heal_fragments(output_path)
            if _heal.get("changed"):
                self._log(
                    f"🧩 碎块合并+补洞: {_heal['components_in']} 块 → {_heal['kept']} 块，"
                    f"{_heal['faces_in']:,} → {_heal['faces_out']:,} 面，"
                    f"水密={'是' if _heal['watertight'] else '否'}")
        except Exception as _e:
            self._log(f"[heal] 跳过（{type(_e).__name__}: {_e}）")

        parts, faces = self._mesh_parts(output_path)
        flat, flat_msg = self._mesh_is_flat_slab(output_path)
        bad = parts < 0 or parts > 200 or faces < 100 or flat
        why = f"{parts} 个连通块 / {faces} 面"
        if flat:
            why += f" / 疑似夹带背景板（{flat_msg}）"
        # ★ 2026-11-26 小壳过滤：碎块云先去掉碎屑再判，别一上来就判死。
        #   实测 Direct3D-V3 / 部分 voxel 输出是"1 个大块 + 上千个 <100 面碎壳"
        #   （1275 块只占 0.86% 面）—— 直接按连通块数判会把它当碎块云拒掉，
        #   而它其实是可用的单体。这里只删"细碎"，不动有意义的分离件。
        if bad and parts and parts > 1 and not flat:
            try:
                fixed = self._drop_debris(output_path)
                if fixed and fixed.get("removed"):
                    parts2, faces2 = self._mesh_parts(output_path)
                    self._log(f"🧹 小壳过滤: 连通块 {parts} → {parts2}"
                              f"（清理 {fixed['removed_parts']} 块 / {fixed['removed_faces']} 面），"
                              f"面数 {faces:,} → {faces2:,}")
                    parts, faces = parts2, faces2
                    flat, flat_msg = self._mesh_is_flat_slab(output_path)
                    bad = parts < 0 or parts > 200 or faces < 100 or flat
                    why = f"{parts} 个连通块 / {faces} 面"
                    if flat:
                        why += f" / 疑似夹带背景板（{flat_msg}）"
            except Exception as _e:
                self._log(f"🧹 小壳过滤跳过（{type(_e).__name__}: {_e}）")
        self._log(f"🧊 3D 质量闸: {why} {'→ 不合格' if bad else '→ 通过'}")
        if not bad:
            return StageResult(True, output_path)
        if fallback_tried:
            return StageResult(False, error=f"3D 网格质量检查未通过：{why}")

        self._log(f"⚠️ 重建结果是碎块云（{parts} 块），自动改用 Hunyuan3D 2.1 重新生成…")
        retry = self.generate_3d(model_key="hunyuan21", quality_name=quality_name,
                                 image_path=input_image, _fallback_tried=True,
                                 # ★ 2026-10-18：重试必须继承精度参数，
                                 #   否则第一次按 4 万面出、重试又变回 20 万面，
                                 #   前后不一致（实测 C 档就是这样：设了 4 万，出来 20 万）
                                 max_facenum=max_facenum, octree_override=octree_override)
        if retry and getattr(retry, "success", False) and getattr(retry, "output_path", ""):
            rp, rf = self._mesh_parts(retry.output_path)
            rflat, _ = self._mesh_is_flat_slab(retry.output_path)
            rbad = rp < 0 or rp > 200 or rf < 100 or rflat
            self._log(f"🧊 兜底结果: {rp} 个连通块 / {rf} 面"
                      f"{'（夹带背景板）' if rflat else ''}")
            # 取舍不能只比连通块数：原产物可能是"1 块但夹带背景板"（板与物体连成一体），
            # 兜底也是 1 块 → 一比就误留坏的、把好的丢了（我第一版就踩了这个）。
            # 仅采用合格兜底；两个都不合格时停止，不能拿较少碎片冒充成功。
            adopt = not rbad
            if adopt:
                self.state.current_glb_path = retry.output_path
                self._log(f"✅ 采用兜底模型（原 {parts} 块{'/夹带背景板' if flat else ''} "
                          f"→ 兜底 {rp} 块{'' if not rflat else '/夹带背景板'}）: {retry.output_path}")
                return StageResult(True, retry.output_path)
            self._log(f"⚠️ 兜底网格仍不合格（{rp} 块），停止导出")
        else:
            self._log("⚠️ 兜底重建失败，停止导出")
        return StageResult(False, error=f"3D 网格质量检查未通过，重试也未修复：{why}")

    # ─── 3D 生成 ─────────────────────────────────────────
    
    def _generate_3d_cloud(self, image_path: str, model_key: str, mc: dict,
                           StageResult):
        """云端建模。失败返回 success=False，不抛。"""
        from backend import cloud as _cloud
        import time as _t
        _opt = mc.get("cloud")
        overlay = _opt if isinstance(_opt, dict) else {}
        _cc = dict((self.config.get("cloud") or {}).get("mesh") or {})
        _cc.update({k: v for k, v in overlay.items() if k != "size"}) if overlay else None
        t0 = _t.time()
        try:
            dest = Path(self.config.get("paths", {}).get("output", "outputs")) \
                / "3d" / f"cloud_{int(_t.time())}_{model_key}.glb"
            path = _cloud.mesh(image_path, str(dest), cfg=_cc or None)
            self._log(f"☁️ 云端建模完成: {Path(path).name} "
                      f"（{Path(path).stat().st_size / 1024 / 1024:.1f} MB）")
            return StageResult(True, path, duration_s=_t.time() - t0,
                               metadata={"cloud": True, "engine": "cloud"})
        except Exception as exc:
            return StageResult(False, error=f"云端建模失败: {type(exc).__name__}: {exc}",
                               duration_s=_t.time() - t0)

    def generate_3d_multiview(self, views, model_key: str = "hunyuan3d",
                              quality_name: str = "标准", max_facenum: int = 0,
                              octree_override: int = 0, seed: int = -1) -> object:
        """多视图建模：四张真实照片直连 2mv（2026-11-26 实测后接入）。

        ## 为什么走这条路，以及为什么**不做任何预处理**

        实测（同一架飞机，四视图剪影 IoU + 表面距离）：

        | 输入 | 照片参照 IoU | 表面误差中位 |
        |---|---|---|
        | 单图 2.1@512（原产品路径） | 0.4709 | — |
        | **真实照片·白底原图直出** | **0.4872** | **2.29 mm** |
        | 真实照片·预先抠图（alpha 遮罩） | 0.3112 | 6.53 mm |

        原因是链路本身：`LoadImage` 只输出 3 通道 RGB（alpha 走单独 MASK），
        `Multi_Background_Remover` **必然重跑 birefnet**。送透明底/黑底进去，
        等于给 birefnet 一个坏输入 → 抠出来的是坏 mask → 几何歪。
        **所以这里不 rembg、不紧裁、不正交化、不做尺度归一，原图直接上传。**

        另一半实测结论：2mv 自己会归一化尺度（`MVImageProcessorV2.recenter()`
        按 alpha bbox 裁切 → 最大边缩放到 512×0.85 → 居中），外部再做尺度/留白/居中纯属冗余
        （四张图物体大小拉开 2.2 倍，IoU 反而从 0.709 升到 0.744）。
        真正的硬要求只有一条：**四张同仰角、方位严格 90°**。

        Args:
            views: dict {"front","back","left","right"} -> 图片路径，
                   或按上述顺序排列的 4 个路径的 list/tuple。
        """
        from .stages.base import StageResult

        # ── 参数归一 ──
        keys = ("front", "back", "left", "right")
        if isinstance(views, dict):
            vmap = {k: views.get(k) for k in keys}
        else:
            seq = list(views or [])
            vmap = dict(zip(keys, seq))
        missing = [k for k, v in vmap.items() if not v or not Path(v).exists()]
        if missing:
            return StageResult(False, error=f"多视图输入缺图或路径不存在: {missing}")

        # ★ 2026-11-27 实测修：config 里 backend.mode=auto 时 self.comfy 是 HybridBackend
        #   包装器，`_build_multiview_real_workflow` 在它内部的 ComfyUIClient 上
        #   → 原来 hasattr 判断直接判"不支持多视图"，功能等于没接。
        #   这里顺着包装器找真正的 ComfyUI 客户端。
        comfy = self.comfy
        if not hasattr(comfy, "_build_multiview_real_workflow"):
            # HybridBackend 的 ComfyUIClient 是惰性创建的（`_get_comfy()`），
            # 直接读 `_comfy` 会拿到 None → 必须走它自己的 getter。
            getter = getattr(comfy, "_get_comfy", None)
            inner = None
            if callable(getter):
                try:
                    inner = getter()
                except Exception:
                    inner = None
            if inner is None:
                inner = getattr(comfy, "_comfy", None) or getattr(comfy, "comfy", None)
            if inner is not None:
                comfy = inner
        if not hasattr(comfy, "_build_multiview_real_workflow"):
            return StageResult(
                False, error="当前后端不支持多视图（需要 ComfyUI 后端，"
                             "且 comfy_client 带 _build_multiview_real_workflow）")

        # ★ 2026-11-26 实测坑：**这里绝对不能调 _free_vram() / _release_chat_gpu()**。
        #   `_free_vram()` 打 ComfyUI 的 `/free` 把模型全卸了，包括
        #   `Multi_Background_Remover` 要用的 birefnet —— 卸载后该节点返回 None，
        #   下游 `hy3dgen` 的 `MVImageProcessorV2.load_image()` 对 None 做
        #   `cv2.resize` 就炸 `src is not a numpy array`。
        #   复现对照：同一份工作流 / 同一批图，只要不先 /free 就 100% 成功（97 s），
        #   先 /free 则 60 s 内必失败。单图路径需要让显存，多视图不需要。

        # ── 原图直传（**不预处理**，原因见 docstring）──
        td_models = self.config.get("models", {}).get("3d", {})
        model_cfg = dict(td_models.get(model_key) or {})
        # ★ 2026-11-26 实测坑：config 里 3D 模型的 generation_mode 是**单视图**的
        #   （例如 "Hunyuan3D-2-Fast"）。原样传下去时，MV 节点会加载单视图管线，
        #   它的预处理器只认单张图 → 对四视图 dict 里取到的 None 调 cv2.resize，
        #   报 `src is not a numpy array`（60 秒内必失败）。
        #   多视图必须强制走 2mv 系列；config 显式写成 mv-* 时尊重 config。
        _gm = str(model_cfg.get("generation_mode") or "")
        if "mv" not in _gm.lower():
            model_cfg["generation_mode"] = "Hunyuan3D-2mv-Fast"
            if _gm:
                self._log(f"🧊 多视图: generation_mode '{_gm}' → 'Hunyuan3D-2mv-Fast'（单视图模型不能跑四视图）")
        uploaded = {}
        try:
            for k in keys:
                uploaded[k] = self._upload_image(str(vmap[k]), "3d", model_cfg)
        except Exception as e:
            return StageResult(False, error=f"多视图图片上传失败: {e}")

        self._log("🧊 多视图建模: 4 张原图直传（不抠图、不归一化 —— 抠图反而更差）")

        output_path = str(Path(self.config["paths"]["output"]) / "3d"
                          / f"model_mv_{int(time.time())}.glb")
        octree = int(octree_override or 0) or (
            384 if quality_name in ("快速", "标准") else 512)
        params = {
            "model_config": model_cfg,
            "model_key": model_key,
            "real_views": uploaded,
            "seed": int(seed) if seed is not None else -1,
            "octree_resolution": octree,
            # 研究侧实测基准是 512 档 / guidance 5.0（四视图 0.4872 那组）
            "guidance_scale": 5.0,
            "steps": 30,
            "output_path": output_path,
        }
        if int(max_facenum or 0) > 0:
            params["max_facenum"] = int(max_facenum)
        self._log(f"🧊 多视图精度: octree={octree} guidance={params['guidance_scale']} "
                  f"steps={params['steps']}")

        try:
            t_start = time.time()
            prompt_id = comfy.submit_workflow(
                comfy._build_multiview_real_workflow(params), stage="3d")
            self._log(f"3D 任务已提交（多视图）: {prompt_id[:8]}...")
            _t3 = 2400
            try:
                _t3 = int(((self.config.get("stages") or {}).get("3d") or {})
                          .get("timeout_s") or 2400)
            except Exception:
                pass
            result = comfy.wait_for_completion(prompt_id, timeout=_t3, thermal_guard=True)
            if result.get("status") == "error":
                return StageResult(False, error=str(result.get("error") or "多视图建模失败"))

            # 产物落点：Save 3D Mesh 写到 ComfyUI output（文件名 = output_path 的 name）
            candidates = [Path(output_path)]
            comfy_out = Path(self.config["paths"]["comfyui"]) / "output" / Path(output_path).name
            candidates.append(comfy_out)
            got = next((p for p in candidates
                        if p.is_file() and p.stat().st_mtime >= t_start - 5), None)
            if got is None:
                return StageResult(False, error="多视图建模完成但没取到网格文件")
            if got != Path(output_path):
                shutil.copy2(got, output_path)
            self.state.current_glb_path = output_path
            self.state.steps_done.append("3d")
            self._log(f"✅ 多视图模型已保存: {output_path}")
            return self._finalize_3d(output_path, model_key, quality_name,
                                     str(vmap["front"]), True,
                                     max_facenum=max_facenum, octree_override=octree)
        except Exception as e:
            return StageResult(False, error=f"多视图建模异常: {type(e).__name__}: {e}")

    @_auto_release("mesh")
    def generate_3d(self, model_key: str = "hunyuan3d", quality_name: str = "标准",
                    image_path: str = None, _fallback_tried: bool = False,
                    max_facenum: int = 0, octree_override: int = 0,
                    seed: int = -1, prompt: str = "", progress_cb=None) -> object:
        """从选中图片生成 3D 模型

        _fallback_tried 由质量闸内部使用：碎片产物自动改用 Hunyuan3D 2.1 重来时防无限递归。

        ★ 2026-10-18 新增 max_facenum / octree_override：
          质量档（quality_name）是给用户选的**预设**；这两个参数是给
          "精度对比测试 / 终稿精确控制"用的**直通旋钮** —— 传了就用传的，
          不传仍走 quality_name 的预设（不改变原有行为）。
        """
        from .stages.base import StageResult
        input_image = image_path or self.state.selected_image_path
        if not input_image or not Path(input_image).exists():
            return StageResult(False, error="未选择图片或图片不存在")

        # 星枢显存档本：建模前把出图额度让出来。
        try:
            from .xingshu import vram
            from .xingshu.catalog import estimate_gb
            vram.release("image")
            vram.lease("mesh", estimate_gb("mesh", model_key), model_key)
        except Exception:
            pass

        # ★ 2026-12-06（本机）：建模前先把**出图模型彻底卸掉再回收**。
        #   实测：连续出几张图后进程私有内存涨到 8.5 GB，提交内存只剩 3 GB，
        #   建模需要 7.6 GB → 直接被内存守卫挡住（用户看到的就是"卡在建模"）。
        #   出图模型对建模毫无用处，先卸掉再 squeeze，能救回多少算多少。
        try:
            # self.comfy is either a direct backend, a hybrid router or a
            # shared ComfyUI client. Only the locally owned direct backend may
            # release its models; never unload a shared service here.
            _bk = self.comfy
            _direct = getattr(_bk, '_direct', None) if getattr(_bk, 'name', '') == 'hybrid' else _bk
            release = getattr(_direct, 'release_image_models', None)
            if callable(release):
                release()
        except Exception as _e:
            print(f"[DSH] 建模前释放内存跳过：{_e!r}", flush=True)

        # ★ 2026-11-13：建模前先处理参考图（Meshy / Tripo / 混元都这么做）
        #   ① rembg 去背景 —— 背景会被当成几何重建，实测模型底下会多一块平板
        #   ② 按 alpha 紧裁 —— 主体占满画面，同样的分辨率等于更多细节
        #   ③ 锐化 —— octree 靠图像特征推轮廓，边缘糊则轮廓糊
        #   失败不阻断（降级用原图），只记一行日志。
        try:
            from .preprocess import prepare as _prep
            _pin = Path(input_image)
            # 已经是预处理过的图就跳过，否则会出 boy_ref_prep_prep.png 这种套娃
            if _pin.stem.endswith("_prep"):
                self._log("🖼 参考图已预处理过，跳过")
                _pout = _pin
                _r = {"ok": True, "path": str(_pin), "steps": []}
            else:
                _pout = _pin.with_name(_pin.stem + "_prep.png")
                _r = _prep(str(_pin), out_path=str(_pout))
            if _r.get("ok"):
                input_image = _r["path"]
                if _r["steps"]:
                    self._log(f"🖼 参考图预处理: {' · '.join(_r['steps'])}")
            else:
                self._log(f"🖼 参考图预处理跳过: {_r.get('error', '未知')}")
        except Exception as _e:
            self._log(f"🖼 参考图预处理跳过（{type(_e).__name__}）")
        
        # ★ 2026-11-15：模型配置里写了 cloud 就走云端建模。
        #   好处是这台机器不用装 4~7 GB 权重也能出模型；
        #   产物形状与本地一致（StageResult），上层（质量闸/STL/UI）不用改。
        _td_probe = ((self.config.get("models") or {}).get("3d") or {}).get(model_key) or {}
        if _td_probe.get("cloud"):
            return self._generate_3d_cloud(input_image, model_key, _td_probe, StageResult)

        _release_chat_gpu()
        # 获取模型配置
        td_models = self.config.get("models", {}).get("3d", {})
        model_cfg = td_models.get(model_key)
        if not model_cfg:
            # 不能静默取"第一个模型"：config 里写了不存在的 key 时（例如 fallback_chain 里的
            # "hunyuan3d"），原来会悄悄用第一个（=triposplat）→ 兜底兜回坏路径还看不出来。
            model_cfg = list(td_models.values())[0] if td_models else {}
            self._log(f"⚠️ 3D 模型 key '{model_key}' 不存在 → 回退到 "
                      f"'{model_cfg.get('name', '未知')}'（请检查 config 里的 key）")
        
        self._log(f"🧊 3D 生成: {model_key}")
        
        # 释放 VRAM（3D 生成需要大量显存）
        self._free_vram()
        
        # [patch 2026-08-18] 等 GPU 降温再跑 3D（90°C 才紧急等；渐进降频由 thermal_governor 负责）
        self._wait_gpu_cool()
        
        # 上传图片到 ComfyUI（3d 阶段 → 8189 实例/GPU1）
        #
        # ★ 2026-11-13 修：直连后端（hy3dgen）吃的是**本地绝对路径**，不是 ComfyUI
        #   上传后的文件名。原来无条件 upload 并把结果塞进 params["input_image"]，
        #   而 direct.py 读的是 params["image_path"] → 永远是空串，每次都报
        #   "输入图片不存在"，直连建模从来没被真正调通过。
        uploaded_name = ""
        try:
            uploaded_name = self._upload_image(input_image, "3d", model_cfg)
        except Exception as e:
            if self.backend_mode != "direct":
                return StageResult(False, error=f"上传图片失败: {e}")
            self._log(f"[直连] ComfyUI 上传失败，忽略: {e}")
        
        output_path = str(Path(self.config["paths"]["output"]) / "3d" / f"model_{int(time.time())}.glb")
        
        from .prompt_enhance import visual_reference_prompt
        params = {
            "model_config": model_cfg,
            "model_key": model_key,   # 后端靠它选模型；缺了会落到 stages.default_model
            "progress_cb": progress_cb,
            "input_image": uploaded_name,
            "prompt": visual_reference_prompt(prompt),
            "image_path": str(input_image),   # 直连后端读这个（ComfyUI 后端读 input_image）
            "output_path": output_path,
            "seed": int(seed) if seed is not None else -1,
            # TexGen 需要 custom_rasterizer CUDA 扩展编译（缺 nvcc+MSVC），默认 ShapeGen-only
            "texgen": False,
        }
        # 精度档接线（2026-08-14 调研：octree 日常 384/终稿 512，guidance 5.0 基线）
        # 2026-08-20 用户要求细节翻倍：标准档 384→512（双卡 40GB 显存充裕）
        #
        # 【2026-09-23 修】原来只设 octree_resolution/guidance_scale，而 TripoSplat 的工作流
        # **根本不读这两个**（硬编码 resolution=384 / cfg=5.0 / sampler=euler）→ 精度档对 splat
        # 路径完全无效，日志还照报"octree=512 guidance=5.0"（骗人）。现在按模型分流：
        is_tripo = "tripo" in str(model_key).lower() or "tripo" in str(model_cfg.get("name", "")).lower()
        if is_tripo:
            # 官方蓝图 blueprints/Image to Gaussian Splat (TripoSplat).json 的基准：
            # 20 步 / cfg 3 / dpmpp_2m / resolution 384（"标准"档就是这套官方值）。
            tp_ladder = {
                "快速":   {"steps": 20, "cfg": 3.0, "sampler": "dpmpp_2m", "resolution": 256,
                           "smooth": 0,  "min_component": 500},
                "标准":   {"steps": 20, "cfg": 3.0, "sampler": "dpmpp_2m", "resolution": 384,
                           "smooth": 0,  "min_component": 500},     # = 官方蓝图原值
                "高质量": {"steps": 25, "cfg": 3.0, "sampler": "dpmpp_2m", "resolution": 512,
                           "smooth": 8,  "min_component": 900},     # 细网格 + Taubin 平滑
                "极致":   {"steps": 30, "cfg": 3.0, "sampler": "dpmpp_2m", "resolution": 640,
                           "smooth": 16, "min_component": 1200},
            }
            params["_tripo_quality"] = tp_ladder.get(quality_name, tp_ladder["标准"])
            q = params["_tripo_quality"]
            self._log(f"🧊 3D 精度档(TripoSplat): {quality_name} → {q['steps']}步 "
                      f"cfg={q['cfg']} {q['sampler']} 网格{q['resolution']} "
                      f"平滑{q['smooth']} 剔碎{q['min_component']}")
        else:
            td_quality = {
                # ★ 2026-10-18 用户反馈"建模精度太低" —— 三档原来**全是 512**，
                #   只是 guidance 不同（5/6/7），等于没有精度差。现在按 octree 拉开：
                #     octree 每翻一倍，网格顶点数约翻 8 倍（体积分辨率），
                #     细节（薄壁、小孔、锐边）才真的更清楚。
                "快速": {"octree_resolution": 256, "guidance_scale": 5.0},   # ~50K 顶点，预览用
                "标准": {"octree_resolution": 384, "guidance_scale": 5.0},   # 日常
                "高质量": {"octree_resolution": 512, "guidance_scale": 6.0}, # 原来"标准"就是这档
                "极致": {"octree_resolution": 768, "guidance_scale": 7.0},   # 细件加档
            }
            q = td_quality.get(quality_name, {"octree_resolution": 512, "guidance_scale": 5.0})
            params["octree_resolution"] = q["octree_resolution"]
            params["guidance_scale"] = q["guidance_scale"]
            # ★ 2026-11-13：octree 按**显存**兜底抬升。
            #
            #   问题：笔记本上默认走"快速"（256），出来的模型表面是一块块台阶，
            #   看着就是粗糙。而 256 只占 3.9 GB 显存 —— 8 GB 的卡完全跑得动 384。
            #
            #   规则：显存 ≥ 12 GB 时 256 抬到 384；≥ 24 GB 时抬到 512。
            #   只**抬高**不降低，用户在 config 里写更大值就尊重 config。
            try:
                import torch
                if torch.cuda.is_available():
                    _vram = torch.cuda.get_device_properties(0).total_memory / 1024 ** 3
                    _oc = int(params["octree_resolution"])
                    # Preserve the user's chosen quality; more VRAM should not
                    # silently make the fast preset slower.
                    # ★ 2026-11-15：上限。实测（限显存到 6 GB 真跑）：
                    #   512 octree  峰值 5.34 GB  ✓
                    #   1024 octree 采样只占 3.73 GB，但 **decode 要一次性 6.02 GB** → OOM
                    #   所以 1024 至少要 ~8 GB 显存。
                    #   用户显式选"最高精度"时，小显卡会直接 OOM 而不是拿到一个粗糙结果，
                    #   OOM 报错对普通用户毫无意义 —— 这里主动降档并说明原因。
                    _cap = (1024 if _vram >= 10 else
                            768 if _vram >= 8 else
                            512 if _vram >= 5.5 else
                            384 if _vram >= 4 else 256)
                    if _oc > _cap:
                        self._log(f"🧊 octree {_oc} → {_cap}（显存 {_vram:.1f} GB 跑不动 "
                                  f"{_oc}：decode 阶段要一次性分配约 6 GB，会直接 OOM）")
                        params["octree_resolution"] = _cap
            except Exception:
                pass

            # ★ 直通覆盖（精度对比/终稿控制）：传了就用传的
            if int(octree_override or 0) > 0:
                params["octree_resolution"] = int(octree_override)
            _requested_octree = params["octree_resolution"]
            params["octree_resolution"], _configured_cap = _limit_3d_octree(_requested_octree, self.config)
            if _configured_cap is not None and _requested_octree > _configured_cap:
                self._log(f"🧊 已按低资源方案限制 3D 精度：{_requested_octree} → {_configured_cap}；"
                          "模型细节会减少，可在配置中调整。")
            if int(max_facenum or 0) > 0:
                params["max_facenum"] = int(max_facenum)
            # ★ 2026-12-10 硬闸：提交内存真的不够就**别开跑**。
            #   实测（星枢连测三件）：出图后进程仍占着约 7 GB 提交内存（Windows 堆不归还），
            #   可用只剩 3.2 GB，而 3D 要 5.6–7.6 GB → python311.dll 0xc0000005 直接崩，
            #   整个铸想跟着没了。降八叉树救不了这种量级的缺口，只能拒绝并说清原因。
            _free_commit = _commit_free_gb()
            if _free_commit and _free_commit < 4.2:
                self._log(f"⛔ 内存不足：可用提交内存 {_free_commit:.1f} GB（3D 需要约 5.6 GB），已停止建模")
                return StageResult(
                    False,
                    error=(f"内存不足：现在只剩 {_free_commit:.1f} GB 可用提交内存，"
                           "3D 建模需要约 5.6 GB。先关掉浏览器或别的占内存程序再点「生成建模」；"
                           "想根治可以把页面文件调大到 12–16 GB。"))
            self._log(f"🧊 3D 精度档: {quality_name} → octree={params['octree_resolution']} "
                      f"guidance={params['guidance_scale']}"
                      + (f" 面数上限={params['max_facenum']:,}" if params.get("max_facenum") else " 面数=按档自动"))
        
        try:
            from PIL import Image
            with Image.open(input_image) as reference:
                params["remove_background_done"] = (
                    "A" in reference.getbands()
                    and reference.getchannel("A").getextrema()[0] < 255)
            workflow_data = self.comfy.build_workflow("3d", params)
            t_start = time.time()   # 本次任务起点：兜底只认此后生成的文件
            prompt_id = self.comfy.submit_workflow(workflow_data, stage="3d")
            self._log(f"3D 任务已提交: {prompt_id[:8]}...")
            
            # ★ 2026-11-16：3D 等待时长改成可配（默认仍是 1200s）。
            #   实测 最高精度(1024 octree) 在 V100 上跑不完 1200s 就被判超时，
            #   于是"最高精度"这条路对用户等于不可用 —— 得能调，否则只能降档。
            _t3 = 1200
            try:
                _t3 = int(((self.config.get("stages") or {}).get("3d") or {})
                          .get("timeout_s") or 1200)
            except Exception:
                pass
            result = self.comfy.wait_for_completion(prompt_id, timeout=_t3, thermal_guard=True)
            if result.get("status") == "error":
                return StageResult(False, error=str(result.get("error") or "ComfyUI 建模失败"))
            outputs = result.get("outputs", {})
            # The save node can write the requested path without UI outputs.
            direct_output = Path(output_path)
            if direct_output.is_file() and direct_output.stat().st_mtime >= t_start - 5:
                self.state.current_glb_path = output_path
                self.state.steps_done.append("3d")
                self._log(f"✅ 3D 模型已保存: {output_path}")
                return self._finalize_3d(output_path, model_key, quality_name,
                                         input_image, _fallback_tried,
                                         max_facenum=max_facenum, octree_override=octree_override)
            
            # 尝试从输出中提取 3D 模型
            model_path = self.comfy.get_result_3d(outputs)
            if model_path and Path(model_path).exists():
                # 复制到输出目录
                shutil.copy2(model_path, output_path)
                self.state.current_glb_path = output_path
                self.state.steps_done.append("3d")
                self._log(f"✅ 3D 模型已保存: {output_path}")
                return self._finalize_3d(output_path, model_key, quality_name,
                                         input_image, _fallback_tried,
                                         max_facenum=max_facenum, octree_override=octree_override)
            
            # Fallback: Save 3D Mesh 节点直接写到 ComfyUI output 目录
            # （outputs JSON 为空但文件已生成）
            comfy_out = Path(self.config["paths"]["comfyui"]) / "output" / Path(output_path).name
            if comfy_out.exists():
                shutil.copy2(comfy_out, output_path)
                self.state.current_glb_path = output_path
                self.state.steps_done.append("3d")
                self._log(f"✅ 3D 模型已保存: {output_path} (从 ComfyUI output)")
                return self._finalize_3d(output_path, model_key, quality_name,
                                         input_image, _fallback_tried,
                                         max_facenum=max_facenum, octree_override=octree_override)

            # 最后尝试：只认本次任务开始之后生成的 .glb（含 output/3d 子目录）。
            # 原实现用「最近 3 分钟内的任意 glb」，会把上一次甚至无关的旧模型
            # 当成本次结果秒回「建模完成」——已收紧为 t_start 之后。
            out_dir = Path(self.config["paths"]["comfyui"]) / "output"
            glbs = []
            glbs.extend(out_dir.glob("*.glb"))
            glbs.extend((out_dir / "3d").glob("*.glb"))
            fresh = [p for p in glbs if p.stat().st_mtime >= t_start - 5]
            if fresh:
                latest = sorted(fresh, key=lambda p: p.stat().st_mtime, reverse=True)[0]
                shutil.copy2(latest, output_path)
                self.state.current_glb_path = output_path
                self.state.steps_done.append("3d")
                self._log(f"✅ 3D 模型已保存: {output_path} (最新 GLB)")
                return self._finalize_3d(output_path, model_key, quality_name,
                                         input_image, _fallback_tried,
                                         max_facenum=max_facenum, octree_override=octree_override)

            return StageResult(False, error="ComfyUI 未返回 3D 模型文件")
            
        except Exception as e:
            self._log(f"❌ 3D 生成失败: {e}")
            return StageResult(False, error=_friendly(e))
    
    # ─── VRAM 管理 ────────────────────────────────────────
    
    def _free_vram(self):
        """释放 ComfyUI 实例占用的 VRAM（单卡时 image/media 同端口，去重只调一次）"""
        if getattr(self, "backend_mode", "comfyui") == "direct":
            return
        if not _shared_release_allowed():
            self._log("保留共享 ComfyUI 模型；若显存不足请等待或手动释放。")
            return
        img_port = self.config.get("comfyui_ports", {}).get("image", 8188)
        media_port = self.config.get("comfyui_ports", {}).get("media", img_port)
        ports = sorted({img_port, media_port})
        released = []
        for port in ports:
            try:
                # Do not evict models belonging to another active or queued job.
                queue = requests.get(f"http://127.0.0.1:{port}/queue", timeout=3)
                queue.raise_for_status()
                pending = queue.json()
                if not isinstance(pending, dict) or not all(isinstance(pending.get(k), list) for k in ("queue_running", "queue_pending")):
                    raise ValueError("队列响应不完整")
                if pending.get("queue_running") or pending.get("queue_pending"):
                    self._log(f"⚠️ ComfyUI {port} 有任务，跳过显存释放")
                    continue
                response = requests.post(
                    f"http://127.0.0.1:{port}/free",
                    json={"unload_models": True, "free_memory": True},
                    timeout=10
                )
                response.raise_for_status()
                released.append(port)
            except Exception as e:
                self._log(f"⚠️ 未能确认 ComfyUI {port} 空闲，跳过显存释放: {e}")
        time.sleep(2)
        if released:
            self._log(f"🧹 已请求释放空闲 ComfyUI 显存（{','.join(str(p) for p in released)}）")

    def _wait_gpu_cool(self, target_temp: int = 90, max_wait: int = 60):
        """紧急冗余兜底：仅当 GPU 温度超过 90°C 才短暂等待降温（最多 60s）。
        2026-08-18 策略调整（用户）：不再 83°C 硬掐任务——渐进降频交给
        thermal_governor.py（>81°C 逐步降频 / ≤77°C 恢复，管理员权限）。
        这里只留 ≥90°C 的极端冗余，正常流程不阻塞。
        """
        import subprocess
        from .nvparse import to_int
        waited = 0
        while waited < max_wait:
            try:
                out = subprocess.check_output(
                    ["nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader"],
                    timeout=5, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                ).decode().strip()
                # ★ 2026-12-03：温度可能是 "74.16"（笔记本驱动）。旧代码 int() 抛异常 →
                #   except 吞掉 → 空转到 60s，还打一行"超过 90°C 超时"（实际 63°C）。
                temp = to_int(out.split()[0] if out.split() else None)
                if temp is None:
                    return          # 读不出来就没有判据，直接放行（别拿异常当"很热"）
                if temp <= target_temp:
                    if waited >= 10:
                        self._log(f"🧊 GPU 已降温至 {temp}°C（等待 {waited}s）")
                    return
            except Exception:
                return              # nvidia-smi 都没有（无卡/无驱动）→ 这项检查不适用
            time.sleep(10)
            waited += 10
        if waited >= 10:
            self._log(f"⚠️ GPU 超过 {target_temp}°C 且等待降温超时({max_wait}s)，继续执行")
    
    # ─── STL 导出 ─────────────────────────────────────────
    
    def export_stl(self, glb_path: str, target_size_mm: float = 120.0,
                   optimize_preset: str = None, add_base: bool | None = None,
                   slice_bottom_mm: float | None = None) -> object:
        """GLB → STL 转换 + 优化"""
        from .stages.base import StageResult
        from .mesh_optimizer import MeshOptimizer, OptConfig, preset_fast, preset_standard, preset_high_quality, preset_print_ready
        
        if not glb_path or not Path(glb_path).exists():
            return StageResult(False, error="GLB 文件不存在")
        
        self._log(f"📦 STL 导出: {Path(glb_path).name} → {target_size_mm}mm")
        
        # Select preset
        presets = {
            "fast": preset_fast,
            "standard": preset_standard,
            "high_quality": preset_high_quality,
            "print_ready": preset_print_ready,
        }
        preset_fn = presets.get(optimize_preset, preset_standard)
        config = preset_fn()
        config.target_size_mm = target_size_mm
        stl_options = (self.config.get("stages") or {}).get("stl") or {}
        configured_base = stl_options.get("add_base")
        config.flatten_base = add_base if isinstance(add_base, bool) else configured_base is True
        cut = slice_bottom_mm if slice_bottom_mm is not None else stl_options.get("slice_bottom_mm", 0)
        try:
            cut = float(cut)
            if not 0 <= cut <= min(10.0, float(target_size_mm) / 2):
                raise ValueError
        except (TypeError, ValueError, OverflowError):
            return StageResult(False, error="底部裁切厚度无效，请设置为 0 到 10 毫米")
        config.slice_bottom_mm = cut
        
        try:
            output_dir = Path(self.config["paths"]["output"]) / "stl"
            output_dir.mkdir(parents=True, exist_ok=True)
            
            optimizer = MeshOptimizer(output_dir=output_dir)
            result = optimizer.optimize(input_path=glb_path, config=config)
            
            if result.success:
                self.state.steps_done.append("stl")
                self._log(f"✅ STL 已保存: {result.output_path} ({result.output_faces} faces)")
                return StageResult(
                    True, result.output_path,
                    metadata={
                        "vertices": result.output_vertices,
                        "faces": result.output_faces,
                        "reduction_ratio": result.reduction_ratio,
                        "watertight": result.watertight,
                        "min_thickness_mm": result.min_thickness_mm,
                        "overhang_ratio": result.overhang_ratio,
                        "total_time": result.total_time,
                        "base_added": any("已加底座" in line for line in (getattr(result, "log", None) or [])),
                        "processing_log": list(getattr(result, "log", None) or []),
                    }
                )
            else:
                return StageResult(False, error=result.error)
                
        except Exception as e:
            self._log(f"❌ STL 导出失败: {e}")
            return StageResult(False, error=str(e))
    
    # ─── 逆向导入 ─────────────────────────────────────────
    
    def import_video(self, video_path: str) -> str:
        """导入视频，提取第一帧"""
        try:
            import cv2
            cap = cv2.VideoCapture(video_path)
            ret, frame = cap.read()
            cap.release()
            
            if ret:
                output_path = str(Path(self.config["paths"]["output"]) / "images" / 
                                f"frame_{int(time.time())}.png")
                cv2.imwrite(output_path, frame)
                self._log(f"✅ 视频帧已提取: {output_path}")
                return output_path
        except ImportError:
            self._log("⚠️ OpenCV 未安装，尝试 ffmpeg...")
        
        # Fallback: ffmpeg
        import subprocess
        output_path = str(Path(self.config["paths"]["output"]) / "images" / 
                        f"frame_{int(time.time())}.png")
        try:
            subprocess.run([
                "ffmpeg", "-i", video_path, "-vframes", "1", 
                "-q:v", "2", output_path
            ], check=True, capture_output=True)
            self._log(f"✅ 视频帧已提取: {output_path}")
            return output_path
        except Exception as e:
            self._log(f"❌ 视频导入失败: {e}")
            return ""
    
    def import_glb(self, glb_path: str):
        """导入 GLB 文件"""
        self.state.current_glb_path = glb_path
        self._log(f"📂 GLB 已导入: {glb_path}")
        return glb_path
    
    # ─── 状态管理 ─────────────────────────────────────────
    
    def reset(self):
        """重置 Pipeline 状态"""
        self.state.reset()
        self._log_lines = []
        self._log("🔄 Pipeline 已重置")


# ── 并发防护（2026-11-28）：出图/建模/多视图互斥，先把别的重活让出显存 ──
def _ff_install_guard():
    import functools

    def wrap(cls, name: str, kind: str):
        orig = getattr(cls, name)
        if getattr(orig, "_ff_guarded", False):
            return

        @functools.wraps(orig)
        def wrapper(self, *a, **k):
            # 把自己注册成"能让出显存的人"，再占用槽位
            try:
                gpu_guard.register_releaser("comfyui", self._free_vram)
            except Exception:
                pass
            with gpu_guard.hold(kind, wait_s=0.0):
                return orig(self, *a, **k)

        wrapper._ff_guarded = True
        setattr(cls, name, wrapper)

    try:
        wrap(Pipeline, "generate_images", "image")
        wrap(Pipeline, "generate_3d", "mesh")
        wrap(Pipeline, "generate_3d_multiview", "multiview")
    except Exception:
        pass


_ff_guard_installed = True
_ff_install_guard()


# ── 生成的 3D 模型自动进产物库（2026-11-28）──
# 之前只有后处理产物（贴图/骨骼/精修）会登记，生成的模型本身不进库，
# 左列看不到它，也就没法"引用/改一版"。
def _ff_asset_hook():
    import functools

    orig = Pipeline.generate_3d
    if getattr(orig, "_ff_asset_hooked", False):
        return

    @functools.wraps(orig)
    def wrapper(self, *a, **k):
        r = orig(self, *a, **k)
        try:
            model_key = a[0] if len(a) > 0 else k.get("model_key", "")
            quality = a[1] if len(a) > 1 else k.get("quality_name", "")
            image_path = a[2] if len(a) > 2 else k.get("image_path", "")
            path = getattr(r, "output_path", "") or ""
            if getattr(r, "success", False) and path and Path(path).is_file():
                from . import assets as _assets
                import trimesh as _tm
                m = _tm.load(path, force="mesh")
                _assets.register(
                    path, "mesh",
                    title=Path(path).stem,
                    params={"model": str(model_key), "quality": str(quality),
                            "source_image": str(image_path or ""),
                            "max_facenum": int(k.get("max_facenum") or 0)},
                    metrics={"faces": int(len(m.faces)),
                             "watertight": bool(m.is_watertight),
                             "components": int(len(m.split(only_watertight=False)))},
                    source="generate_3d",
                )
        except Exception:
            pass
        return r

    wrapper._ff_asset_hooked = True
    Pipeline.generate_3d = wrapper


_ff_asset_hook()
