# -*- coding: utf-8 -*-
"""笔记本档位：按显存/内存给出可执行的配置，而不是让用户自己猜。

6–8 GB 卡的瓶颈不是模型本身，而是“图片 1024 + 3D 512 + 页面文件不够”三件事叠加：
这里把 runtime / stages / 模型建议收成一份 profile，`tools/laptop_tune.py` 负责落盘。
"""
from __future__ import annotations

import ctypes
import os


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def memory_info() -> dict:
    """物理内存 + 提交上限（Windows 的“页面文件+RAM”总账）。"""
    out = {"ram_gb": 0.0, "commit_limit_gb": 0.0, "commit_free_gb": 0.0}
    try:
        import psutil
        out["ram_gb"] = round(psutil.virtual_memory().total / 1024 ** 3, 1)
    except Exception:
        pass
    if os.name == "nt":
        try:
            st = _MEMORYSTATUSEX()
            st.dwLength = ctypes.sizeof(st)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
                out["commit_limit_gb"] = round(st.ullTotalPageFile / 1024 ** 3, 1)
                out["commit_free_gb"] = round(st.ullAvailPageFile / 1024 ** 3, 1)
        except Exception:
            pass
    return out


def profile(vram_gb: float, ram_gb: float = 0.0) -> dict:
    """按显存给出档位；ram 只影响页面文件建议。"""
    v = float(vram_gb or 0)
    if v < 8:
        return {
            "name": "6–8 GB 笔记本",
            "low_memory": True, "max_image_dimension": 512, "max_3d_octree": 192,
            "image_quality": "标准", "image_resolution": "512×512", "hd_redraw": "off",
            "chat_model": "2B Q4", "image_model": "SD1.5 512",
            "mesh_model": "2mini 192–256",
            "pagefile_gb": 16,
            "note": "512 图 + 2mini 192 是稳定档；要 384/512 必须先把页面文件加到 16 GB",
        }
    if v < 12:
        return {
            "name": "8–12 GB 笔记本",
            "low_memory": True, "max_image_dimension": 768, "max_3d_octree": 256,
            "image_quality": "标准", "image_resolution": "768×768", "hd_redraw": "auto",
            "chat_model": "2B/4B Q4", "image_model": "SD1.5 / Z-Image 768",
            "mesh_model": "2mini 256",
            "pagefile_gb": 16,
            "note": "768 图 + 2mini 256；3D 不要和聊天同时驻留",
        }
    if v < 20:
        return {
            "name": "12–16 GB 笔记本",
            "low_memory": False, "max_image_dimension": 1024, "max_3d_octree": 384,
            "image_quality": "高质量", "image_resolution": "1024×1024", "hd_redraw": "on",
            "chat_model": "4B Q4", "image_model": "Z-Image 1024",
            "mesh_model": "2mini / 2.1 384",
            "pagefile_gb": 16,
            "note": "1024 图 + 384/512 3D；模型加载前让聊天卸载",
        }
    return {
        "name": "≥20 GB 台式/工作站",
        "low_memory": False, "max_image_dimension": 1024, "max_3d_octree": 512,
        "image_quality": "高质量", "image_resolution": "1024×1024", "hd_redraw": "on",
        "chat_model": "4B–9B Q4", "image_model": "FLUX.2 / Z-Image 1024",
        "mesh_model": "2.1 512",
        "pagefile_gb": 16,
        "note": "可并行出图/建模，仍建议聊天让出显存",
    }


def apply_config(cfg: dict, p: dict) -> dict:
    """把 profile 写进 config（只改运行档位和质量，不动模型 key）。"""
    runtime = cfg.setdefault("runtime", {})
    runtime.update({
        "low_memory": bool(p["low_memory"]),
        "max_image_dimension": int(p["max_image_dimension"]),
        "max_3d_octree": int(p["max_3d_octree"]),
        "profile_auto": True,
    })
    image = cfg.setdefault("stages", {}).setdefault("image", {})
    image["default_quality"] = p["image_quality"]
    image["hd_redraw"] = p["hd_redraw"]
    cfg.setdefault("stages", {}).setdefault("3d", {})["default_quality"] = (
        "标准" if p["low_memory"] else "高质量")
    return cfg
