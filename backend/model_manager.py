# -*- coding: utf-8 -*-
"""本地模型的查看 / 安装 / 切换 / 删除（2026-11-28）。

背景
----
之前"装模型"只有一个粗粒度的 `bootstrap_models.py --only <套件>`：
只能整套装，装完也不知道哪个模型真的就位；想删掉某个不用的模型更没接口。

这个模块把模型当成**独立条目**管起来：

    list_models()            每个模型：键、名字、类型、体积、是否就位、权重路径
    install(key) / delete(key)  单个装、单个删
    switch(kind, key)        设置默认用的模型（与 stages 默认值同步）
    usage()                  已占磁盘、可回收空间

约定
----
- 不猜路径：每个模型在 config.models.{image,3d} 里有自己的 `path`/`checkpoint` 字段
- 删除只删"这个模型自己的权重文件"，不碰 ComfyUI 公共 VAE/编码器（那些是共享的）
- 切换只写配置，不动权重
"""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COMFY = Path(os.environ.get("FORGEFORM_COMFY_DIR", r"D:\ComfyUI-New"))
HY3DGEN = Path(os.environ.get("FORGEFORM_HY3DGEN_DIR", r"D:\models\hy3dgen"))

# 每个模型的"重量级权重"在哪（相对 ComfyUI/models 或 hy3dgen 根）
# 只列大文件；共享的 vae/clip 不放进来，避免删一个模型把别的模型搞坏
_PATHS = {
    ("image", "z_image"): ["diffusion_models/z_image_turbo_int8_convrot.safetensors"],
    ("image", "flux"): ["diffusion_models/flux1-dev-fp8.safetensors"],
    ("image", "flux_klein"): ["diffusion_models/flux-2-klein-4b.safetensors"],
    ("image", "flux2_dev"): ["diffusion_models/flux2-dev-Q4_K_M.gguf"],
    ("image", "qwen21_ref"): ["diffusion_models/qwen_image_fp8_hq.safetensors"],
}

# These suites install a known model and may also install shared dependencies.
_DOWNLOAD_SUITES = {("llm", "qwen3.5-2b-q4_K_M"): "xingshu",
                    ("image", "z_image"): "image", ("3d", "hunyuan_mini"): "direct"}


def download_model(kind: str, key: str) -> dict:
    """单模型下载：LLM 走星枢，图/形走 bootstrap 套件。"""
    import subprocess
    import sys
    if kind == "llm":
        if key != "qwen3.5-2b-q4_K_M":
            raise ValueError(f"llm/{key} 暂无独立下载源；当前只支持 qwen3.5-2b-q4_K_M")
        p = subprocess.run([sys.executable, str(ROOT / "tools" / "fetch_xingshu.py"),
                            "--model-only", "--no-verify"],
                           capture_output=True, text=True, errors="replace",
                           encoding="utf-8", timeout=3600)
        return {"ok": p.returncode == 0, "suite": "xingshu",
                "tail": (p.stdout or "")[-800:]}
    suite = download_suite(kind, key)
    p = subprocess.run([sys.executable, str(ROOT / "tools" / "bootstrap_models.py"),
                        "--only", suite], capture_output=True, text=True,
                       errors="replace", encoding="utf-8", timeout=7200)
    return {"ok": p.returncode == 0, "suite": suite,
            "tail": (p.stdout or "")[-800:]}


def download_suite(kind: str, key: str) -> str:
    suite = _DOWNLOAD_SUITES.get((kind, key))
    if not suite:
        raise ValueError(f"{kind}/{key} 暂无对应的一键下载方案，请查看 docs/MODELS.md")
    return suite


def _cfg() -> dict:
    return json.loads((ROOT / "config.json").read_text(encoding="utf-8-sig"))


def _save(cfg: dict) -> None:
    (ROOT / "config.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def _slot(cfg: dict, kind: str, key: str) -> dict:
    return (((cfg.get("models") or {}).get(kind) or {}).get(key) or {})


_INCOMPLETE_SUFFIX = (".part", ".incomplete", ".part.json")
_WEIGHT_SUFFIX = (".safetensors", ".ckpt", ".bin", ".pt", ".pth", ".gguf")


def _complete_files(paths: list[Path]) -> tuple[list[Path], bool]:
    """区分"完整文件"和"半成品"。返回 (完整文件, 是否有半成品)。"""
    good: list[Path] = []
    partial = False
    for p in paths:
        if p.is_file():
            if p.name.endswith(_INCOMPLETE_SUFFIX):
                partial = True
            elif p.stat().st_size > 0:
                good.append(p)
        elif p.is_dir():
            kids = list(p.rglob("*"))
            if any(k.is_file() and k.name.endswith((".part", ".incomplete")) for k in kids):
                partial = True
            real = [k for k in kids if k.is_file() and k.name.lower().endswith(_WEIGHT_SUFFIX)
                    and k.stat().st_size > 0]
            if real:
                good.append(p)
    return good, partial


def _gb(p: Path) -> float:
    try:
        return round(p.stat().st_size / 1024 ** 3, 2)
    except Exception:
        return 0.0


def _comfy_root(cfg: dict) -> Path:
    """Use the configured local installation; URLs are service endpoints, not paths."""
    override = os.environ.get("FORGEFORM_COMFY_DIR", "").strip()
    raw = override or str((cfg.get("paths") or {}).get("comfyui") or "").strip()
    if raw and not raw.lower().startswith(("http://", "https://")) and "${" not in raw:
        return Path(raw)
    return COMFY


def _weight_files(cfg: dict, kind: str, key: str) -> list[Path]:
    """这个模型自己占的权重文件。"""
    if kind == "llm":
        p = ROOT / "models" / "llm" / f"{key}.gguf"
        return [p] if p.is_file() else [q for q in (p, Path(str(p) + ".part")) if q.is_file()]
    out: list[Path] = []
    comfy = _comfy_root(cfg)
    slot0 = ((cfg.get("models") or {}).get(kind) or {}).get(key) or {}
    ckpt = str(slot0.get("checkpoint") or "").strip() if isinstance(slot0, dict) else ""
    # A different file with a familiar model name is not evidence that the
    # checkpoint selected by this configuration is available to the backend.
    known_paths = _PATHS.get((kind, key), []) if not ckpt else []
    for rel in known_paths:
        p = comfy / "models" / rel
        for candidate in (p, *(Path(str(p) + suffix) for suffix in _INCOMPLETE_SUFFIX)):
            if candidate.is_file() and candidate not in out:
                out.append(candidate)

    # 配置里自带 checkpoint（用户自己加的模型、或换过文件名）也要认，
    # 否则「列表里显示已装、删除却说找不到文件」（2026-11-28 实测）
    # Checkpoints are filenames, never arbitrary paths from config.
    if ckpt and Path(ckpt).name == ckpt and "/" not in ckpt and "\\" not in ckpt:
        for sub in ("diffusion_models", "unet", "checkpoints"):
            cand = comfy / "models" / sub / ckpt
            for candidate in (cand, *(Path(str(cand) + suffix) for suffix in _INCOMPLETE_SUFFIX)):
                if candidate.is_file() and candidate not in out:
                    out.append(candidate)
    if kind == "3d":
        # hy3dgen 直连权重：整个模型目录都算它的
        slot = _slot(cfg, kind, key)
        raw = slot.get("path")
        if raw:
            d = Path(os.path.expandvars(str(raw))).expanduser()
            if not d.is_absolute():
                d = ROOT / d
            # External paths are valid for discovery; delete() checks ownership.
            if d.is_dir():
                out.append(d)
        if key == "hunyuan_mini" and not raw:
            d = HY3DGEN / "hunyuan3d-2mini"
            if d.is_dir() and d not in out:
                out.append(d)
    return out


def _size_of(paths: list[Path]) -> float:
    total = 0
    for p in paths:
        if p.is_file():
            total += p.stat().st_size
        elif p.is_dir():
            for f in p.rglob("*"):
                if f.is_file():
                    total += f.stat().st_size
    return round(total / 1024 ** 3, 2)


def list_models() -> list[dict]:
    from .model_info import display_name
    cfg = _cfg()
    rows: list[dict] = []
    for kind in ("llm", "image", "3d"):
        if kind == "llm":
            for p in sorted((ROOT / "models" / "llm").glob("*.gguf")):
                key = p.stem
                rows.append({
                    "key": key, "kind": "llm", "name": key, "backend": "星枢/llama.cpp",
                    "installed": True, "incomplete": False,
                    "size_gb": round(p.stat().st_size / 1024 ** 3, 2),
                    "paths": [str(p)], "active": (self_active("llm") == key),
                })
            continue
        for key, slot in ((cfg.get("models") or {}).get(kind) or {}).items():
            if not isinstance(slot, dict):
                continue
            files = _weight_files(cfg, kind, key)
            good, partial = _complete_files(files)
            files = good
            rows.append({
                "key": key,
                "kind": kind,
                "name": display_name(key, slot),
                "backend": slot.get("backend") or "",
                "installed": bool(files) and not partial,
                "incomplete": bool(partial),
                "size_gb": _size_of(files) if files else float(slot.get("size_gb") or 0),
                "paths": [str(p) for p in files],
                "active": (self_active(kind) == key),
            })
    return rows


def active(kind: str) -> str:
    cfg = _cfg()
    if kind == "llm":
        return str(((cfg.get("agent") or {}).get("openai_model")) or "")
    stage = ((cfg.get("stages") or {}).get(kind) or {}).get("default_model")
    return str(stage or (((cfg.get("models") or {}).get("active") or {}).get(kind)) or "")


def self_active(kind: str) -> str:
    try:
        return active(kind)
    except Exception:
        return ""


def switch(kind: str, key: str) -> dict:
    """把默认模型切成 key。只写配置，不动权重。"""
    if kind == '3d' and str(key).lower().startswith('trellis'):
        raise RuntimeError('TRELLIS 运行时尚未接入，暂不能设为默认模型')
    cfg = _cfg()
    if kind == "llm":
        p = ROOT / "models" / "llm" / f"{key}.gguf"
        if not p.is_file():
            raise KeyError(f"没有这个模型：llm/{key}")
        agent = cfg.setdefault("agent", {})
        agent.update({"enabled": True, "provider": "openai",
                      "openai_url": agent.get("openai_url") or "http://127.0.0.1:8090/v1",
                      "openai_model": key})
        _save(cfg)
        return {"ok": True, "kind": "llm", "key": key}
    if not isinstance((((cfg.get("models") or {}).get(kind)) or {}).get(key), dict):
        raise KeyError(f"没有这个模型：{kind}/{key}")
    good, partial = _complete_files(_weight_files(cfg, kind, key))
    if not good or partial:
        raise RuntimeError(
            f"{kind}/{key} 还没装好" + ("（有半成品文件，重新下载即可）" if partial else "（先下载）"))
    models = cfg.setdefault("models", {})
    models.setdefault("active", {})[kind] = key
    cfg.setdefault("stages", {}).setdefault(kind, {})["default_model"] = key
    _save(cfg)
    return {"ok": True, "kind": kind, "key": key}


def delete(kind: str, key: str) -> dict:
    """删掉这个模型自己的权重（共享 VAE/编码器不动）。"""
    cfg = _cfg()
    files = _weight_files(cfg, kind, key)
    if not files:
        return {"ok": False, "error": "没有找到这个模型的权重文件"}
    # Discovered external installations may be shared by other applications.
    # Discovery does not transfer ownership to ForgeForm.
    root = ROOT.resolve()
    for path in files:
        resolved_path = path.resolve()
        if root not in resolved_path.parents or path.is_symlink():
            return {"ok": False, "error": "权重位于安装目录之外或为链接，不自动删除"}
    # A checkpoint may be referenced by several model entries. Refuse deletion
    # if any other entry resolves to the same file or an overlapping directory.
    resolved = [p.resolve() for p in files]
    for other_kind in ("llm", "image", "3d"):
        for other_key in ((cfg.get("models") or {}).get(other_kind) or {}):
            if (other_kind, other_key) == (kind, key):
                continue
            for other in _weight_files(cfg, other_kind, other_key):
                q = other.resolve()
                if any(p == q or p in q.parents or q in p.parents for p in resolved):
                    return {"ok": False, "error": f"权重与 {other_kind}/{other_key} 共享，不能单独删除"}
    freed = _size_of(files)
    removed = []
    for p in files:
        try:
            if p.is_file():
                p.unlink()
            else:
                shutil.rmtree(p)
            removed.append(str(p))
        except Exception as e:
            return {"ok": False, "error": f"删不掉 {p.name}: {e}", "removed": removed}
    # 切到别的可用模型，避免 active 指向已删的
    if active(kind) == key:
        if kind == "llm":
            (cfg.setdefault("agent", {})).pop("openai_model", None)
            _save(cfg)
        else:
            models = cfg.setdefault("models", {})
            remaining = [k for k in ((cfg.get("models") or {}).get(kind) or {})
                         if k != key and _complete_files(_weight_files(cfg, kind, k))[0]
                         and not _complete_files(_weight_files(cfg, kind, k))[1]]
            if remaining:
                models.setdefault("active", {})[kind] = remaining[0]
                cfg.setdefault("stages", {}).setdefault(kind, {})["default_model"] = remaining[0]
            else:
                (models.get("active") or {}).pop(kind, None)
                ((cfg.get("stages") or {}).get(kind) or {}).pop("default_model", None)
            _save(cfg)
    return {"ok": True, "freed_gb": round(freed, 2), "removed": removed}


def usable(kind: str) -> str:
    """第一个权重真的就位的模型键；没有就返回空串。"""
    cfg = _cfg()
    if kind == "llm":
        key = active("llm")
        return key if (ROOT / "models" / "llm" / f"{key}.gguf").is_file() else ""
    keys = list((((cfg.get("models") or {}).get(kind)) or {}))
    preferred = str(((cfg.get("stages") or {}).get(kind) or {}).get("default_model")
                    or (((cfg.get("models") or {}).get("active") or {}).get(kind)) or "")
    if preferred in keys:
        keys.remove(preferred)
        keys.insert(0, preferred)
    for key in keys:
        good, _partial = _complete_files(_weight_files(cfg, kind, key))
        if good and not _partial:
            # 3D 还要看目录里有没有真正的模型文件（避免只剩 config.yaml 的残目录）
            if kind == "3d":
                ok = any(any(q.name.endswith((".safetensors", ".ckpt", ".bin"))
                             for q in (Path(x).rglob("*") if Path(x).is_dir() else [Path(x)]))
                         for x in good)
                if not ok:
                    continue
            return key
    return ""


def usage() -> dict:
    rows = list_models()
    installed = [r for r in rows if r["installed"]]
    return {
        "installed": len(installed),
        "total": len(rows),
        "disk_gb": round(sum(r["size_gb"] for r in installed), 2),
        "free_gb": round(shutil.disk_usage(str(ROOT)).free / 1024 ** 3, 1),
    }
