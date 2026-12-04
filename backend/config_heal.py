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

OLLAMA_URL = "http://127.0.0.1:11434"
SKIP_LLM_HINTS = ("embed", "bge", "nomic", "minilm", "rerank")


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

    installed = ollama_models()
    # ── 对话模型：配置里的名字本机没有 → 换成真有的 ──
    llm = cfg.setdefault("models", {}).setdefault("llm", {})
    cur_llm = str(llm.get("default_model") or "").strip()
    pick = _pick_chat_model(installed, cur_llm)
    if pick:
        llm["default_model"] = pick
        if not str(llm.get("fallback_model") or "").strip() or \
                str(llm.get("fallback_model")).strip() == cur_llm:
            llm["fallback_model"] = pick
        changed.append(f"llm.default_model: {cur_llm or '未设置'} → {pick}")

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
