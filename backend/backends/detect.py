# -*- coding: utf-8 -*-
"""探测这台机器上有什么推理框架，以及它们能干什么。

铸想不该假定"用户一定装了 ComfyUI"或"一定没装 Ollama"。启动时先看一眼：

    Ollama 活着  → 对话可以直接用它，不用装任何东西
    ComfyUI 活着 → 出图/3D 走它（能用它的自定义节点和现成权重）
    都没有       → 自己装 diffusers / hy3dgen，用直连模式

探测必须是**快且无副作用**的：只发 GET、超时 2 秒、绝不拉起任何服务。
结果给 `backend/backends/hybrid.py` 做路由决策，也给 `tools/doctor.py` 展示。
"""
from __future__ import annotations

import json
import socket
import re
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

TIMEOUT = 2.5
UA = "forgeform-detect/1.0"


@dataclass
class Framework:
    key: str                      # ollama / comfyui / llama / vllm / lmstudio / diffusers / hy3dgen
    label: str
    alive: bool = False
    url: str = ""
    models: list[str] = field(default_factory=list)
    caps: set[str] = field(default_factory=set)      # text / image / mesh / video
    detail: str = ""
    note: str = ""

    def has(self, cap: str) -> bool:
        return self.alive and cap in self.caps

    def to_dict(self) -> dict:
        return {"key": self.key, "label": self.label, "alive": self.alive, "url": self.url,
                "models": self.models[:12], "model_count": len(self.models), "caps": sorted(self.caps),
                "detail": self.detail, "note": self.note}


# ────────────────────────────────────────────────────────────────
# 基础
# ────────────────────────────────────────────────────────────────
def _get_json(url: str, timeout: float = TIMEOUT):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "ignore"))


def _port_open(host: str, port: int, timeout: float = 0.6) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


_SCAN_CACHE: dict[str, dict[str, list[str]]] = {}


def _scan_model_dir(comfy: Path) -> dict[str, list[str]]:
    """扫 ComfyUI 的 models 目录，判断它到底有没有能用的权重。

    ⚠️ **必须缓存**：`D:\\ComfyUI-New\\models` 有 240 GB、几千个文件，rglob 一遍要 13 秒。
    而 `probe_all` 会为 8188 / 8189 各扫一次 —— 实测 27 秒，把启动拖到不可用。
    同一目录在一个进程里扫一次就够（模型目录不会在启动过程中变）。
    """
    key = str(Path(comfy).resolve()).lower()
    hit = _SCAN_CACHE.get(key)
    if hit is not None:
        return hit

    out = {"image": [], "mesh": [], "vae": []}
    subs = {
        "image": ("checkpoints", "diffusion_models", "unet"),
        "vae": ("vae",),
        "mesh": ("3d",),
    }
    for kind, names in subs.items():
        for n in names:
            d = comfy / "models" / n
            if not d.exists():
                continue
            for f in d.rglob("*"):
                if f.is_file() and f.suffix.lower() in (".safetensors", ".ckpt", ".gguf", ".bin"):
                    if kind == "image" and "hunyuan3d-2_1" in str(f).lower():
                        continue
                    out[kind].append(f.name)
    # 3D-Pack 的权重常放在自己的目录里
    custom_nodes = comfy / "custom_nodes"
    packs = [p for p in custom_nodes.iterdir() if p.is_dir() and p.name.lower().startswith('comfyui-3d-pack')] if custom_nodes.is_dir() else []
    if packs:
        shape = comfy / "models" / "checkpoints" / "tencent" / "Hunyuan3D-2_1"
        shape_weights = [shape / part / "model.fp16.ckpt" for part in
                         ("hunyuan3d-dit-v2-1", "hunyuan3d-vae-v2-1")]
        if all(p.is_file() for p in shape_weights):
            out["mesh"].append("Hunyuan3D-2.1")
        for pack in packs:
            for f in pack.rglob("*.ckpt"):
                if f.is_file():
                    out["mesh"].append(f.name)

    _SCAN_CACHE[key] = out
    return out


# ────────────────────────────────────────────────────────────────
# 各家探测
# ────────────────────────────────────────────────────────────────
def probe_ollama(host: str = "127.0.0.1", port: int = 11434) -> Framework:
    fw = Framework("ollama", "Ollama", url=f"http://{host}:{port}")
    if not _port_open(host, port):
        return fw
    try:
        data = _get_json(f"{fw.url}/api/tags")
        fw.models = [m.get("name", "") for m in (data.get("models") or [])]
        fw.alive = True
        fw.caps = {"text"}
        fw.detail = f"{len(fw.models)} 个模型"
    except Exception as exc:
        fw.note = f"端口通但读不到模型列表: {type(exc).__name__}"
    return fw


def probe_openai_compat(key: str, label: str, host: str, port: int) -> Framework:
    """llama.cpp / vLLM / LM Studio / 任何 OpenAI 兼容端点。"""
    fw = Framework(key, label, url=f"http://{host}:{port}/v1")
    if not _port_open(host, port):
        return fw
    try:
        data = _get_json(f"{fw.url}/models")
        fw.models = [m.get("id", "") for m in (data.get("data") or [])]
        fw.alive = True
        fw.caps = {"text"}
        fw.detail = f"{len(fw.models)} 个模型"
    except Exception as exc:
        fw.note = f"端口通但 /v1/models 不可用: {type(exc).__name__}"
    return fw


def guess_comfy_dir() -> str:
    """猜 ComfyUI 装在哪。

    ★ 2026-11-15：`studio.py` 的 scan 和 `tools/setup.py` 之前都只看
    `--comfy-dir` / `COMFYUI_DIR`，两个都没给就当"没装 ComfyUI"。
    结果：机器上明明有 240 GB 权重，UI 却推荐"下载 22.96 GB"的方案。
    这个函数被两条路径共用，避免再各修一遍。

    判定标准：目录里有 main.py 且 models/ 是目录（防「空壳目录」误判）。
    """
    import os
    from pathlib import Path

    cands: list[str] = []
    env = os.environ.get("COMFYUI_DIR", "").strip()
    if env:
        cands.append(env)
    for drive in ("C:", "D:", "E:", "F:", "G:"):
        for name in ("ComfyUI", "ComfyUI-New", "ComfyUI_windows_portable",
                     "comfyui", "ComfyUI-new", "ComfyUI-new2"):
            cands.append(os.path.join(drive + os.sep, name))
    for parent in (Path.home(), Path.home() / "Desktop",
                   Path.home() / "Documents"):
        for name in ("ComfyUI", "ComfyUI-New", "ComfyUI_windows_portable"):
            cands.append(str(parent / name))
    for c in cands:
        try:
            if (Path(c) / "main.py").is_file() and (Path(c) / "models").is_dir():
                return c
        except OSError:
            continue
    return ""


def probe_comfyui(host: str = "127.0.0.1", port: int = 8188,
                  comfy_dir: str | Path | None = None) -> Framework:
    fw = Framework("comfyui", "ComfyUI", url=f"http://{host}:{port}")
    if not _port_open(host, port):
        return fw
    try:
        stats = _get_json(f"{fw.url}/system_stats")
        fw.alive = True
        devs = stats.get("devices") or []
        if devs:
            d = devs[0]
            vram = (d.get("vram_total") or 0) / 1024 ** 3
            fw.detail = f"{d.get('name', '?')}" + (f"，{vram:.0f}G" if vram else "")
    except Exception as exc:
        fw.note = f"端口通但 /system_stats 失败: {type(exc).__name__}"
        return fw

    if comfy_dir:
        comfy = Path(comfy_dir)
        found = _scan_model_dir(comfy)
        if found["image"]:
            fw.caps.add("image")
        if found["mesh"]:
            fw.caps.add("mesh")
        node_dir = comfy / "custom_nodes"
        has_pack = node_dir.is_dir() and any(p.is_dir() and p.name.lower().startswith('comfyui-3d-pack') for p in node_dir.iterdir())
        bits = [f"候选权重文件 {len(found['image'])}", f"VAE {len(found['vae'])}"]
        if has_pack:
            bits.append("3D-Pack 已装")
        fw.models = found["image"]
        fw.detail = (fw.detail + " · " if fw.detail else "") + "，".join(bits)
    else:
        # A listening service is not evidence that weights or 3D nodes exist.
        try:
            info = _get_json(f"{fw.url}/object_info")
            for node in ("CheckpointLoaderSimple", "UNETLoader", "UnetLoaderGGUF"):
                required = info.get(node, {}).get("input", {}).get("required", {})
                for value in required.values():
                    if isinstance(value, list) and value and isinstance(value[0], list):
                        fw.models.extend(str(x) for x in value[0])
            if fw.models:
                fw.caps.add("image")
            fw.note = "已读取服务模型清单；3D 需提供模型目录以确认权重"
        except Exception:
            fw.note = "服务在线，但无法确认模型权重"

    return fw


def _diffusers_complete(path: Path, index: dict) -> tuple[bool, list[str]]:
    """Check required component directories and weight shards without loading weights."""
    missing = []
    weighted = 0
    weight_components = ('unet', 'vae', 'transformer', 'text_encoder', 'image_encoder',
                         'safety_checker', 'prior', 'decoder', 'controlnet')
    for name, component in index.items():
        if name.startswith('_') or not isinstance(component, list) or len(component) != 2 or not all(component):
            continue
        folder = path / name
        if not folder.is_dir():
            missing.append(name)
            continue
        if not any(name == prefix or name.startswith(prefix + '_') for prefix in weight_components):
            if not any(f.is_file() and f.stat().st_size > 0 for f in folder.iterdir()):
                missing.append(name)
            continue
        weighted += 1
        weight_files = [f for f in folder.iterdir() if f.is_file() and f.suffix.lower() in ('.bin', '.safetensors', '.gguf') and f.stat().st_size > 0]
        shard_indexes = list(folder.glob('*.index.json'))
        complete_index = False
        for shard_index in shard_indexes:
            try:
                mapping = json.loads(shard_index.read_text(encoding='utf-8')).get('weight_map') or {}
                shard_names = set(mapping.values())
                if shard_names and all((folder / f).is_file() and (folder / f).stat().st_size > 0 for f in shard_names):
                    complete_index = True
                    break
            except (OSError, ValueError, TypeError):
                continue
        # Individual shard files are not complete models by themselves.
        unsharded = [f for f in weight_files if not re.search(r'-\d{5}-of-\d{5}\.', f.name)]
        if not unsharded and not complete_index:
            missing.append(name + ' 权重/分片')
    if not weighted:
        missing.append('模型组件')
    return not missing, missing


def probe_local_diffusers(extra_roots: list[str | Path] | None = None) -> Framework:
    """扫本地有哪些 diffusers 格式模型（有 model_index.json 的目录）。

    ⚠️ 用 os.walk + 深度剪枝，不用 rglob —— rglob 会把每个子目录都走完，
    在 `~/.cache/huggingface` + `D:/models`（几十 GB）上一趟要 15 秒以上，
    而 `probe_all` 会调它，启动就被拖住。限制到 4 层，跳过明显的缓存目录。
    """
    import os as _os

    fw = Framework("diffusers", "本地 diffusers 模型")
    roots = [Path.home() / ".cache" / "huggingface", Path("D:/models"), Path("D:/hf-cache")]
    for r in extra_roots or []:
        roots.insert(0, Path(r))

    SKIP = {"blobs", "snapshots", ".locks", "node_modules", "site-packages", "__pycache__",
            ".git", ".cache"}
    found = []
    incomplete = []
    visited = set()
    for root in roots:
        if not root.exists():
            continue
        try:
            for dirpath, dirnames, filenames in _os.walk(root):
                depth = dirpath[len(str(root)):].count(_os.sep)
                if depth >= 4:
                    dirnames[:] = []
                    continue
                dirnames[:] = [d for d in dirnames if d not in SKIP]
                if "model_index.json" in filenames:
                    try:
                        key = str(Path(dirpath).resolve()).lower()
                        if key in visited:
                            continue
                        visited.add(key)
                        idx = json.loads(Path(dirpath, "model_index.json").read_text(encoding="utf-8"))
                        complete, missing = _diffusers_complete(Path(dirpath), idx)
                        if complete:
                            found.append((Path(dirpath), idx.get("_class_name", "?")))
                        else:
                            incomplete.append((Path(dirpath), missing))
                    except Exception:
                        pass
        except Exception:
            continue

    fw.models = [f"{cls} @ {p}" for p, cls in found[:12]]
    fw.alive = bool(found)
    if incomplete:
        fw.note = f"{len(incomplete)} 个模型目录缺少组件或分片，未计为可用"
    if found:
        fw.caps = {"image"}
        fw.detail = f"{len(found)} 个"
    return fw


def probe_hy3dgen() -> Framework:
    """只看包在不在，**不 import 子模块**。

    ⚠️ `from hy3dgen.shapegen import ...` 会连锁 import torch。
    torch 首次 import 在这台机器上要 10–20 秒（加载 CUDA 库、初始化 CUDA context），
    而 `probe_all` 是在 `Pipeline.__init__` 里调的 —— 于是启动被拖到 20 秒，
    连"初始化很快"的测试都会超时（实测 verify 的 warmup_deduped 就是这么红的）。
    用 find_spec 判断存在性，代价是毫秒级。
    """
    import importlib.util as _u

    fw = Framework("hy3dgen", "hy3dgen（Hunyuan3D Python 包）")
    try:
        if _u.find_spec("hy3dgen") is None:
            return fw
        fw.alive = True
        fw.caps = {"mesh"}
        mods = []
        if _u.find_spec("hy3dgen.shapegen") is not None:
            mods.append("shapegen")
        if _u.find_spec("hy3dgen.texgen") is not None:
            mods.append("texgen")
        fw.detail = "已安装" + (f"（{' + '.join(mods)}）" if mods else "")
    except Exception:
        pass
    return fw


def probe_all(comfy_dir: str | Path | None = None,
              hosts: list[str] | None = None) -> list[Framework]:
    """把能探的都探一遍。返回按固定顺序排好的清单。

    ⚠️ 必须**并发**探。串行时每个不通的端口要等 0.6 秒连接超时，
    8 个端点就是 5 秒起步 —— 而 `HybridBackend.__init__` 会调这个，
    于是 `Pipeline()` 初始化变成 5–10 秒，把依赖"初始化很快"的测试拖红
    （实测：干净 clone 里 `verify.py` 的 warmup_deduped 就是因此失败）。
    """
    from concurrent.futures import ThreadPoolExecutor

    hosts = hosts or ["127.0.0.1"]
    tasks: list = []          # 保持顺序，结果按这个顺序返回

    def _add(fn):
        tasks.append(fn)

    def _comfy(h, port, label):
        def run():
            fw = probe_comfyui(h, port, comfy_dir)
            if port != 8188:
                fw.key = f"comfyui-{port}"
                fw.label = f"ComfyUI ({port})"
            return fw
        return run

    for h in hosts:
        if h == "127.0.0.1":
            _add(lambda h=h: probe_ollama(h, 11434))
            _add(_comfy(h, 8188, None))
            # 双卡时的第二个实例。key 要区分开 —— 都叫 comfyui 的话，
            # 8189 没起时会把它塞进字典覆盖掉 8188 的活实例（踩过）。
            _add(_comfy(h, 8189, None))
        _add(lambda h=h: probe_openai_compat(f"llama-{h}", "llama.cpp", h, 8080))
        _add(lambda h=h: probe_openai_compat(f"llama8091-{h}", "llama.cpp (8091)", h, 8091))
        # 星枢（铸想自建 ff-llm）默认端口 8090；没有它时仍可回退 Ollama。
        _add(lambda h=h: probe_openai_compat(f"xingshu-{h}", "星枢 XingShu", h, 8090))
        _add(lambda h=h: probe_openai_compat(f"vllm-{h}", "vLLM", h, 8000))
        _add(lambda h=h: probe_openai_compat(f"lmstudio-{h}", "LM Studio", h, 1234))

    _add(lambda: probe_local_diffusers([comfy_dir] if comfy_dir else None))
    _add(probe_hy3dgen)

    out: list = [None] * len(tasks)
    with ThreadPoolExecutor(max_workers=min(12, len(tasks) or 1)) as ex:
        futures = {ex.submit(fn): i for i, fn in enumerate(tasks)}
        for fut, i in futures.items():
            try:
                out[i] = fut.result()
            except Exception as exc:
                out[i] = Framework(key="error", label="探测失败", note=str(exc)[:120])
    return [f for f in out if f is not None]


# ────────────────────────────────────────────────────────────────
# 路由建议
# ────────────────────────────────────────────────────────────────
CAP_NAMES = {"text": "对话", "image": "出图", "mesh": "建模", "video": "视频"}


def recommend(frameworks: list[Framework]) -> dict[str, str]:
    """每个阶段该用哪个后端。返回 {"image": "comfyui", "mesh": "direct", "text": "ollama"}。

    优先级（每种能力）：
      出图/建模：ComfyUI 优先（有现成权重、节点生态）→ 直连
      对话：Ollama → llama.cpp/vLLM/LM Studio → 关掉（纯规则）
    """
    pick: dict[str, str] = {}

    # 出图 / 建模
    comfy = next((f for f in frameworks if f.key == "comfyui" and f.alive), None)
    if comfy and "image" in comfy.caps:
        pick["image"] = "comfyui"
    elif next((f for f in frameworks if f.key == "diffusers" and f.alive), None):
        pick["image"] = "direct"

    if comfy and "mesh" in comfy.caps:
        pick["mesh"] = "comfyui"
    elif next((f for f in frameworks if f.key == "hy3dgen" and f.alive), None):
        pick["mesh"] = "direct"

    # 对话
    if next((f for f in frameworks if f.key == "ollama" and f.alive), None):
        pick["text"] = "ollama"
    elif next((f for f in frameworks if f.key.startswith("llama") and f.alive), None):
        pick["text"] = "openai"
    elif next((f for f in frameworks if f.key.startswith(("vllm", "lmstudio")) and f.alive), None):
        pick["text"] = "openai"
    else:
        pick["text"] = "off"
    return pick


def describe(frameworks: list[Framework]) -> str:
    lines = []
    for f in frameworks:
        if not f.alive:
            continue
        caps = "、".join(CAP_NAMES.get(c, c) for c in sorted(f.caps)) or "?"
        lines.append(f"  ✓ {f.label:<22} {f.url:<26} 能: {caps}"
                     + (f"  （{f.detail}）" if f.detail else ""))
    # 端口不通但对用户有意义的（比如本机没装 hy3dgen）
    for f in frameworks:
        if not f.alive and f.key in ("hy3dgen", "diffusers"):
            lines.append(f"  · {f.label:<22} 未安装/未发现")
    return "\n".join(lines) if lines else "  （没探测到任何推理框架）"


def inspect_configured(config: dict) -> list[dict]:
    """Check the active defaults against the actual service registry, without loading models."""
    ports = config.get("comfyui_ports") or {}
    mode = (config.get("backend") or {}).get("mode", "comfyui")
    checks = []
    registries = {}

    for stage, label in (("image", "出图"), ("3d", "建模"), ("video", "视频")):
        key = ((config.get("stages") or {}).get(stage) or {}).get("default_model")
        key = key or (config.get("generation") or {}).get(f"default_{stage}_model")
        if not key:
            continue
        model = ((config.get("models") or {}).get(stage) or {}).get(key, {})
        detail = "权重和节点在服务中可见，尚未加载"
        if mode == "direct":
            path = model.get("path")
            if stage == "video":
                detail = "直连后端不支持视频"
            elif path and Path(path).is_dir():
                location = Path(path)
                if stage == "image":
                    try:
                        index = json.loads((location / "model_index.json").read_text(encoding="utf-8"))
                        complete, missing = _diffusers_complete(location, index)
                        detail = ("Diffusers 组件齐备；尚未验证加载" if complete
                                  else "缺组件或分片：" + "、".join(missing))
                    except (OSError, ValueError, AttributeError):
                        detail = "无法读取 Diffusers model_index.json"
                else:
                    detail = f"本地目录存在：{path}；尚未验证权重和加载"
            else:
                detail = "未找到配置的本地模型目录"
        else:
            port = ports.get("image", 8188) if stage == "image" else ports.get("media", 8189)
            url = f"http://127.0.0.1:{port}"
            if url not in registries:
                try:
                    registries[url] = _get_json(url + "/object_info", timeout=8)
                except Exception:
                    registries[url] = None
            nodes = registries[url]
            if nodes is None:
                detail = f"无法读取服务节点：{url}"
            else:
                try:
                    from backend.comfy_client import ComfyUIClient
                    workflow = ComfyUIClient(config).build_workflow(stage, {"model_config": model, "seed": 0})["prompt"]
                    missing_nodes = set()
                    missing_weights = set()
                    for node in workflow.values():
                        kind = node["class_type"]
                        if kind not in nodes:
                            missing_nodes.add(kind)
                            continue
                        schema = nodes[kind].get("input", {})
                        fields = {**schema.get("required", {}), **schema.get("optional", {})}
                        for name, value in node.get("inputs", {}).items():
                            if not isinstance(value, str) or not value.lower().endswith(
                                (".safetensors", ".ckpt", ".gguf", ".bin", ".pth", ".pt")
                            ):
                                continue
                            spec = fields.get(name, [])
                            if spec and isinstance(spec[0], list) and value not in spec[0]:
                                missing_weights.add(value)
                    issues = []
                    if missing_nodes:
                        issues.append("缺节点：" + "、".join(sorted(missing_nodes)))
                    if missing_weights:
                        issues.append("服务未列出权重：" + "、".join(sorted(missing_weights)))
                    if issues:
                        detail = "；".join(issues)
                    elif key == "hunyuan21":
                        detail = "工作流节点在服务中可见；ShapeGen 组件需另外核对"
                    else:
                        detail = "工作流节点和服务可枚举权重已核对；尚未加载"
                except (ImportError, ValueError, TypeError, KeyError) as exc:
                    detail = f"无法构建默认工作流：{exc}"
            if mode == "auto":
                detail = "ComfyUI 路线检查：" + detail
        checks.append({"stage": label, "model": key, "detail": detail})

    agent = config.get("agent") or {}
    provider = agent.get("provider", "ollama")
    if not agent.get("enabled", True) or provider == "off":
        detail = "本地模型对话已关闭"
    elif provider in {"strata", "ollama"}:
        url = (agent.get("strata_url") or "http://127.0.0.1:8091/v1") if provider == "strata" else "http://127.0.0.1:11434"
        model = agent.get("strata_model") if provider == "strata" else (
            ((config.get("models") or {}).get("llm") or {}).get("default_model")
        )
        endpoint = "/models" if provider == "strata" else "/api/tags"
        try:
            data = _get_json(url.rstrip("/") + endpoint)
            names = {item.get("id") if provider == "strata" else item.get("name")
                     for item in data.get("data" if provider == "strata" else "models", [])}
            detail = "已找到配置模型" if model in names else f"服务未列出配置模型：{model or '未配置'}"
        except Exception:
            detail = f"无法读取配置服务的模型列表：{url}"
    else:
        detail = "此对话后端没有模型列表检查"
    checks.append({"stage": "对话", "model": provider, "detail": detail})
    return checks
