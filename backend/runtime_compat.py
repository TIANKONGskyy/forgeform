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


def configured_dinov2_mismatches(config: dict, root: str | Path) -> list[tuple[str, str]]:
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
