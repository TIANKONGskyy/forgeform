# -*- coding: utf-8 -*-
"""下载完就能用：**挑这台机器最快的可行路径，直接应用，不问**。

## 为什么要"挑"而不是"问"

用户下载完打开，面对四个选项（复用已有 / 云端 / 下载全量 / 只装最小）根本
没法判断哪个能成。而机器自己知道：

    ComfyUI 已装  → 0 GB，立刻可用（这是绝大多数已装过 AI 工具的人）
    云端 key 已填 → 0 GB，立刻可用（新用户最省事）
    有显卡但啥都没有 → 最小方案 ~10 GB（SD1.5 + 2mini + 2B 对话）
    没显卡 → 只开界面 + 云端（本地生成跑不动，别让人白等）

`auto()` 只自动选择有完整出图和建模证据的方案；部分能力展示为候选，
没有完整路径时保留原配置并退回界面模式。文件与依赖检查不等同于推理验证。

## 三种就绪度要分开看

出图 / 建模 / 对话是**三条独立的链**，各自可能就绪或缺失。UI 要分别显示，
否则一个缺失就让人以为"整个不能用"。

    status()["stages"] = {
      "chat":  {"ready": True,  "how": "Strata 125B @ 8091"},
      "image": {"ready": True,  "how": "复用 ComfyUI（z_image）"},
      "mesh":  {"ready": False, "why": "没有可用的 3D 模型，需下载 4 GB 或接云端"},
    }
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _cfg() -> dict:
    try:
        return json.loads((ROOT / "config.json").read_text(encoding="utf-8-sig"))
    except Exception:
        return {}


def _has_keys() -> dict:
    """云端三条链各自有没有 key。"""
    try:
        from backend import cloud
        return {k: cloud.available(k) for k in ("enhancer", "image", "mesh")}
    except Exception:
        return {"enhancer": False, "image": False, "mesh": False}


def _probe() -> dict:
    """摸一遍这台机器手上有什么。"""
    p = {"comfyui": "", "comfy3d": False, "hy3dgen": False, "diffusers": 0,
         "direct_image_runtime": False,
         "ollama": False, "strata": False, "xingshu": False, "gpu": "", "vram_gb": 0.0,
         "models": {"image": [], "mesh": []}, "cloud": _has_keys()}
    try:
        from backend.backends.detect import guess_comfy_dir
        p["comfyui"] = guess_comfy_dir() or ""
    except Exception:
        pass
    if p["comfyui"]:
        cd = Path(p["comfyui"])
        # 目录名实测是 `ComfyUI-3D-Pack-main`（zip 解压带 -main 后缀），
        # 精确匹配会误报"没装 3D-Pack"，进而把"出图+建模都能用"降级成"只能出图"。
        nodes = cd / "custom_nodes"
        p["comfy3d"] = any(
            "3d" in d.name.lower() and "pack" in d.name.lower()
            for d in nodes.iterdir() if d.is_dir()) if nodes.is_dir() else False
        md = cd / "models"
        for kind, patterns in (
            ("image", ("checkpoints/*.safetensors", "checkpoints/*.ckpt",
                       "checkpoints/*.gguf", "diffusion_models/*.safetensors")),
            ("mesh", ("checkpoints/tencent/**/*.ckpt", "diffusion_models/*hunyuan*")),
        ):
            found = []
            for pat in patterns:
                found += [str(x.relative_to(md)) for x in md.glob(pat)]
            p["models"][kind] = sorted(set(found))[:8]
    # Studio can run in .desktop-venv; probe the inference venv instead.
    try:
        import os, subprocess
        python = ROOT / '.venv' / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
        if python.is_file():
            result = subprocess.run([str(python), '-c',
                'import importlib.util,json; print(json.dumps({x: importlib.util.find_spec(x) is not None for x in ("hy3dgen", "diffusers", "torch")}))'],
                capture_output=True, text=True, errors="replace", timeout=8,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            modules = json.loads(result.stdout) if result.returncode == 0 else {}
            p['hy3dgen'] = bool(modules.get('hy3dgen') and modules.get('torch'))
            p['direct_image_runtime'] = bool(modules.get('diffusers') and modules.get('torch'))
    except Exception:
        pass
    for probe_dir in (ROOT / "models", Path("D:/models"), Path("C:/models")):
        try:
            if probe_dir.is_dir():
                p["diffusers"] += len([d for d in probe_dir.iterdir()
                                       if d.is_dir() and (d / "model_index.json").exists()])
        except Exception:
            pass
    for name, port in (("ollama", 11434), ("strata", 8091), ("xingshu", 8090)):
        try:
            import socket
            with socket.socket() as s:
                s.settimeout(0.25)
                p[name] = s.connect_ex(("127.0.0.1", port)) == 0
        except Exception:
            pass
    try:
        import subprocess
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"],
            capture_output=True, text=True, errors="replace", timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        line = (out.stdout or "").strip().splitlines()
        if line:
            parts = [x.strip() for x in line[0].split(",")]
            p["gpu"] = parts[0]
            if len(parts) > 1:
                p["vram_gb"] = round(float(parts[1].split()[0]) / 1024, 1)
    except Exception:
        pass
    return p


# ══════════════════════════════════════════════════════════════════
# 候选路径
# ══════════════════════════════════════════════════════════════════
def _comfy_ready(p: dict, cfg: dict) -> tuple[bool, str]:
    if not p.get('comfyui'):
        return False, '未检测到 ComfyUI'
    try:
        from backend.backends.detect import probe_all
        from backend.backends.recommend import inspect_comfy_reuse
        frameworks = probe_all(comfy_dir=p['comfyui'])
        ok, note = inspect_comfy_reuse(p['comfyui'], cfg, frameworks)
        if not ok:
            return ok, note
        root = Path(p['comfyui']) / 'models'
        model = (((cfg.get('models') or {}).get('image') or {}).get('qwen21_ref') or {})
        files = [model.get(k) for k in ('checkpoint', 'clip_l', 'vae')]
        if any(not name or not any(f.is_file() and f.stat().st_size > 0
                                  for f in root.rglob(Path(name).name)) for name in files):
            return False, 'ComfyUI 模型权重为空或不可读'
        shape = root / 'checkpoints' / 'tencent' / 'Hunyuan3D-2_1'
        if any((shape / part / 'model.fp16.ckpt').stat().st_size <= 0 for part in
               ('hunyuan3d-dit-v2-1', 'hunyuan3d-vae-v2-1')):
            return False, 'ComfyUI 建模权重为空'
        return True, note
    except Exception:
        return False, '无法验证 ComfyUI 的服务、节点和权重'


def _has_weight(folder: Path) -> bool:
    try:
        return any(f.is_file() and f.stat().st_size > 0
                   for pattern in ('*.safetensors', '*.bin') for f in folder.glob(pattern))
    except OSError:
        return False


def _comfy_checkpoint(p: dict, key: str) -> str:
    """ComfyUI 的图片权重按文件名识别，不再只按固定 qwen 路径判死。"""
    if not p.get('comfyui'):
        return ''
    root = Path(p['comfyui']) / 'models' / 'checkpoints'
    if not root.is_dir():
        return ''
    groups = {
        'sdxl': ('*xl*', '*sdxl*'),
        'sd15': ('*v1-5*', '*sd15*'),
        'z_image': ('z_image*',),
        'flux': ('flux1*',),
        'flux_klein': ('*klein*',),
        'flux2_dev': ('flux2*', '*flux-2*'),
        'ssd1b': ('*ssd*', '*1b*'),
    }
    patterns = groups.get(key, ())
    if not patterns:
        return ''
    for pattern in patterns:
        for f in root.rglob(pattern):
            if f.is_file() and f.suffix.lower() in ('.safetensors', '.ckpt') and f.stat().st_size > 0:
                return f.name
    return ''


def _model_ready(kind: str, key: str, cfg: dict, p: dict, allow_comfy: bool = True) -> tuple[bool, str]:
    section = '3d' if kind == 'mesh' else kind
    mc = (((cfg.get('models') or {}).get(section) or {}).get(key) or {})
    if not isinstance(mc, dict) or not mc:
        return False, '配置里没有这个模型'
    if mc.get('cloud'):
        if not allow_comfy:
            return False, '云端模型不属于本地直连'
        ok = bool((p.get('cloud') or {}).get(kind))
        return ok, '已配置云端密钥，连接未验证' if ok else '云端没填 key'
    path = str(mc.get('path') or '')
    if path:
        folder = Path(path).expanduser()
        if not folder.is_absolute():
            folder = ROOT / folder
        if kind == 'mesh':
            if not p.get('hy3dgen'):
                return False, '推理环境未安装 hy3dgen 和 torch'
            subfolder = str(mc.get('subfolder') or 'hunyuan3d-dit-v2-0')
            vae_name = {'hunyuan3d-dit-v2-mini': 'hunyuan3d-vae-v2-mini',
                        'hunyuan3d-dit-v2-0': 'hunyuan3d-vae-v2-0'}.get(subfolder)
            if not vae_name:
                return False, '尚未验证该建模模型的运行配置'
            dit, vae = folder / subfolder, folder / vae_name
            if not all((d / 'config.yaml').is_file() and _has_weight(d) for d in (dit, vae)):
                return False, '建模配置或权重文件不完整'
        elif kind == 'image':
            if not p.get('direct_image_runtime'):
                return False, '推理环境未安装 diffusers 和 torch'
            denoiser = folder / ('unet' if (folder / 'unet').is_dir() else 'transformer')
            if not ((folder / 'model_index.json').is_file() and _has_weight(denoiser)
                    and _has_weight(folder / 'vae') and _has_weight(folder / 'text_encoder')
                    and all((d / 'config.json').is_file() for d in
                            (denoiser, folder / 'vae', folder / 'text_encoder'))
                    and (folder / 'tokenizer').is_dir() and (folder / 'scheduler').is_dir()):
                return False, '出图模型配置或权重文件不完整'
            try:
                index = json.loads((folder / 'model_index.json').read_text(encoding='utf-8'))
                if not isinstance(index, dict):
                    return False, '出图模型配置无法解析'
                if index.get('safety_checker') and not _has_weight(folder / 'safety_checker'):
                    return False, '出图模型的 safety_checker 权重不完整'
                if index.get('feature_extractor') and not (folder / 'feature_extractor' / 'preprocessor_config.json').is_file():
                    return False, '出图模型的 feature_extractor 配置不完整'
            except (OSError, ValueError, TypeError):
                return False, '出图模型配置无法解析'
        return True, f'本地文件和运行库已找到：{key}（推理待验证）'
    if not allow_comfy:
        return False, '未配置本地直连路径'
    # Only the verified Qwen + Hunyuan 2.1 combination is currently probed.
    if (kind, key) in (('image', 'qwen21_ref'), ('mesh', 'hunyuan21')):
        return _comfy_ready(p, cfg)
    if kind == 'image':
        hit = _comfy_checkpoint(p, key)
        if hit:
            return True, f'ComfyUI 权重：{hit}（服务/节点待实测）'
    return False, '未验证该模型的 ComfyUI 服务、节点及权重'


def _starter_profile(p: dict) -> dict:
    """从 recommend 里挑一个"装完能出图 + 能建模"的方案，取它的真实体积。

    不写死数字：显卡不同、已有框架不同，体积能差一倍。
    """
    fallback = {"key": "starter", "name": "下载最小方案", "gb": 14.4}
    try:
        from backend.backends.recommend import (probe_hardware, build_profiles,
                                                summarize_assets)
        from backend.backends.detect import probe_all, probe_local_diffusers
        hw = probe_hardware(str(ROOT / 'models'))
        frameworks = probe_all(comfy_dir=p.get('comfyui') or None)
        local = probe_local_diffusers([str(ROOT / 'models')])
        frameworks = [local if f.key == 'diffusers' else f for f in frameworks]
        assets = summarize_assets(frameworks)
        plans = build_profiles(hw, assets, str(ROOT / "models"))
        # 优先 starter，其次任何"同时含 image 与 mesh"的方案
        for want in ("starter", "minimal"):
            hit = next((x for x in plans if x.key == want), None)
            if hit and hit.fits:
                gb = sum(d.size_gb for d in hit.downloads)
                return {"key": hit.key, "name": hit.name, "gb": round(gb, 1)}
        for x in plans:
            kinds = {d.kind for d in x.downloads}
            if x.fits and {"image", "mesh"} <= kinds:
                return {"key": x.key, "name": x.name,
                        "gb": round(sum(d.size_gb for d in x.downloads), 1)}
    except Exception:
        pass
    return {**fallback, "gb": 0.0}


def _cached_starter_profile():
    """Use the last full scan only for the initial status display."""
    try:
        path = ROOT / 'runtime' / 'scan-cache.json'
        if path.stat().st_size > 2 * 1024 * 1024:
            return None
        data = json.loads(path.read_text(encoding='utf-8'))
        version = (ROOT / 'VERSION').read_text(encoding='utf-8-sig').strip()
        if data.get('schema') != 1 or data.get('version') != version:
            return None
        profiles = data['snapshot']['profiles']
        for key in ('starter', 'minimal'):
            for item in profiles:
                if item.get('key') == key and item.get('fits'):
                    return {'key': key, 'name': item['name'], 'gb': float(item['download_gb'])}
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        pass
    return None


def plan(use_cached=False) -> list[dict]:
    """按"最快能跑起来"排序的候选。"""
    p = _probe()
    out = []

    # ① 复用已有 ComfyUI —— 0 GB
    comfy_ok, comfy_note = _comfy_ready(p, _cfg())
    if comfy_ok:
        stages = ["image", "mesh"]
        out.append({
            "key": "reuse-comfyui", "name": "复用现有 ComfyUI",
            "gb": 0.0, "ok": True, "stages": stages,
            "how": f'{p["comfyui"]}',
            "note": comfy_note,
        })

    # ② 云端 —— 0 GB
    ck = p["cloud"]
    if any(ck.values()):
        stages = [k for k, v in (("image", ck["image"]), ("mesh", ck["mesh"])) if v]
        out.append({
            "key": "cloud", "name": "走云端 API",
            "gb": 0.0, "ok": bool(stages), "stages": stages,
            "how": "已填的 key",
            "note": "不占显存、不下权重；按量计费由云厂商收",
        })

    # ③ 本地直连（hy3dgen / diffusers 已有权重）—— 0 GB
    cfg = _cfg()
    stages_cfg = cfg.get('stages') or {}
    direct_stages = []
    for label, section in (("image", "image"), ("mesh", "3d")):
        key = (stages_cfg.get(section) or {}).get('default_model', '')
        ready, _ = _model_ready(label, key, cfg, p, allow_comfy=False)
        if ready:
            direct_stages.append(label)
    if direct_stages:
        out.append({
            "key": "reuse-direct", "name": "复用本地直连模型",
            "gb": 0.0, "ok": True,
            "stages": direct_stages,
            "how": f'hy3dgen={p["hy3dgen"]} · diffusers={p["diffusers"]} 个',
            "note": "直连模式，不需要 ComfyUI",
        })

    # ④ 最小下载 —— 体积和方案 key 都从 recommend 真实算，不写死
    if p["gpu"]:
        prof = (_cached_starter_profile() if use_cached else None) or _starter_profile(p)
        out.append({
            "key": "minimal", "name": prof["name"],
            "gb": prof["gb"], "ok": p["vram_gb"] >= 5.5 and prof["gb"] > 0,
            "stages": ["image", "mesh"], "profile": prof["key"],
            "how": f'{p["gpu"]} {p["vram_gb"]}G',
            "note": (f'要下载 {prof["gb"]:.1f} GB（出图 + 建模 + 对话全装）；'
                     "下载期间界面已经能用"),
        })

    # ⑤ 兜底：只开界面
    out.append({
        "key": "ui-only", "name": "只开界面",
        "gb": 0.0, "ok": True, "stages": [],
        "how": "不需要任何模型",
        "note": "能看界面、能聊（如果有对话服务），不能出图/建模",
    })
    # The UI displays the first usable candidate as the one-click route.
    # Keep this order consistent with auto(), putting incomplete reuse last.
    return sorted(out, key=lambda c: 0 if {'image', 'mesh'} <= set(c['stages']) else 1)


def _patch_for(key: str) -> dict:
    """每个候选对应的 config 补丁。"""
    p = _probe()
    if key in ("reuse-comfyui", "reuse-direct"):
        mode = "comfyui" if key == "reuse-comfyui" else "direct"
        patch = {"backend": {"mode": mode}}
        if key == 'reuse-comfyui':
            patch['stages'] = {'image': {'default_model': 'qwen21_ref'},
                               '3d': {'default_model': 'hunyuan21'}}
        if key == 'reuse-comfyui' and p["comfyui"]:
            patch["paths"] = {"comfyui": p["comfyui"],
                              "models": str(Path(p["comfyui"]) / "models")}
        return patch
    if key == "cloud":
        return {"backend": {"mode": "cloud"}}
    if key == "minimal":
        return {"backend": {"mode": "direct"}}
    return {}


def _merge(base: dict, patch: dict) -> dict:
    out = dict(base or {})
    for k, v in (patch or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def apply(key: str) -> dict:
    """把某个候选写进 config.json。**不下载任何东西**（下载是另一条流程）。"""
    cands = {c["key"]: c for c in plan()}
    c = cands.get(key)
    if not c:
        return {"ok": False, "error": f"没有这个路径: {key}"}
    if not c["ok"]:
        return {"ok": False, "error": f'这条路径在你这台机器上跑不动：{c["note"]}'}
    if key == "minimal":
        # 下载不在这里做（要几分钟到几十分钟），只把"要下什么"记下来，
        # 由 Studio 的安装流程去执行；这里保证界面先能用。
        return {"ok": True, "key": key, "name": c["name"],
                "need_download": True, "gb": c["gb"], "note": c["note"],
                "stages": c["stages"], "profile": c.get("profile") or "starter"}
    cfg = _cfg()
    new = _merge(cfg, _patch_for(key))
    try:
        (ROOT / "config.json").write_text(
            json.dumps(new, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as exc:
        return {"ok": False, "error": f"写配置失败: {exc}"}
    return {"ok": True, "key": key, "name": c["name"], "gb": c["gb"],
            "need_download": False, "note": c["note"], "stages": c["stages"],
            "healed": []}


def auto() -> dict:
    """优先完整方案；没有完整方案时保留配置并只开界面。"""
    cands = plan()
    tried = []
    # Prefer a complete generation path. Partial reuse remains selectable, but
    # must not hide an available complete installation plan.
    cands = sorted(cands, key=lambda c: 0 if {'image', 'mesh'} <= set(c['stages']) else 1)
    for c in cands:
        if not c["ok"]:
            tried.append({"key": c["key"], "why": "跑不动"})
            continue
        if {'image', 'mesh'} <= set(c['stages']) and c["key"] != "ui-only":
            r = apply(c["key"])
            if r.get("ok"):
                r["tried"] = tried
                return r
            tried.append({"key": c["key"], "why": r.get("error", "")})
    # 全都不行 → 界面模式
    return {"ok": True, "key": "ui-only", "name": "只开界面", "gb": 0.0,
            "need_download": False, "stages": [], "tried": tried,
            "note": "没有可用的生成后端，界面仍可用"}


# ══════════════════════════════════════════════════════════════════
# 三条链各自的就绪度
# ══════════════════════════════════════════════════════════════════
def model_ready(kind: str, key: str) -> tuple[bool, str]:
    """某个模型现在到底能不能跑。按 backend 分别判，不搞"一刀切"。"""
    return _model_ready(kind, key, _cfg(), _probe())


def usable_models(kind: str) -> list[str]:
    """这一阶段所有现在就能跑的模型 key。"""
    cfg = _cfg()
    cfg_key = "3d" if kind == "mesh" else kind
    out = []
    for key in ((cfg.get("models") or {}).get(cfg_key) or {}):
        ok, _how = model_ready(kind, key)
        if ok:
            out.append(key)
    return out


def heal_defaults() -> list[dict]:
    """把默认模型换成**这台机器上真能用**的那个。

    这是"下载完就能用"的关键一步：出厂配置里 `stages.3d.default_model`
    指向质量最好的（hunyuan21，要 7 GB 权重）；如果那台机器没下这个权重，
    用户看到的就是"建模永远失败"，而实际上 hy3dgen 的 2mini 就在本地。
    与其让人排查，不如直接把默认指到能跑的那个。
    """
    cfg = _cfg()
    changes = []
    stages = cfg.setdefault("stages", {})
    for kind, cfg_key in (("image", "image"), ("mesh", "3d")):
        cur = str((stages.get(cfg_key) or {}).get("default_model") or "")
        ok, _how = model_ready(kind, cur) if cur else (False, "未配置")
        if ok:
            continue
        usable = usable_models(kind)
        if not usable:
            continue
        # 优先挑"名字里带 mini / 小"的（省显存），否则第一个
        pick = next((k for k in usable if "mini" in k.lower()), usable[0])
        stages.setdefault(cfg_key, {})["default_model"] = pick
        changes.append({"stage": kind, "from": cur or "(空)", "to": pick,
                        "why": f"{cur or '默认'} 不可用，{pick} 可用"})
    if changes:
        try:
            (ROOT / "config.json").write_text(
                json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            return []
    return changes


def status() -> dict:
    p = _probe()
    cfg = _cfg()
    stages_cfg = cfg.get("stages") or {}
    models = cfg.get("models") or {}

    _img_key = ((stages_cfg.get("image") or {}).get("default_model") or "")
    _mesh_key = ((stages_cfg.get("3d") or {}).get("default_model") or "")
    img_ok, img_how = model_ready("image", _img_key)
    if not img_ok:
        for _alt in usable_models("image"):
            _ok, _how = model_ready("image", _alt)
            if _ok:
                img_ok, img_how = True, f"{_alt}：{_how}"
                break
    mesh_ok, mesh_how = model_ready("mesh", _mesh_key)
    chat_how = ("星枢 @ 8090" if p["xingshu"] else
                ("Strata 125B @ 8091" if p["strata"] else
                 ("Ollama @ 11434" if p["ollama"] else "没有对话服务")))
    return {
        "machine": {"gpu": p["gpu"], "vram_gb": p["vram_gb"],
                    "comfyui": p["comfyui"], "comfy3d": p["comfy3d"],
                    "hy3dgen": p["hy3dgen"], "diffusers": p["diffusers"],
                    "ollama": p["ollama"], "strata": p["strata"],
                    "xingshu": p["xingshu"], "cloud": p["cloud"]},
        "stages": {
            "chat": {"ready": p["xingshu"] or p["strata"] or p["ollama"], "how": chat_how},
            "image": {"ready": img_ok, "how": img_how},
            "mesh": {"ready": mesh_ok, "how": mesh_how},
        },
        "candidates": plan(use_cached=True),
        "mode": (cfg.get("backend") or {}).get("mode", ""),
    }
