# -*- coding: utf-8 -*-
"""配置自愈：默认模型没装就自动换成本机有的（2026-11-30 / 2026-12-04 扩）。

真机踩到两次：
1. 老配置里 `stages.3d.default_model = hunyuan21`，但 2.1 权重没装 →
   3D 落到 ComfyUI 节点 → `400 Bad Request ... /prompt`，用户看到"建模失败"。
2. 6 GB 笔记本装完 `minimal` 方案后，`models.llm.default_model` 还是出厂默认
   `qwen3.8:latest`（那台机器没有）→ 提示词扩写一路 404；`agent.provider` 还残留
   示例配置里的 `strata`（V100 专用 8091），而那台机器只有 Ollama。

这里在启动时做一次，只改这几处，其它配置不动；改完写回 config.json：
- stages.image / stages.3d 的 default_model 不可用 → 换成可用的
- models.llm.default_model 不在 Ollama 里 → 换成 Ollama 里真有的
- agent.provider=strata/tuned 但对应端口不通、而 Ollama 装着模型 → 换成 ollama
"""
from __future__ import annotations

import json
import socket
from pathlib import Path
from urllib.parse import urlsplit

from . import model_policy

ROOT = Path(__file__).resolve().parent.parent

OLLAMA_URL = "http://127.0.0.1:11434"
SKIP_LLM_HINTS = ("embed", "bge", "nomic", "minilm", "rerank")


def _total_vram_gb() -> float:
    try:
        import subprocess
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=3)
        return round(float((out.stdout or "0").strip().splitlines()[0]) / 1024, 1)
    except Exception:
        return 0.0

# SD1.5 的质量档位 CFG 表（笔记本 #25 实测：不声明的话档位只改步数，CFG 永远 7.5）。
# 放在 config.json 的 models.image.sd15.guidance_tiers —— YAML 插件用的是简版解析器，
# 不收嵌套结构，配置里是 JSON，天然支持。
SD15_GUIDANCE_TIERS = {"快速": 6.0, "标准": 7.5, "高质量": 8.0, "极致": 8.5}
# 质量档位对 CFG 的通用缩放（用于没写档位表、但 guidance ≥2 的模型）：
# 快速收一点避免过曝/条纹，高两档略加细节。z_image 这种固定 1.0 的不动。
GUIDANCE_TIER_SCALE = {"快速": 0.85, "标准": 1.0, "高质量": 1.15, "极致": 1.25}


def _port_open(host: str, port: int, timeout: float = 0.6) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def endpoint_alive(url: str) -> bool:
    """本机回环端口活着吗？非回环地址一律当作"不知道"，返回 True（不乱改）。"""
    try:
        parts = urlsplit(url or "")
    except ValueError:
        return True
    host = (parts.hostname or "").lower()
    port = parts.port
    if not host or not port or host not in ("127.0.0.1", "localhost", "::1"):
        return True
    return _port_open(host, int(port))


def ollama_models(timeout: float = 2.0) -> list[str]:
    try:
        import urllib.request
        with urllib.request.urlopen(f"{OLLAMA_URL}/api/tags", timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8", "ignore"))
        return [str((m or {}).get("name") or "") for m in (data.get("models") or []) if m]
    except Exception:
        return []


def _pick_chat_model(installed: list[str], current: str) -> str:
    norm = lambda s: (s or "").strip().lower()  # noqa: E731
    usable = [m for m in installed if not any(h in norm(m) for h in SKIP_LLM_HINTS)]
    if not usable:
        return ""
    if norm(current) in {norm(m) for m in usable}:
        return ""
    same = [m for m in usable if norm(m).split(":")[0] == norm(current).split(":")[0]]
    return (same or usable)[0]


def model_info(name: str, timeout: float = 2.5) -> dict:
    """`POST /api/show` → {params_b, thinking}；拿不到给空 dict（不要瞎猜）。"""
    if not name:
        return {}
    try:
        import urllib.request
        body = json.dumps({"model": name, "name": name}).encode("utf-8")
        req = urllib.request.Request(f"{OLLAMA_URL}/api/show", data=body,
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8", "ignore"))
    except Exception:
        return {}
    out: dict = {}
    size = str(((data.get("details") or {}).get("parameter_size")) or "").strip()
    if size.endswith("B"):
        try:
            out["params_b"] = float(size[:-1])
        except ValueError:
            pass
    caps = data.get("capabilities")
    if isinstance(caps, list):
        out["thinking"] = any("think" in str(c).lower() for c in caps)
    return out


def _small_or_no_thinking(name: str) -> bool:
    """小于 7B 或明确不支持 thinking → 别开着 think（2B 上会只吐思考、正文为空）。"""
    info = model_info(name)
    if info.get("thinking") is False:
        return True
    params = info.get("params_b")
    return isinstance(params, float) and params < 7


def _url_port(url: str) -> int:
    try:
        return int(urlsplit(url or "").port or 0)
    except (ValueError, TypeError):
        return 0


def heal(config_path: Path) -> list[str]:
    """返回做了哪些修改（空表示无需处理）。"""
    try:
        cfg = json.loads(Path(config_path).read_text(encoding="utf-8-sig"))
    except Exception:
        return []
    stages = cfg.setdefault("stages", {})
    changed: list[str] = []

    # 2026-12-11：配置是笔记本 6 GB 档（low_memory / 512 / 192），换到 ≥12 GB 卡上
    # 还按低配跑，出图和建模就永远“远看还行、近看没细节”。这里只迁移这组特征值。
    runtime = cfg.setdefault("runtime", {})
    # 2.1 权重在本机/项目 models 下时自动补 path，避免“模型入库但没路径”误报不可用。
    mesh_models = cfg.setdefault("models", {}).setdefault("3d", {})
    hy21 = mesh_models.get("hunyuan21")
    if isinstance(hy21, dict) and not hy21.get("path"):
        for cand in (ROOT / "models" / "hy3dgen" / "hunyuan3d-2",
                     Path("D:/models/hy3dgen/hunyuan3d-2")):
            if (cand / "hunyuan3d-dit-v2-0" / "model.fp16.safetensors").is_file():
                hy21.update({"path": str(cand), "subfolder": "hunyuan3d-dit-v2-0",
                             "backend": "hy3dgen"})
                changed.append(f"models.3d.hunyuan21.path: {cand}")
                break
    vram = _total_vram_gb()
    if vram >= 12 and runtime.get("low_memory") and int(runtime.get("max_image_dimension") or 0) <= 512:
        runtime["low_memory"] = False
        runtime["max_image_dimension"] = 1024
        runtime["max_3d_octree"] = max(int(runtime.get("max_3d_octree") or 0), 384 if vram < 24 else 512)
        img_stage = stages.setdefault("image", {})
        if str(img_stage.get("default_quality") or "标准") in ("", "标准"):
            img_stage["default_quality"] = "高质量"
        img_stage["hd_redraw"] = "on"
        changed.append(f"runtime: 低配档 → {vram:.0f} GB 档（图片 1024 / 3D {runtime['max_3d_octree']} / 高清重绘 on）")

    for kind, stage in (("image", "image"), ("3d", "3d")):
        node = stages.setdefault(stage, {})
        cur = (node.get("default_model") or "").strip()
        _inst = model_policy._installed(kind)   # noqa: SLF001
        rows = _inst if isinstance(_inst, dict) else {r["key"]: r for r in _inst}
        if cur and rows.get(cur, {}).get("installed"):
            continue
        # 2026-12-02：按 quality_rank 选"最强的可用模型"，而不是字典里第一个
        rank = ((cfg.get("quality_rank") or {}).get(kind) or [])
        alt = ""
        for cand in rank:
            if rows.get(cand, {}).get("installed"):
                alt = cand
                break
        alt = alt or model_policy.usable_key(kind)
        if alt and alt != cur:
            node["default_model"] = alt
            changed.append(f"{stage}: {cur or '未设置'} → {alt}")

    # ── SD1.5 档位 CFG：装了 sd15 但配置里没有档位表 → 补上（否则档位只改步数）──
    image_models = (cfg.get("models") or {}).get("image") or {}
    sd15_node = image_models.get("sd15") if isinstance(image_models, dict) else None
    if isinstance(sd15_node, dict) and not sd15_node.get("guidance_tiers"):
        sd15_node["guidance_tiers"] = dict(SD15_GUIDANCE_TIERS)
        changed.append("models.image.sd15.guidance_tiers: 补 SD1.5 档位表（快速 6 / 标准 7.5 / 高 8 / 极致 8.5）")

    # ── 其它图模型也吃档位（#54 P1）：按插件 guidance 缩放，没声明 guidance 或 <2 的不动 ──
    if isinstance(image_models, dict):
        try:
            from .plugins.spec import resolve as _resolve_plugin
            for key, node in image_models.items():
                if not isinstance(node, dict) or node.get("guidance_tiers") or key == "sd15":
                    continue
                plugin = _resolve_plugin('image', key)
                try:
                    base_guidance = float((plugin.params() if plugin else {}).get("guidance") or 0)
                except (TypeError, ValueError):
                    base_guidance = 0.0
                if base_guidance < 2.0:
                    continue            # z_image/klein 固定 1.0，不能动
                node["guidance_tiers"] = {
                    q: round(base_guidance * k, 2) for q, k in GUIDANCE_TIER_SCALE.items()
                }
                changed.append(f"models.image.{key}.guidance_tiers: 按 guidance {base_guidance} 补档位表")
        except Exception:
            pass

    # ── 新模型入库（#2026-12-05）：插件目录里有的模型，配置里没有 → 补一条 ──
    #   现场：plugins/image/ssd1b.yaml、plugins/mesh/trellis2*.yaml 早就存在，
    #   但旧 config.json 没这些 key，界面的"出图模型/建模模型"下拉永远看不到它们。
    #   只补条目，不改 stages 的默认值（默认换模型是用户的选择）。
    try:
        from .plugins.spec import resolve as _resolve_plugin  # noqa: F401
        from .plugins import spec as _spec
        registry = _spec.registry()
        for kind, stage in (("image", "image"), ("3d", "mesh")):
            bucket = cfg.setdefault("models", {}).setdefault(kind, {})
            if not isinstance(bucket, dict):
                continue
            existing = {str(k).lower() for k in bucket}
            for plugin in registry.of_kind(stage):
                if str(plugin.id).lower() in existing:
                    continue
                bucket[plugin.id] = {"pipeline": plugin.pipeline or "",
                                     "path": plugin.path or "",
                                     "repo": plugin.repo or ""}
                changed.append(f"models.{kind}.{plugin.id}: 新模型入库（插件目录里有）")
    except Exception:
        pass

    installed = ollama_models()    # ── 对话模型：配置里的名字本机没有 → 换成真有的 ──
    llm = cfg.setdefault("models", {}).setdefault("llm", {})
    cur_llm = str(llm.get("default_model") or "").strip()
    pick = _pick_chat_model(installed, cur_llm)
    if pick:
        llm["default_model"] = pick
        if not str(llm.get("fallback_model") or "").strip() or \
                str(llm.get("fallback_model")).strip() == cur_llm:
            llm["fallback_model"] = pick
        changed.append(f"llm.default_model: {cur_llm or '未设置'} → {pick}")

    # ── 2026-12-04 现场：回退模型没装 = 主模型一失手就 404，最终返回空回复 ──
    have = {m.strip().lower() for m in installed}
    default_llm = str(llm.get("default_model") or "").strip()
    fb_now = str(llm.get("fallback_model") or "").strip()
    if have and default_llm and (not fb_now or fb_now.lower() not in have):
        llm["fallback_model"] = default_llm
        changed.append(f"llm.fallback_model: {fb_now or '未设置'} → {default_llm}")

    # ── 每个模型自己的参数条目：缺了就补（否则 num_predict/温度/上下文全是代码兜底）──
    models_map = llm.setdefault("models", {})
    for name in {default_llm, str(llm.get("fallback_model") or "").strip()}:
        if not name or name in models_map:
            continue
        models_map[name] = {"num_predict": 1200, "temperature": 0.4, "num_ctx": 8192}
        changed.append(f"llm.models[{name}]: 补默认参数")
    # ── num_ctx 至少要 8192 ──
    # ★ 2026-12-04（笔记本 #54）：agent 规划提示词约 3,546 token，4096 的窗口里
    #   只剩 12% 给输出 → 输出 2 字符、JSON 解析失败；实测 8192 才稳定。
    MIN_CTX = 8192
    for name, entry in list(models_map.items()):
        if not isinstance(entry, dict):
            continue
        try:
            cur_ctx = int(entry.get("num_ctx") or 0)
        except (TypeError, ValueError):
            cur_ctx = 0
        if cur_ctx and cur_ctx < MIN_CTX:
            entry["num_ctx"] = MIN_CTX
            changed.append(f"llm.models[{name}].num_ctx: {cur_ctx} → {MIN_CTX}")
    try:
        top_ctx = int(llm.get("num_ctx") or 0)
    except (TypeError, ValueError):
        top_ctx = 0
    if top_ctx and top_ctx < MIN_CTX:
        llm["num_ctx"] = MIN_CTX
        changed.append(f"llm.num_ctx: {top_ctx} → {MIN_CTX}")

    # ── think：2B 级模型开着 think 会只吐思考、正文为空（实测 21–25 s 且空回复）──
    if default_llm and llm.get("think"):
        if _small_or_no_thinking(default_llm):
            llm["think"] = False
            entry = models_map.get(default_llm)
            if isinstance(entry, dict) and entry.get("think"):
                entry["think"] = False
            changed.append(f"llm.think: {llm.get('think') if llm.get('think') else 'false'} → false（小模型/不支持 thinking）")

    # ── Agent provider 指向本机没起的服务 → 换成 ollama（只在 Ollama 有模型时）──
    agent = cfg.setdefault("agent", {})
    prov = str(agent.get("provider") or "").strip().lower()
    if installed and prov in ("strata", "tuned"):
        url = str(agent.get("tuned_url") if prov == "tuned" else agent.get("strata_url") or "")
        if not endpoint_alive(url):
            agent["provider"] = "ollama"
            changed.append(f"agent.provider: {prov}（{url} 未监听）→ ollama")
        elif prov == "strata" and _url_port(url) == 11434:
            # strata_url 写成 Ollama 的地址 = 把"OpenAI 兼容层"当 Strata 用，
            # 能通但会去调 strata 专属的 warm/stop（本机没有），换成原生 ollama 更稳。
            agent["provider"] = "ollama"
            changed.append("agent.provider: strata（strata_url 指向 Ollama）→ ollama")

    if changed:
        try:
            Path(config_path).write_text(
                json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass
    return changed
