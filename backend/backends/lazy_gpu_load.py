"""Validate the local checkpoint used by hy3dgen's low-memory loader.

The upstream loader requests safetensors on CPU. Keep that request intact:
putting the whole checkpoint on CUDA while constructing a CUDA model leaves
two copies on the GPU and can exhaust a 6 GiB device. safetensors may mmap
the CPU file, depending on its installed version; no RAM peak is guaranteed.
"""
from pathlib import Path


def local_checkpoint(model_path: str, subfolder: str) -> Path:
    """Return a local fp16 safetensors file or fail before model allocation."""
    root = Path(model_path).expanduser().resolve()
    checkpoint = (root / subfolder / "model.fp16.safetensors").resolve()
    if root not in checkpoint.parents or not checkpoint.is_file():
        raise RuntimeError("低内存建模需要本地 safetensors 权重，请检查模型路径及子目录。")
    return checkpoint
