# -*- coding: utf-8 -*-
"""Agent 云端 API 连接：OpenAI 兼容端点 → 云端模型规划，工具仍在本地执行。"""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config.json"
KEY_ENV = "FORGEFORM_LLM_KEY"


def _load() -> dict:
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8-sig"))
    except Exception:
        return {}


def _save(cfg: dict) -> None:
    if CONFIG.is_file():
        shutil.copy2(CONFIG, CONFIG.with_suffix(".json.bak-cloud"))
    CONFIG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def status() -> dict:
    cfg = _load()
    rc = ((cfg.get("models") or {}).get("llm") or {}).get("remote") or {}
    agent = cfg.get("agent") or {}
    try:
        from . import secrets as S
        has_key = bool(S.get_secret(KEY_ENV))
    except Exception:
        has_key = False
    return {
        "ok": True,
        "provider": agent.get("provider") or "",
        "base_url": rc.get("base_url") or "",
        "model": rc.get("model") or "",
        "api_key_env": rc.get("api_key_env") or KEY_ENV,
        "has_key": has_key,
        "remote_ready": bool(rc.get("base_url") and rc.get("model")),
        "local_tools": "image/3d/office/website",
    }


def configure(base_url: str, model: str, api_key: str = "", *, activate: bool = True) -> dict:
    base = str(base_url or "").strip().rstrip("/")
    model = str(model or "").strip()
    if not base or not model:
        return {"ok": False, "error": "base_url 和 model 必填"}
    cfg = _load()
    llm = cfg.setdefault("models", {}).setdefault("llm", {})
    remote = llm.setdefault("remote", {})
    remote.update({"base_url": base, "model": model, "api_key_env": KEY_ENV,
                   "timeout": int(remote.get("timeout") or 120)})
    if api_key:
        try:
            from . import secrets as S
            S.put_secret(KEY_ENV, str(api_key))
        except Exception as exc:                              # noqa: BLE001
            return {"ok": False, "error": f"密钥保存失败：{exc}"}
    if activate:
        cfg.setdefault("agent", {})["provider"] = "remote"
    _save(cfg)
    try:
        from . import describer
        describer.reload_config()
    except Exception:
        pass
    return {"ok": True, **status()}


def use_local(provider: str = "openai") -> dict:
    cfg = _load()
    cfg.setdefault("agent", {})["provider"] = provider or "ollama"
    _save(cfg)
    try:
        from . import describer
        describer.reload_config()
    except Exception:
        pass
    return {"ok": True, **status()}


def probe(timeout: int = 30) -> dict:
    """用最小请求验证云端端点；工具仍由本地执行。"""
    from . import describer
    if not describer.remote_ready():
        return {"ok": False, "error": "未配置 base_url/model"}
    t0 = time.time()
    out = describer._call_remote("只回复 OK", timeout=timeout, json_mode=False)
    return {"ok": bool(out), "seconds": round(time.time() - t0, 2),
            "reply": (out or "")[:120],
            "error": "" if out else "云端无响应或鉴权失败"}
