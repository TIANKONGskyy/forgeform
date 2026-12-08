# -*- coding: utf-8 -*-
"""首屏环境提示条（2026-11-28）。

用户装完解压、直接 `python app.py`，此时往往**一个模型都没有**，
但界面上看不出"少了什么、该跑哪条命令"，只能去点生成然后撞一堵墙。

这里做一个**纯本地、零网络**的检查（只看文件是否存在，不连 ComfyUI），
在聊天区上方输出一条提示；一切就绪时整条隐藏，不打扰。
"""
from __future__ import annotations

import html
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _cfg() -> dict:
    try:
        return json.loads((ROOT / "config.json").read_text(encoding="utf-8-sig"))
    except Exception:
        return {}


def _hy3dgen_ok(cfg: dict) -> bool:
    slot = (((cfg.get("models") or {}).get("3d") or {}).get("hunyuan_mini") or {})
    p = slot.get("path") if isinstance(slot, dict) else None
    if not p:
        return False
    root = Path(os.path.expandvars(str(p))).expanduser()
    if not root.is_absolute():
        root = ROOT / root
    if not root.is_dir():
        return False
    for name in ("hunyuan3d-dit-v2-mini", "hunyuan3d-vae-v2-mini"):
        folder = root / name
        weight = folder / "model.fp16.safetensors"
        if not (folder / "config.yaml").is_file() or not weight.is_file() or weight.stat().st_size <= 0:
            return False
    return True


def _image_ok(cfg: dict) -> bool:
    """Check necessary local files; this does not prove inference works."""
    img = ((cfg.get("models") or {}).get("image") or {})
    for slot in img.values():
        if not isinstance(slot, dict) or not slot.get("path"):
            continue
        folder = Path(os.path.expandvars(str(slot["path"]))).expanduser()
        if not folder.is_absolute():
            folder = ROOT / folder
        try:
            index = json.loads((folder / "model_index.json").read_text(encoding="utf-8"))
            denoiser = folder / ("unet" if (folder / "unet").is_dir() else "transformer")
            def weights(d):
                return any(f.is_file() and f.stat().st_size > 0
                           for pattern in ("*.safetensors", "*.bin") for f in d.glob(pattern))
            if (isinstance(index, dict) and all((d / "config.json").is_file() and weights(d)
                    for d in (denoiser, folder / "vae", folder / "text_encoder"))
                    and (folder / "tokenizer").is_dir() and (folder / "scheduler").is_dir()
                    and (not index.get("safety_checker") or weights(folder / "safety_checker"))
                    and (not index.get("feature_extractor") or
                         (folder / "feature_extractor" / "preprocessor_config.json").is_file())):
                return True
        except (OSError, ValueError, TypeError):
            continue
    paths = (cfg.get("paths") or {})
    comfy = str(paths.get("comfyui") or "")
    # ★★ 2026-12-08 修（P0，界面上"还差：出图模型"常亮）★★
    #   config.json 里写的是 `"comfyui": "${COMFYUI_DIR}"`（这是模板写法，
    #   由 env.normalize_config_paths 在真正跑管线时才展开）。这里原来只做
    #   os.path.expandvars，环境变量没设 → 字符串里还留着 "${" → 直接 return False。
    #   后果：**装了模型的机器也一直提示"还差：出图模型"**，用户被引导去重装
    #   （实测 /healthz 报 ok:false 而同一次返回里 models.image.installed=2）。
    #   修法：跟管线走同一条解析（guess_comfy_dir 兜底），别再各写一套。
    if not comfy or "${" in os.path.expandvars(comfy):
        try:
            from .backends.detect import guess_comfy_dir
            comfy = guess_comfy_dir() or ""
        except Exception:
            comfy = ""
        if comfy:
            paths["comfyui"] = comfy
    if not comfy or "${" in os.path.expandvars(comfy):
        return False
    base = Path(os.path.expandvars(comfy)).expanduser()
    if not base.is_absolute():
        base = ROOT / base
    base = base / "models"
    for _key, slot in img.items():
        if not isinstance(slot, dict):
            continue
        ckpt = str(slot.get("checkpoint") or "").strip()
        if not ckpt or Path(ckpt).name != ckpt or "/" in ckpt or "\\" in ckpt:
            continue
        for sub in ("diffusion_models", "unet", "checkpoints", "clip"):
            weight = base / sub / ckpt
            if weight.is_file() and weight.stat().st_size > 0 and not any(
                    Path(str(weight) + s).is_file() for s in (".part", ".incomplete", ".part.json")):
                return True
    return False


def status() -> dict:
    cfg = _cfg()
    return {"mesh": _hy3dgen_ok(cfg), "image": _image_ok(cfg), "torch": torch_warning()}


def banner_html() -> str:
    """返回提示条 HTML；全都就绪时返回空串。"""
    st = status()
    warn = st.get("torch") or ""
    if st["mesh"] and st["image"] and not warn:
        return ""

    blocks = []
    if warn:
        # 2026-12-08：torch 跑不起来（典型是 c10.dll 初始化失败）时，
        # 光是"还差出图模型"会把人引向错误方向 —— 先说清真正的阻塞。
        blocks.append(
            '<div class="ff-setup-hint">'
            '<div class="ff-setup-hint-title">推理组件跑不起来</div>'
            f'<div class="ff-setup-hint-body">{html.escape(warn)}</div>'
            '<div class="ff-setup-hint-foot">打开「安装与环境」→「评测当前机器」，'
            '它会按你的显卡驱动自动挑匹配的 PyTorch 版本；'
            '也可在 NVIDIA 官网更新驱动后重试。</div>'
            "</div>")

    missing = []
    if not st["mesh"]:
        missing.append("建模权重")
    if not st["image"]:
        missing.append("出图模型")
    if missing:
        blocks.append(
            '<div class="ff-setup-hint">'
            '<div class="ff-setup-hint-title">还差：' + "、".join(missing) + "</div>"
            '<div class="ff-setup-hint-body">请在左侧打开「安装与环境」，检测电脑并选择合适的安装方案。</div>'
            '<div class="ff-setup-hint-foot">已有模型？在「模型与配置」中选择已有路径，再重新检测。</div>'
            "</div>")
    return "".join(blocks)


def is_ready() -> bool:
    st = status()
    return bool(st["mesh"] and st["image"])


def torch_warning() -> str:
    """torch 装上了但**跑不起来**时给一句可执行的话；一切正常返回空串。

    2026-12-08：现场 UI 上只有一句
        「PyTorch 加载失败，重装或完整 CUDA 验证仍未成功。请检查微软 VC++ 运行库…」
    用户重装两次都失败 —— 因为真正的原因（驱动带不动 cu126）根本没被说出来。
    这里把判定接到**首页提示条**：装上但版本不匹配时，一眼能看到"该更新驱动"，
    而不是盲目重装。
    """
    try:
        from . import torch_doctor as _doc
        info = _doc.diagnose(sys.executable)
        if info.get("import_ok"):
            return ""
        reason = _doc.cuda_mismatch_reason(info)
        if reason:
            return "PyTorch 与显卡驱动不匹配：" + reason
        if not info.get("has_c10"):
            return "PyTorch 安装不完整（torch/lib/c10.dll 缺失），需要重装推理组件。"
    except Exception:
        pass
    return ""
