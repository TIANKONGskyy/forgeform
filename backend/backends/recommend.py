# -*- coding: utf-8 -*-
"""按这台机器的实际情况，生成可选的"装哪套"方案。

输入：硬件（显存/内存/磁盘）+ 已探测到的框架 + 已有的本地模型
输出：几个方案，每个都写明「装什么、下多少、为什么推荐/不推荐」

设计原则：
  · **先问"能不能零下载"** —— 机器上已经有 ComfyUI + 权重的话，最省的方案是直接用它，
    而不是再下 20 GB 另一套格式。
  · 方案必须标 `fits=False` 而不是默默推荐 —— 8 GB 卡拉 33 GB 模型的事不能让它发生。
  · 每个方案都给出**可执行的下一步**（下载命令 / 配置片段），不做成"你知道该装啥了吧"。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import os

GB = 1024 ** 3


# ────────────────────────────────────────────────────────────────
# 数据结构
# ────────────────────────────────────────────────────────────────
@dataclass
class Hardware:
    vram_gb: float = 0.0
    vram_free_gb: float = 0.0
    ram_gb: float = 0.0
    disk_free_gb: float = 0.0
    gpu_name: str = ""
    ram_available_gb: float | None = None
    driver_version: str = ""
    cuda_driver_max: str = ""
    cuda_toolkit: str = ""

    @property
    def has_gpu(self) -> bool:
        return self.vram_gb > 0

    def to_dict(self) -> dict:
        return {"vram_gb": round(self.vram_gb, 1), "vram_free_gb": round(self.vram_free_gb, 1),
                "ram_gb": round(self.ram_gb, 1), "disk_free_gb": round(self.disk_free_gb, 1),
                "gpu_name": self.gpu_name, "has_gpu": self.has_gpu,
                "driver_version": self.driver_version, "cuda_driver_max": self.cuda_driver_max,
                "cuda_toolkit": self.cuda_toolkit,
                "ram_available_gb": round(self.ram_available_gb, 1) if self.ram_available_gb is not None else None}


@dataclass
class Download:
    kind: str                       # llm | image | mesh | framework
    plugin_id: str                  # 装完写进 config 用的 key
    repo: str                       # HF repo / ollama 模型名 / 安装包 URL
    dest: str = ""
    include: list[str] = field(default_factory=list)
    exclude: list[str] = field(default_factory=list)
    size_gb: float = 0.0
    note: str = ""

    def command(self) -> str:
        if self.kind == "llm":
            if self.plugin_id == "xingshu":
                return f"python tools/fetch_xingshu.py --model-only  # {self.repo}"
            # 旧路径：Ollama
            return f"ollama pull {self.repo}"
        if self.kind == "framework":
            return self.note
        inc = " ".join(f"--include '{p}'" for p in self.include)
        exc = " ".join(f"--exclude '{p}'" for p in self.exclude)
        return (f"python tools/fetch_model.py --repo {self.repo} --dest {self.dest} "
                f"{inc} {exc} --threads 8").replace("  ", " ").strip()


@dataclass
class Profile:
    key: str
    name: str
    desc: str
    backend_mode: str                       # auto | comfyui | direct
    image_model: str = ""                   # 插件 id / comfyui / ""
    mesh_model: str = ""
    downloads: list[Download] = field(default_factory=list)
    est_gb: float = 0.0
    fits: bool = True
    reason: str = ""
    config_patch: dict = field(default_factory=dict)
    llm_options: list[dict] = field(default_factory=list)   # 可选的对话模型
    quant_hints: list[dict] = field(default_factory=list)

    def total_gb(self) -> float:
        return round(sum(d.size_gb for d in self.downloads) + self.est_gb * 0, 2)

    def to_dict(self) -> dict:
        return {"key": self.key, "name": self.name, "desc": self.desc,
                "backend_mode": self.backend_mode, "image_model": self.image_model,
                "mesh_model": self.mesh_model,
                "download_gb": round(sum(d.size_gb for d in self.downloads), 2),
                "downloads": [{"kind": d.kind, "plugin": d.plugin_id, "repo": d.repo,
                               "gb": d.size_gb, "cmd": d.command()} for d in self.downloads],
                "fits": self.fits, "reason": self.reason,
                "config_patch": self.config_patch, "quant_hints": self.quant_hints}


# ────────────────────────────────────────────────────────────────
# 硬件
# ────────────────────────────────────────────────────────────────
def probe_hardware(disk_path: str = ".", include_cuda: bool = True) -> Hardware:
    from .quant import disk_free_gb, probe_vram

    total, free, name = probe_vram()
    hw = Hardware(vram_gb=total, vram_free_gb=free, gpu_name=name)
    # The CUDA value shown by nvidia-smi is the driver-supported maximum;
    # nvcc reports the installed toolkit. Neither proves PyTorch can use CUDA.
    import re
    import subprocess
    for argv, field, pattern in (() if not include_cuda else (
        (['nvidia-smi'], 'cuda_driver_max', r'CUDA Version:\s*([\d.]+)'),
        (['nvidia-smi', '--query-gpu=driver_version', '--format=csv,noheader'], 'driver_version', r'([\d.]+)'),
        (['nvcc', '--version'], 'cuda_toolkit', r'release\s+([\d.]+)'),
    )):
        try:
            result = subprocess.run(argv, capture_output=True, text=True, errors="replace", timeout=3,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            match = re.search(pattern, result.stdout or '') if result.returncode == 0 else None
            if match:
                setattr(hw, field, match.group(1))
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        import psutil
        memory = psutil.virtual_memory()
        hw.ram_gb = memory.total / GB
        hw.ram_available_gb = memory.available / GB
    except Exception:
        if os.name == "nt":
            import ctypes
            class Memory(ctypes.Structure):
                _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [(n, ctypes.c_ulonglong) for n in ("total", "avail", "page", "availpage", "virtual", "availvirtual", "extended")]
            mem = Memory()
            mem.length = ctypes.sizeof(mem)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
                hw.ram_gb = mem.total / GB
                hw.ram_available_gb = mem.avail / GB
    hw.disk_free_gb = disk_free_gb(disk_path)
    return hw


# ────────────────────────────────────────────────────────────────
# 已有资产
# ────────────────────────────────────────────────────────────────
def summarize_assets(frameworks) -> dict:
    """从探测结果里抽出"已经有什么"，只关心跟选型有关的。"""
    def first_alive(prefix: str):
        return next((f for f in frameworks if f.key.startswith(prefix) and f.alive), None)

    comfy = first_alive("comfyui")          # 8188 / 8189 都算
    comfy_ready = bool(comfy and "image" in comfy.caps)
    comfy_3d = bool(comfy and "mesh" in comfy.caps)
    diffusers = next((f for f in frameworks if f.key == "diffusers"), None)
    hy3d = next((f for f in frameworks if f.key == "hy3dgen"), None)
    ollama = next((f for f in frameworks if f.key == "ollama" and f.alive), None)
    chat_endpoints = [f.to_dict() for f in frameworks if f.alive and "text" in f.caps and f.models]
    return {
        "comfyui": comfy_ready,
        "comfyui_3d": comfy_3d,
        "comfyui_models": (comfy.models if comfy else [])[:12],
        "diffusers": bool(diffusers and diffusers.alive),
        "diffusers_models": (diffusers.models if diffusers else [])[:8],
        "hy3dgen": bool(hy3d and hy3d.alive),
        "ollama": bool(ollama),
        "chat": bool(chat_endpoints),
        "chat_endpoints": chat_endpoints,
    }


def inspect_comfy_reuse(comfy_dir: str, config: dict, frameworks: list) -> tuple[bool, str]:
    """Check the specific models the reuse profile would configure, not arbitrary weights."""
    comfy = next((f for f in frameworks if f.key.startswith('comfyui') and f.alive), None)
    if not comfy or not comfy_dir:
        return False, '未找到在线的 ComfyUI 和模型目录'
    root = Path(comfy_dir) / 'models'
    model = ((config.get('models') or {}).get('image') or {}).get('qwen21_ref') or {}
    fields = {'checkpoint': ('checkpoints', 'diffusion_models', 'unet'),
              'clip_l': ('text_encoders', 'clip'), 'vae': ('vae',)}
    missing = []
    for key, subdirs in fields.items():
        name = model.get(key)
        if not name or not any((root / sub).is_dir() and any(
                f.is_file() and f.name.casefold() == Path(name).name.casefold()
                for f in (root / sub).rglob('*')) for sub in subdirs):
            missing.append(str(name or key))
    shape = root / 'checkpoints' / 'tencent' / 'Hunyuan3D-2_1'
    for sub in ('hunyuan3d-dit-v2-1', 'hunyuan3d-vae-v2-1'):
        if not (shape / sub / 'model.fp16.ckpt').is_file():
            missing.append(sub)
    if missing:
        return False, '复用方案缺少所需文件：' + ', '.join(missing)
    try:
        from .detect import _get_json
        nodes = _get_json(comfy.url.rstrip('/') + '/object_info', timeout=8)
        required = {'UNETLoader', 'CLIPLoader', 'VAELoader', 'TextEncodeQwenImage21',
                    '[Comfy3D] Load Hunyuan3D 21 ShapeGen Pipeline',
                    '[Comfy3D] Hunyuan3D 21 ShapeGen', '[Comfy3D] Save 3D Mesh'}
        absent = sorted(required.difference(nodes))
        if absent:
            return False, '复用方案缺少节点：' + ', '.join(absent)
    except Exception:
        return False, '无法确认 ComfyUI 节点，请检查服务后重新扫描'
    return True, '已找到方案指定的权重和节点；实际加载仍需运行验证'


# ────────────────────────────────────────────────────────────────
# 对话模型（LLM）选型
# ────────────────────────────────────────────────────────────────
# 铸想的对话不是聊天，是「把一句话解析成结构化需求」—— 3B 就能做，
# 7B 明显更稳，14B 会主动追问缺失参数。再大对收益很小，显存却翻倍。
# 2026-11 更新：Ollama 上 Qwen3.5 已全系可用（0.8b / 2b / 4b / 9b / 27b / 35b-a3b）。
# 体积按 q4_K_M 估，实际以 ollama pull 显示的为准。
# ★ 2026-12-08（笔记本 #118）：体积改用 ollama.com 上的**实测**大小
#   （模型权重 + 视觉投影器），不是按参数量估：
#     qwen3.5:2b-q4_K_M 1.9 GB ／ 4b-q4_K_M 4.0 GB ／ 9b-q4_K_M 7.6 GB
#   旧表写着 2.0 / 3.4 / 6.6，4b 少算 0.6 GB —— 6 GB 卡按 3.4 判"放得下"，
#   实际 4.0 GB + KV cache 刚刚压线，容易 OOM。
_LLM_TIERS = [
    # (最低显存, ollama 模型名, 下载体积 GB, 说明)
    (24, "qwen3.8:27b", 17.8, "新版 27B，显存和内存占用大，需实机验证"),
    (24, "qwen3.5:27b-q4_K_M", 17.5, "27B，显存占用大"),
    (16, "qwen3.5:9b-q4_K_M", 7.6, "9B（≈7B 级），适合较大显存"),
    (5, "qwen3.5:4b-q4_K_M", 4.0, "4B，需预留出图/建模切换后的显存"),
    (3.5, "qwen3.5:2b-q4_K_M", 1.9, "2B，显存占用小，简单需求够"),
    (0, "qwen3.5:0.8b", 1.4, "0.8B，CPU 可用，能力较有限"),
]

# 可选清单：不只给"按显存自动选"的那一个，让界面能列出跨度更大的备选。
# ★ 最低显存必须和 `_LLM_TIERS` 一致 —— 两处各写一份，之前就是这里写 4B=6、
#   tiers 里写 4B=8，导致 6 GB 卡「清单说能装、选型器给 2B」。
_LLM_CHOICES = [
    ("qwen3.5:0.8b", 1.4, 0, "0.8B · 纯 CPU 可用"),
    ("qwen3.5:2b-q4_K_M", 1.9, 3.5, "2B · 4G 以下显存可用"),
    ("qwen3.5:4b-q4_K_M", 4.0, 5, "4B · 5–15G 显存"),
    ("qwen3.5:9b-q4_K_M", 7.6, 16, "9B（≈7B 级）· 16G 以上"),
    ("qwen3.5:27b-q4_K_M", 17.5, 24, "27B · 大显存"),
    ("qwen3.8:27b", 17.8, 24, "Qwen 3.8 · 27B，新版大模型，需实机验证"),
]

# 跑对话模型需要的整机内存：权重要在内存里留一份（加载/换出时），
# 再加应用本身和系统。**不是 gb*2+6** —— 那条公式在 4B 上要 14 GB 才放行，
# 于是 15.8 GB 的笔记本被判"连 2B 都只能跑"，见 pick_llm。
_LLM_RAM_OVERHEAD_GB = 8.0


def _llm_ram_need(gb: float) -> float:
    return gb + _LLM_RAM_OVERHEAD_GB


def list_llm_choices(vram_gb: float, ram_gb: float = float("inf")) -> list[dict]:
    """这台机器上能装的对话模型清单（装不下的也列出来，标 fits=False）。"""
    return [{"model": name, "size_gb": gb, "min_vram_gb": need,
             "label": why, "fits": vram_gb >= need and
             ram_gb >= (8 if name == "qwen3.5:0.8b" else _llm_ram_need(gb))}
            for name, gb, need, why in _LLM_CHOICES]


def pick_llm(vram_gb: float, ram_gb: float) -> tuple[str, float, str]:
    """按显存挑对话模型。没 GPU 时也能退到 0.8B 跑 CPU。

    ★ 2026-12-08（笔记本 #118 现场）：原来这里是
          if ram_gb < 10: 0.8B
          if ram_gb < 20: 2B        ← 15.8 GB 内存的 6 GB 显卡被永远锁在 2B
          else: 按显存选
      笔记本上同一句「魔法书」连跑三次给出三种计划，弱 2B 是直接诱因之一。
      规则改成**统一按显存选档、内存只做可行性闸**：6 GB 显存 → 4B
      （4.0 GB 权重 + 投影器，显存放得下；整机 15.8 GB 内存够 4B + 8 GB 开销）。
      内存真不够时（< 10 GB）才降级，且降到内存装得下的最高档而不是直接 0.8B。
    """
    need_075 = _llm_ram_need(1.4)
    if ram_gb < need_075:
        return ("qwen3.5:0.8b", 1.4, "内存较小：0.8B，能力有限")
    best = None
    for need_vram, name, gb, why in _LLM_TIERS:
        if vram_gb < need_vram:
            continue
        if ram_gb < _llm_ram_need(gb):
            continue          # 显存放得下但内存装不下 → 再看下一档小的
        best = (name, gb, why)
        break
    if best:
        return best
    # 一档都装不下：给内存装得下的最高档，显存不够就交给加载层的 offload
    for need_vram, name, gb, why in reversed(_LLM_TIERS):
        if ram_gb >= _llm_ram_need(gb):
            return name, gb, why
    return _LLM_TIERS[-1][1], _LLM_TIERS[-1][2], _LLM_TIERS[-1][3]


def _llm_download(vram_gb: float, ram_gb: float) -> Download:
    """默认对话模型：星枢 2B GGUF（不再走 Ollama pull）。"""
    return Download("llm", "xingshu", "qwen3.5-2b-q4_K_M",
                    dest="models/llm/qwen3.5-2b-q4_K_M.gguf", size_gb=1.2,
                    note="星枢 2B（GGUF 直取，约 1.19 GB；不安装 Ollama）")


def _ollama_install_download() -> Download:
    """默认推理引擎：llama.cpp（星枢），旧函数名保留给历史调用。"""
    return Download(
        "framework", "xingshu", "tools/install_llama_gpu.ps1",
        size_gb=0.4,
        note="星枢引擎 llama.cpp（自动 CUDA/Vulkan，走 gh-proxy 镜像；不再下载 Ollama）")


# ────────────────────────────────────────────────────────────────
# 建模模型选型
# ────────────────────────────────────────────────────────────────
# 2026-11 查 HF 下载量：TRELLIS.2（约 258 万）> TripoSR（17 万）
#   > Hunyuan3D 2.1（10.8 万）> 2mini（9.8 万）。
# 但下载量不等于"这台机器能跑" —— 选型要同时看：有没有 ComfyUI、显存多少。
_MESH_CHOICES = [
    # (id, 需要的最低显存, 需要的条件, 说明)
    ("hunyuan21", 8, "comfyui", "复用已有 ComfyUI 3D-Pack（显存不够时它能自己 offload）"),
    ("trellis2", 16, "any", "尚未接入 TRELLIS 运行时，暂不可用"),
    ("trellis2_gguf", 8, "any", "尚未接入 GGUF 运行时，暂不可用"),
    ("hunyuan_mini", 5.5, "any", "Hunyuan3D-2mini 直连；6 GB 显卡为实验方案，实际可用性需实机验证"),
]


def pick_mesh(assets: dict, vram_gb: float, ram_gb: float = 0.0) -> tuple[str, str]:
    """按"有没有 ComfyUI + 显存 + 内存"挑建模模型。返回 (id, 说明)。

    顺序是有意的：ComfyUI 已经装了 3D-Pack 就用它（零下载、最稳），
    否则才考虑直连，最后退到 2mini。

    内存不足 20 GB 时优先选已具备条件的 ComfyUI；否则提示 2mini 的低内存风险。
    历史测量的进程 RSS 为 10.8 GB；16 GB 内存的整机是否足够仍需实测。
    hy3dgen 不是 diffusers pipeline，不能以 enable_model_cpu_offload 作为保障。

    TRELLIS.2 的 runtime adapter 还没实现，所以仍然排除。
    """
    has_comfy3d = bool(assets.get("comfyui_3d"))
    small_ram = 0 < ram_gb < 20
    for mid, need_vram, need, why in _MESH_CHOICES:
        if mid.startswith("trellis"):
            continue  # Runtime adapters are not implemented.
        if need == "comfyui" and not has_comfy3d:
            continue
        if vram_gb < need_vram:
            continue
        if small_ram and need != "comfyui":
            # 小内存机器只允许走 ComfyUI（分层加载，峰值低）。
            # 注意别把这个条件写成无差别的 `if small_ram: continue` ——
            # 那会把 ComfyUI 本身也跳过，结果 8G/16G 有 ComfyUI 的机器
            # 反而被推荐直连的 2mini，正好是要避免的那条路。
            continue
        return mid, why
    if small_ram and not has_comfy3d:
        return "hunyuan_mini", ("内存不足 20 GB：可尝试低内存模式，建模前建议至少 11 GB 空闲内存；"
                                "16 GB 内存及 6 GB 显卡仍需实机验证")
    return "hunyuan_mini", "显存有限，用最小的 2mini（3.6 GB 权重）"


def list_mesh_choices(assets: dict, vram_gb: float) -> list[dict]:
    """建模模型的可选清单，装不了的也列出来标 fits。"""
    has_comfy3d = bool(assets.get("comfyui_3d"))
    out = []
    for mid, need_vram, need, why in _MESH_CHOICES:
        ok = not mid.startswith("trellis") and vram_gb >= need_vram and (need != "comfyui" or has_comfy3d)
        out.append({"id": mid, "min_vram_gb": need_vram, "label": why,
                    "requires": ("ComfyUI 3D-Pack" if need == "comfyui" else ""),
                    "fits": ok})
    return out


# ────────────────────────────────────────────────────────────────
# 方案生成
# ────────────────────────────────────────────────────────────────
def build_profiles(hw: Hardware, assets: dict, model_root: str = "") -> list[Profile]:
    out: list[Profile] = []
    model_root = str(Path(model_root or os.environ.get("FORGEFORM_MODELS") or (Path(__file__).resolve().parents[2] / "models")).resolve())

    # 对话模型：机器上没有可用聊天端点时才需要装。
    # 这一步经常被忽略 —— 用户以为装了出图/建模就完事，结果第一句话就没人解析。
    no_chat = not assets.get("chat")
    has_comfy = bool(assets.get("comfyui"))
    has_diffusers = bool(assets.get("diffusers"))
    has_hy3d = bool(assets.get("hy3dgen"))

    # 直连方案必须匹配已实现的加载器、下载文件与配置。
    mesh_pick = "hunyuan_mini"  # Direct plans install and run the Hunyuan adapter.

    def with_llm(dls: list[Download], need_ollama: bool,
                 vram_cap: float | None = None) -> list[Download]:
        """把对话模型（以及星枢引擎）排到下载清单最前面。

        `vram_cap`：方案的显存档位。按整机显存挑 LLM 会错位 ——
        一台 16 GB 的机器走 minimal 方案（为 7–8 GB 卡准备的），
        却配上 9B 模型（要 12 GB），装完照样跑不动。
        """
        if not no_chat:
            return dls
        pre: list[Download] = []
        if need_ollama:
            pre.append(_ollama_install_download())
        cap = vram_cap if vram_cap is not None else hw.vram_gb
        pre.append(_llm_download(cap, hw.ram_gb))
        return pre + dls

    # ── 方案 0：零下载（机器上已经有能用的 ComfyUI）──
    if assets.get("comfyui") and assets.get("comfyui_3d"):
        out.append(Profile(
            key="reuse",
            name="复用现有 ComfyUI（零下载）",
            desc="复用现有 ComfyUI 的 Qwen-Image-2.1 和 Hunyuan3D 2.1。",
            backend_mode="auto",
            image_model="comfyui",
            mesh_model="comfyui",
            est_gb=0.0,
            fits=bool(assets.get("comfyui_reuse_ready")),
            reason=assets.get("comfyui_reuse_reason") or "未确认方案所需权重和节点，请重新扫描",
            # 必须把 image / 3d 的默认模型也写进去 —— 只写 backend.mode 的话
            # config 里 stages.3d.default_model 是空的，界面进去点建模会不知道用哪个。
            config_patch={
                "backend": {"mode": "auto"},
                "stages": {"image": {"default_model": "qwen21_ref"},
                           "3d": {"default_model": "hunyuan21"}},
            },
        ))

    # ── 按显存分档的直连方案 ──
    vram = hw.vram_gb
    ram = hw.ram_gb

    def fits_by_ram(need: float) -> bool:
        # 留 6 GB 给系统（Windows 自身就要 4–5 GB）。实测模型 RSS 10.8 GB，
        # 16 GB 机器只剩 0.2 GB 余量 —— 会疯狂换页，不能算"可用"。
        return ram >= need + 6

    # 最小：SD1.5 + 2mini
    # 只在机器上已经有 diffusers / hy3dgen 时才提 —— 否则它和下面的 starter 重复，
    # 只是少了"装 Python 推理库"这一项，会误导用户以为能少下 4 GB。
    if hw.has_gpu and (has_diffusers or has_hy3d):
        sd15 = Download("image", "sd15", "stable-diffusion-v1-5/stable-diffusion-v1-5",
                        "D:/models/sd15", ["model_index.json", "vae/", "unet/", "text_encoder/",
                                           "tokenizer/", "scheduler/", "safety_checker/", "feature_extractor/"],
                        [r"\.ckpt$", r"\.bin$", r"\.fp16\.safetensors$", r"non_ema"], 5.3,
                        "SD1.5 全精度，8G 显存够")
        mini = Download("mesh", "hunyuan_mini", "tencent/Hunyuan3D-2mini",
                        "D:/models/hy3dgen/hunyuan3d-2mini",
                        ["^hunyuan3d-dit-v2-mini/", "^hunyuan3d-vae-v2-mini/", "^config\\.json$"],
                        ["\\.ckpt$"], 3.96, "3.96 GB，hy3dgen 认的目录结构")
        out.append(Profile(
            key="minimal",
            name="最小可用（SD1.5 + 3D 2mini）",
            desc="出图用 SD1.5，建模用 Hunyuan3D-2mini。适合较小显存，实际运行取决于可用资源。",
            backend_mode="direct",
            image_model="sd15", mesh_model=mesh_pick,
            downloads=with_llm([sd15, mini], need_ollama=not assets.get("ollama"), vram_cap=8),
            est_gb=8.2,
            fits=vram >= 7 and fits_by_ram(11),
            reason=("显存要 7 GB+、内存要 17 GB+（模型自身占 10.8 GB）"
                    if not (vram >= 7 and fits_by_ram(11)) else "够用"),
            config_patch={
                "backend": {"mode": "direct"},
                "stages": {"image": {"default_model": "sd15"},
                           "3d": {"default_model": mesh_pick}},
                "models": {"image": {"sd15": {"path": "D:/models/sd15",
                                              "pipeline": "StableDiffusionPipeline",
                                              "steps": 25, "width": 512, "height": 512}},
                           "3d": {"hunyuan_mini": {"path": "D:/models/hy3dgen/hunyuan3d-2mini",
                                                   "loader": "hy3dgen.shapegen.Hunyuan3DDiTFlowMatchingPipeline",
                                                   "subfolder": "hunyuan3d-dit-v2-mini",
                                                   "octree": 192, "steps": 30}}},
            },
        ))

    # 标准：FLUX.2 Klein Base 4B + 2mini
    klein4b = Download("image", "flux2klein4b", "black-forest-labs/FLUX.2-klein-base-4B",
                       "D:/models/flux2klein4b",
                       ["model_index.json", "scheduler/", "text_encoder/", "tokenizer/",
                        "transformer/", "vae/"], [r"\.ckpt$"], 15.0,
                       "Base 4B 原精度权重约 15 GB，加载另需内存余量")
    out.append(Profile(
        key="standard",
        name="标准（FLUX.2 Klein 4B + 3D 2mini）",
        desc="出图 FLUX.2 Klein Base 4B（默认 50 步），建模 2mini。",
        backend_mode="auto",
        image_model="flux2klein4b", mesh_model=mesh_pick,
        downloads=with_llm([klein4b], need_ollama=not assets.get("ollama"), vram_cap=12),
        est_gb=15.0,
        fits=vram >= 12 and fits_by_ram(11) and hw.disk_free_gb >= 40,
        reason=("显存和内存按完整权重加载峰值检查；磁盘 40 GB+"
                if vram >= 12 else f"显存只有 {vram:.0f} GB，不够"),
        config_patch={
            "backend": {"mode": "auto"},
            "stages": {"image": {"default_model": "flux2klein4b"},
                       "3d": {"default_model": mesh_pick}},
            "models": {"image": {"flux2klein4b": {"path": "D:/models/flux2klein4b"}},
                       "3d": {"hunyuan_mini": {"path": "D:/models/hy3dgen/hunyuan3d-2mini",
                                               "loader": "hy3dgen.shapegen.Hunyuan3DDiTFlowMatchingPipeline",
                                               "subfolder": "hunyuan3d-dit-v2-mini",
                                               "octree": 256, "steps": 30}}},
        },
    ))

    # 完整：用已有的 ComfyUI 补 3D 大模型
    out.append(Profile(
        key="full-comfy",
        name="全量（ComfyUI + Hunyuan3D 2.1）",
        desc="出图用 ComfyUI 的大模型（1024²），建模用 2.1（512 octree，质量天花板）。"
             "已有 ComfyUI 的话不用下载。",
        backend_mode="comfyui",
        image_model="comfyui", mesh_model="hunyuan21",
        downloads=[], est_gb=0.0,
        fits=bool(vram >= 16 and assets.get("comfyui_reuse_ready")),
        reason=("需要至少 16 GB 显存及已就绪的 ComfyUI 3D 环境" if vram < 16
                else assets.get("comfyui_reuse_reason") or "未确认方案所需权重和节点，请重新扫描"),
        config_patch={
            "backend": {"mode": "comfyui"},
            "stages": {"image": {"default_model": "qwen21_ref"},
                       "3d": {"default_model": "hunyuan21"}},
        },
    ))

    # ── 从零开始：什么都没有的机器 ──
    # 这是最容易被漏掉的一类用户：新装的 Windows、只有显卡驱动。
    # 四个东西都得装：Ollama（对话）+ LLM + 出图模型 + 建模模型，走直连不装 ComfyUI。
    # An incomplete ComfyUI installation does not provide a direct runtime.
    # Offer a complete independent setup even when that service is present.
    if not has_diffusers and not has_hy3d:
        sd15_boot = Download("image", "sd15", "stable-diffusion-v1-5/stable-diffusion-v1-5",
                             "D:/models/sd15",
                             ["model_index.json", "vae/", "unet/", "text_encoder/",
                              "tokenizer/", "scheduler/", "safety_checker/", "feature_extractor/"],
                             [r"\.ckpt$", r"\.bin$", r"\.fp16\.safetensors$", r"non_ema"], 5.3,
                             "SD1.5 全精度，8G 显存够")
        mini_boot = Download("mesh", "hunyuan_mini", "tencent/Hunyuan3D-2mini",
                             "D:/models/hy3dgen/hunyuan3d-2mini",
                             ["^hunyuan3d-dit-v2-mini/", "^hunyuan3d-vae-v2-mini/",
                              "^config\\.json$"], ["\\.ckpt$"], 3.96,
                             "3.96 GB，hy3dgen 认的目录结构")
        py_deps = Download("framework", "pydeps", "torch + diffusers + hy3dgen", size_gb=4.0,
                           note="在 Studio 中安装独立推理环境：CUDA 版 PyTorch、diffusers 及 Hunyuan3D 源码（约 4 GB 起）")
        dls = with_llm([py_deps, sd15_boot, mini_boot],
                       need_ollama=not assets.get("ollama"), vram_cap=8)
        total = round(sum(d.size_gb for d in dls), 1)
        out.append(Profile(
            key="starter",
            name="从零开始（LLM + 出图 + 建模全装）",
            desc=f"这台机器上没找到可用的推理框架或模型。需要装 Ollama（对话）、"
                 f"Python 推理库、SD1.5（出图）、Hunyuan3D 2mini（建模），合计约 {total} GB。"
                 f"走直连模式，不需要 ComfyUI。",
            backend_mode="direct",
            image_model="sd15", mesh_model=mesh_pick,
            downloads=dls, est_gb=total,
            fits=(hw.vram_gb >= 5.5 and hw.ram_gb >= 15 and hw.disk_free_gb >= total + 10),
            reason=("显存 ≥ 5.5 GB / 内存 ≥ 15 GB / 磁盘 ≥ "
                    f"{total + 10:.0f} GB" if not (hw.vram_gb >= 5.5 and hw.ram_gb >= 15
                                                  and hw.disk_free_gb >= total + 10) else "够用"),
            config_patch={
                "backend": {"mode": "direct"},
                "agent": {"provider": "ollama"},
                "stages": {"image": {"default_model": "sd15"},
                           "3d": {"default_model": mesh_pick}},
                "models": {
                    "image": {"sd15": {"path": "D:/models/sd15",
                                       "pipeline": "StableDiffusionPipeline",
                                       "steps": 25, "width": 512, "height": 512}},
                    "3d": {"hunyuan_mini": {"path": "D:/models/hy3dgen/hunyuan3d-2mini",
                                            "loader": "hy3dgen.shapegen.Hunyuan3DDiTFlowMatchingPipeline",
                                            "subfolder": "hunyuan3d-dit-v2-mini",
                                            "octree": 192, "steps": 30}},
                },
            },
        ))

    # Optional candidate: locally benchmarked in a capped process, but a real
    # 16 GB laptop still needs validation before it can be the default.
    if hw.has_gpu:
        ssd = Download("image", "ssd1b", "segmind/SSD-1B", "D:/models/ssd1b",
                       [r"^model_index\.json$", r"^scheduler/", r"^tokenizer(_2)?/",
                        r"^text_encoder(_2)?/(config\.json|model\.fp16\.safetensors)$",
                        r"^unet/(config\.json|diffusion_pytorch_model\.fp16\.safetensors)$",
                        r"^vae/(config\.json|diffusion_pytorch_model\.fp16\.safetensors)$"],
                       [], 4.16, "SSD-1B FP16；实验方案，需实机验证")
        mini = Download("mesh", "hunyuan_mini", "tencent/Hunyuan3D-2mini",
                        "D:/models/hy3dgen/hunyuan3d-2mini",
                        [r"^hunyuan3d-dit-v2-mini/", r"^hunyuan3d-vae-v2-mini/", r"^config\.json$"],
                        [r"\.ckpt$"], 3.96)
        deps = Download("framework", "pydeps", "torch + diffusers + hy3dgen", size_gb=4.0,
                        note="在铸想独立环境安装推理依赖")
        candidates = with_llm([deps, ssd, mini], need_ollama=not assets.get("ollama"), vram_cap=8)
        out.append(Profile(
            key="ssd1b_trial", name="新图片模型尝鲜（SSD-1B + 2mini）",
            desc="采用 SDXL 蒸馏模型；先按阶段加载，质量和资源开销仍需在本机验证。",
            backend_mode="direct", image_model="ssd1b", mesh_model="hunyuan_mini",
            downloads=candidates, fits=hw.vram_gb >= 5.5 and hw.ram_gb >= 15,
            reason="实验方案：6 GB 显存、16 GB 内存需留意系统空闲内存；建议先试生成，不自动替换现有方案。",
            config_patch={"backend": {"mode": "direct"},
                          "runtime": {"low_memory": True, "max_image_dimension": 512, "max_3d_octree": 192},
                          "stages": {"image": {"default_model": "ssd1b"}, "3d": {"default_model": "hunyuan_mini"}},
                          "models": {"image": {"ssd1b": {"path": "D:/models/ssd1b", "pipeline": "StableDiffusionXLPipeline", "steps": 25, "offload": "model", "quant": "none", "noise_threshold": 0.08}},
                                     "3d": {"hunyuan_mini": {"path": "D:/models/hy3dgen/hunyuan3d-2mini", "loader": "hy3dgen.shapegen.Hunyuan3DDiTFlowMatchingPipeline", "subfolder": "hunyuan3d-dit-v2-mini", "steps": 30}}}}))

    # 只有 CPU 的机器
    if not hw.has_gpu:
        out.append(Profile(
            key="cpu-only",
            name="无 GPU（只能看界面）",
            desc="没探测到 NVIDIA 显卡。铸想可以启动、能翻历史、能下载已有模型，"
                 "但所有生成动作不可用。",
            backend_mode="comfyui", est_gb=0.0, fits=False,
            reason="diffusers / hy3dgen 都要 CUDA",
        ))

    from .quant import recommend_quant
    import json
    for p in out:
        # All installed assets belong to the chosen directory, never a fixed drive.
        p.config_patch = json.loads(json.dumps(p.config_patch).replace("D:/models", model_root.replace("\\", "/")))
        for d in p.downloads:
            d.dest = d.dest.replace("D:/models", model_root.replace("\\", "/"))
        if p.key in ("reuse", "full-comfy") and no_chat:
            p.downloads = with_llm(p.downloads, not assets.get("ollama"))
            if p.downloads:
                p.name = p.name.replace("（零下载）", "（复用已有环境）")
                p.desc = p.desc.replace("不下载任何东西。", "仍需安装下列对话组件。")
                p.reason += "；对话组件需按清单安装"
        if p.key in ("minimal", "standard"):
            if not any(d.plugin_id == "pydeps" for d in p.downloads):
                p.downloads.insert(0, Download("framework", "pydeps", "Python 推理环境", size_gb=4,
                    note="在铸想独立环境安装推理依赖"))
            if not any(d.kind == "mesh" for d in p.downloads):
                p.downloads.append(Download("mesh", "hunyuan_mini", "tencent/Hunyuan3D-2mini",
                    str(Path(model_root) / "hy3dgen" / "hunyuan3d-2mini"),
                    ["^hunyuan3d-dit-v2-mini/", "^hunyuan3d-vae-v2-mini/", "^config\\.json$"], ["\\.ckpt$"], 3.96))
        llm = next((d for d in p.downloads if d.kind == "llm"), None)
        if llm:
            p.config_patch["agent"] = {"enabled": True, "provider": "ollama"}
            p.config_patch.setdefault("models", {})["llm"] = {"default_model": llm.repo,
                "fallback_model": llm.repo, "think": False, "models": {llm.repo: {"num_ctx": 8192}}}
        elif assets.get("chat_endpoints"):
            ep = assets["chat_endpoints"][0]
            p.config_patch["agent"] = {"enabled": True, "provider": "strata", "strata_url": ep["url"].rstrip("/") + ("/v1" if ep["key"] == "ollama" else ""), "strata_model": ep["models"][0]}
        for d in p.downloads:
            if d.kind not in ("image", "mesh", "llm"):
                continue
            size = 3.6 if d.plugin_id == "hunyuan_mini" else d.size_gb
            hint = recommend_quant(size, hw.vram_gb, hw.ram_gb, kind=d.kind)
            if d.plugin_id == "hunyuan_mini":
                # hy3dgen is not a diffusers pipeline: model CPU offload must
                # not be advertised as a supported fallback for this model.
                hint.update(offload="", quant="none", vram_need_gb=5.0, ram_need_gb=11.0,
                            fits=(hw.vram_gb >= 5.5 and hw.ram_gb >= 15),
                            why="按低内存模式估算，需实机验证；hy3dgen 不支持将 diffusers 的模型卸载方案作为保障。")
            p.quant_hints.append({"model": d.plugin_id, "kind": d.kind, **hint})
        if p.key in ("starter", "minimal"):
            runtime = p.config_patch.setdefault("runtime", {})
            runtime["low_memory"] = hw.ram_gb < 20
            runtime["keep_models"] = False
            if hw.vram_gb < 8 or hw.ram_gb < 20:
                runtime["max_3d_octree"] = 192
                runtime["max_image_dimension"] = 512
            p.fits = hw.vram_gb >= 5.5 and hw.ram_gb >= 15
            if not p.fits:
                p.reason = "需要至少约 5.5 GB 总显存和 15 GB 系统内存，才能尝试本方案。"
            elif hw.vram_gb < 7 or hw.ram_gb < 20:
                p.reason = ("实验方案：按阶段加载；建模前建议至少 11 GB 空闲内存。"
                            "6 GB 显存或 16 GB 内存的机器尚需实机验证，可能仍因资源不足失败。"
                            "默认 3D 精度最高 192，细节会减少。")
            else:
                p.reason = "可尝试按阶段加载；实际可用性仍取决于运行时占用和依赖。"
            if p.fits and hw.vram_free_gb < 5:
                p.reason += f" 当前空闲显存约 {hw.vram_free_gb:.1f} GB，运行前建议释放至至少 5 GB。"
            if p.fits and hw.ram_available_gb is not None and hw.ram_available_gb < 11:
                p.reason += f" 当前可用内存约 {hw.ram_available_gb:.1f} GB，建模前建议释放至至少 11 GB。"
        total = sum(d.size_gb for d in p.downloads)
        if total and hw.disk_free_gb < total * 1.2 + 5:
            p.fits = False
            p.reason = f"磁盘不足：下载及临时文件预计需 {total * 1.2 + 5:.1f} GB"
        if p.key == "standard" and any(not h["fits"] for h in p.quant_hints):
            p.fits = False
            p.reason = "原精度加载峰值超出内存/显存预算，请选轻量方案或复用已有量化模型"
        for kind in ("image", "3d"):
            for cfg in p.config_patch.get("models", {}).get(kind, {}).values():
                cfg.setdefault("quant", "auto")
    return out


def pick_default(profiles: list[Profile]) -> Profile | None:
    """默认选哪个：复用已有 > 完整 ComfyUI > 标准 > 从零开始 > 最小。

    旧实现取 `ok[-1]`，但 `starter` 排在 `standard` 后面；全空 32 GB 机器
    会因此选到 14.86 GB 的 SD1.5 方案，而不是 23 GB 的 FLUX.2 标准方案。
    """
    ok = [p for p in profiles if p.fits and p.key != "ssd1b_trial"]
    if not ok:
        return profiles[0] if profiles else None
    for preferred in ("reuse", "full-comfy", "standard", "starter", "minimal"):
        for p in ok:
            if p.key == preferred:
                return p
    return ok[-1]


def explain(hw: Hardware, assets: dict, profiles: list[Profile]) -> str:
    lines = []
    lines.append(f"硬件：{hw.gpu_name or '无 GPU'} · 显存 {hw.vram_gb:.0f} GB"
                 f"（可用 {hw.vram_free_gb:.0f}） · 内存 {hw.ram_gb:.0f} GB"
                 f" · 磁盘剩 {hw.disk_free_gb:.0f} GB")
    have = []
    if assets.get("comfyui"):
        have.append("ComfyUI" + ("(含3D)" if assets.get("comfyui_3d") else ""))
    if assets.get("diffusers"):
        have.append(f"本地 diffusers 模型 {len(assets.get('diffusers_models') or [])} 个")
    if assets.get("hy3dgen"):
        have.append("hy3dgen")
    if assets.get("chat"):
        have.append("对话服务")
    lines.append("已有：" + ("、".join(have) if have else "什么都没有"))
    return "\n".join(lines)
