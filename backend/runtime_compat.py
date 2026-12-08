"""Cheap compatibility checks for local inference weights and runtime."""
from __future__ import annotations

import importlib.util
import json
import os
import struct
import subprocess
import sys
from pathlib import Path


def legacy_dinov2_mismatch(checkpoint: str | Path) -> str:
    """Detect a known old-DINO checkpoint/new-transformers key mismatch.

    An empty result means only that this particular mismatch was not detected;
    it is not a complete runtime or model readiness check.
    """
    try:
        spec = importlib.util.find_spec("transformers")
        if not spec or not spec.origin:
            return ""
        source = Path(spec.origin).parent / "models" / "dinov2" / "modeling_dinov2.py"
        code = source.read_text(encoding="utf-8")
        if "self.q_proj =" not in code:
            return ""
        with Path(checkpoint).open("rb") as stream:
            raw = stream.read(8)
            if len(raw) != 8:
                return ""
            size = struct.unpack("<Q", raw)[0]
            if not 2 <= size <= 64 * 1024 * 1024:
                return ""
            header = json.loads(stream.read(size))
        if any("main_image_encoder.model.encoder.layer.0.attention.attention.query.weight" in key
               for key in header):
            return ("Hunyuan3D 权重使用旧版 DINOv2 参数名，但当前 transformers 的 DINOv2 结构已改变。"
                    "建模时会尝试探测兼容的独立 Python 环境；也可设置 FORGEFORM_3D_PYTHON，"
                    "不要直接覆盖共享环境。")
    except (OSError, ValueError, TypeError, struct.error):
        pass
    return ""


def _comfy3d_dinov2_shim_present(config: dict, root: str | Path) -> bool:
    """ComfyUI-3D-Pack 里的 DINOv2 改名补丁在不在（docs/MULTIVIEW-DINOV2-FIX.md）。

    判据只认真实的映射表符号：补丁可能在 `__init__` 里挂 hook，
    也可能写成独立的 pre-hook 函数——只要 `_DINOV2_LEGACY_TO_NEW` 在，
    就说明这份 conditoner.py 已经会做旧名→新名映射。
    """
    rel = Path("custom_nodes") / "ComfyUI-3D-Pack-main" / "Gen_3D_Modules" / \
        "Hunyuan3D_V2" / "hy3dgen" / "shapegen" / "models" / "conditioner.py"
    comfy = ""
    try:
        paths = config.get("paths") or {}
        comfy = str(paths.get("comfyui") or "")
        if not comfy or "${" in os.path.expandvars(comfy):
            from .backends.detect import guess_comfy_dir
            comfy = guess_comfy_dir() or ""
    except Exception:
        comfy = ""
    if not comfy:
        return False
    p = Path(os.path.expandvars(comfy)).expanduser()
    if not p.is_absolute():
        p = Path(root) / p
    target = p / rel
    try:
        return "_DINOV2_LEGACY_TO_NEW" in target.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False


def configured_dinov2_mismatches(config: dict, root: str | Path) -> list[tuple[str, str]]:
    """本机 3D 权重是否还带着"旧 DINOv2 参数名"的不兼容。

    ★★ 2026-12-08 修 ★★
      原来这里只看**权重文件里的参数名**，完全不看 ComfyUI 那一侧有没有打改名补丁。
      结果：补丁明明已经在
        <ComfyUI>/custom_nodes/ComfyUI-3D-Pack-main/Gen_3D_Modules/Hunyuan3D_V2/
        hy3dgen/shapegen/models/conditioner.py
      （含 `_DINOV2_LEGACY_TO_NEW` + `_register_load_state_dict_pre_hook`），
      /healthz 仍然报"运行时不兼容"，ok:false 常亮 —— 用户被推去做无意义的排查。
      实测（2026-12-08，本机 V100）：补丁在、建模能跑，健康检查却判失败。
    """
    if _comfy3d_dinov2_shim_present(config, root):
        return []          # 补丁在手 → 这一项不算问题
    found = []
    for key, model in (((config.get("models") or {}).get("3d")) or {}).items():
        if not isinstance(model, dict) or not model.get("path"):
            continue
        directory = Path(os.path.expandvars(str(model["path"]))).expanduser()
        if not directory.is_absolute():
            directory = Path(root) / directory
        if directory.is_dir():
            for checkpoint in directory.glob("*/model.fp16.safetensors"):
                reason = legacy_dinov2_mismatch(checkpoint)
                if reason:
                    found.append((key, reason))
                    break
    return found


_PROBE = r'''import importlib.util, json
from pathlib import Path
names = ("transformers", "hy3dgen", "torch", "PIL", "trimesh")
specs = {n: importlib.util.find_spec(n) for n in names}
ok = all(specs.values())
if ok:
    p = Path(specs["transformers"].origin).parent / "models" / "dinov2" / "modeling_dinov2.py"
    text = p.read_text(encoding="utf-8")
    ok = "class Dinov2SelfAttention" in text and "self.q_proj =" not in text
print(json.dumps({"compatible": bool(ok)}))
'''


def find_legacy_3d_python(config: dict) -> str:
    """Find an existing interpreter with the legacy DINOv2 layout and libraries.

    This only probes files and packages; a real inference still validates the
    selected runtime. No packages or configuration are modified.
    """
    candidates = [os.environ.get("FORGEFORM_3D_PYTHON", ""),
                  (config.get("runtime") or {}).get("python_3d", "")]
    executable = "python.exe" if os.name == "nt" else "python3"
    for directory in os.environ.get("PATH", "").split(os.pathsep):
        if directory and "windowsapps" not in directory.lower():
            candidates.append(str(Path(directory) / executable))
    current = Path(sys.executable).resolve()
    seen = set()
    for candidate in candidates:
        if not candidate:
            continue
        p = Path(str(candidate)).expanduser()
        try:
            resolved = p.resolve()
            if not p.is_file() or resolved == current or resolved in seen:
                continue
            seen.add(resolved)
            probe = subprocess.run([str(p), "-c", _PROBE], capture_output=True,
                                   text=True, encoding="utf-8", errors="replace", timeout=12,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if probe.returncode == 0 and json.loads(probe.stdout.strip()).get("compatible") is True:
                return str(p)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            continue
    return ""
