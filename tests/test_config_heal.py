# -*- coding: utf-8 -*-
"""配置自愈：把"指向本机不存在的模型/服务"的配置校正回来。

现场（2026-12-04，6 GB 笔记本）装完 minimal 后：
    models.llm.default_model = qwen3.8:latest   （本机只有 qwen3.5:2b-q4_K_M）
    agent.provider          = strata            （strata_url 指向 11434，v1 兼容层）
→ 提示词扩写一路 404，Agent 也可能打到一个没起的服务。
"""
from __future__ import annotations

import json

from backend import config_heal


def _write(tmp_path, cfg):
    path = tmp_path / "config.json"
    path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    return path


def _base():
    return {
        "stages": {"image": {"default_model": "sd15"}, "3d": {"default_model": "hunyuan_mini"}},
        "models": {"llm": {"default_model": "qwen3.8:latest", "fallback_model": "qwen3.8:latest"}},
        "agent": {"provider": "strata", "strata_url": "http://127.0.0.1:8091/v1"},
    }


def _stub_installed(monkeypatch):
    data = {"image": {"sd15": {"key": "sd15", "installed": True}},
            "3d": {"hunyuan_mini": {"key": "hunyuan_mini", "installed": True}}}
    monkeypatch.setattr(config_heal.model_policy, "_installed", lambda kind: data.get(kind, {}))


def test_heals_llm_default_to_an_installed_model(tmp_path, monkeypatch):
    _stub_installed(monkeypatch)
    monkeypatch.setattr(config_heal, "ollama_models", lambda timeout=2.0: ["qwen3.5:2b-q4_K_M"])
    monkeypatch.setattr(config_heal, "endpoint_alive", lambda url: True)
    cfg = _base()
    changes = config_heal.heal(_write(tmp_path, cfg))
    saved = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    assert saved["models"]["llm"]["default_model"] == "qwen3.5:2b-q4_K_M"
    assert saved["models"]["llm"]["fallback_model"] == "qwen3.5:2b-q4_K_M"
    assert any("llm.default_model" in c for c in changes)


def test_keeps_llm_default_when_installed(tmp_path, monkeypatch):
    _stub_installed(monkeypatch)
    monkeypatch.setattr(config_heal, "ollama_models", lambda timeout=2.0: ["qwen3.8:latest"])
    monkeypatch.setattr(config_heal, "endpoint_alive", lambda url: True)
    cfg = _base()
    config_heal.heal(_write(tmp_path, cfg))
    saved = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    assert saved["models"]["llm"]["default_model"] == "qwen3.8:latest"


def test_strata_with_dead_port_falls_back_to_ollama(tmp_path, monkeypatch):
    _stub_installed(monkeypatch)
    monkeypatch.setattr(config_heal, "ollama_models", lambda timeout=2.0: ["qwen3.5:2b-q4_K_M"])
    monkeypatch.setattr(config_heal, "endpoint_alive", lambda url: False)
    cfg = _base()
    changes = config_heal.heal(_write(tmp_path, cfg))
    saved = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    assert saved["agent"]["provider"] == "ollama"
    assert any("agent.provider" in c for c in changes)


def test_strata_untouched_when_endpoint_alive(tmp_path, monkeypatch):
    _stub_installed(monkeypatch)
    monkeypatch.setattr(config_heal, "ollama_models", lambda timeout=2.0: ["qwen3.5:2b-q4_K_M"])
    monkeypatch.setattr(config_heal, "endpoint_alive", lambda url: True)
    cfg = _base()
    config_heal.heal(_write(tmp_path, cfg))
    saved = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    assert saved["agent"]["provider"] == "strata"


def test_no_ollama_models_means_no_guessing(tmp_path, monkeypatch):
    _stub_installed(monkeypatch)
    monkeypatch.setattr(config_heal, "ollama_models", lambda timeout=2.0: [])
    monkeypatch.setattr(config_heal, "endpoint_alive", lambda url: False)
    cfg = _base()
    config_heal.heal(_write(tmp_path, cfg))
    saved = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    assert saved["models"]["llm"]["default_model"] == "qwen3.8:latest"
    assert saved["agent"]["provider"] == "strata"


def test_strata_pointing_at_ollama_is_normalised(tmp_path, monkeypatch):
    """现场配置：provider=strata 但 strata_url 是 Ollama 的 11434 —— 换成 ollama。"""
    _stub_installed(monkeypatch)
    monkeypatch.setattr(config_heal, "ollama_models", lambda timeout=2.0: ["qwen3.5:2b-q4_K_M"])
    monkeypatch.setattr(config_heal, "endpoint_alive", lambda url: True)
    cfg = _base()
    cfg["agent"]["strata_url"] = "http://127.0.0.1:11434/v1"
    changes = config_heal.heal(_write(tmp_path, cfg))
    saved = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    assert saved["agent"]["provider"] == "ollama"
    assert any("指向 Ollama" in c for c in changes)


def test_fallback_model_is_replaced_when_not_installed(tmp_path, monkeypatch):
    """现场直接原因：fallback 指向没装的 gpt-oss:20b → 主模型一空就 404 → 空回复。"""
    _stub_installed(monkeypatch)
    monkeypatch.setattr(config_heal, "ollama_models", lambda timeout=2.0: ["qwen3.5:2b-q4_K_M"])
    monkeypatch.setattr(config_heal, "endpoint_alive", lambda url: True)
    monkeypatch.setattr(config_heal, "model_info", lambda name, timeout=2.5: {"params_b": 2.0})
    cfg = _base()
    cfg["models"]["llm"]["fallback_model"] = "gpt-oss:20b"
    changes = config_heal.heal(_write(tmp_path, cfg))
    saved = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    assert saved["models"]["llm"]["fallback_model"] == "qwen3.5:2b-q4_K_M"
    assert any("fallback_model" in c for c in changes)


def test_missing_model_entry_gets_default_params(tmp_path, monkeypatch):
    _stub_installed(monkeypatch)
    monkeypatch.setattr(config_heal, "ollama_models", lambda timeout=2.0: ["qwen3.5:2b-q4_K_M"])
    monkeypatch.setattr(config_heal, "endpoint_alive", lambda url: True)
    monkeypatch.setattr(config_heal, "model_info", lambda name, timeout=2.5: {"params_b": 2.0})
    cfg = _base()
    config_heal.heal(_write(tmp_path, cfg))
    saved = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    entry = saved["models"]["llm"]["models"]["qwen3.5:2b-q4_K_M"]
    assert entry["num_predict"] >= 1024 and entry["num_ctx"] >= 4096


def test_think_forced_off_for_small_model(tmp_path, monkeypatch):
    _stub_installed(monkeypatch)
    monkeypatch.setattr(config_heal, "ollama_models", lambda timeout=2.0: ["qwen3.5:2b-q4_K_M"])
    monkeypatch.setattr(config_heal, "endpoint_alive", lambda url: True)
    monkeypatch.setattr(config_heal, "model_info", lambda name, timeout=2.5: {"params_b": 1.9})
    cfg = _base()
    cfg["models"]["llm"]["think"] = "low"
    changes = config_heal.heal(_write(tmp_path, cfg))
    saved = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    assert saved["models"]["llm"]["think"] is False
    assert any("think" in c for c in changes)


def test_think_kept_for_big_model(tmp_path, monkeypatch):
    _stub_installed(monkeypatch)
    monkeypatch.setattr(config_heal, "ollama_models", lambda timeout=2.0: ["qwen3.5:27b-q4_K_M"])
    monkeypatch.setattr(config_heal, "endpoint_alive", lambda url: True)
    monkeypatch.setattr(config_heal, "model_info", lambda name, timeout=2.5: {"params_b": 27.0, "thinking": True})
    cfg = _base()
    cfg["models"]["llm"].update({"default_model": "qwen3.5:27b-q4_K_M", "think": "low"})
    config_heal.heal(_write(tmp_path, cfg))
    saved = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    assert saved["models"]["llm"]["think"] == "low"


def test_num_ctx_is_raised_to_8192(tmp_path, monkeypatch):
    """#54 P0：agent 规划提示词约 3.5k token，4096 窗口只剩 12% 给输出 → 空回复。"""
    _stub_installed(monkeypatch)
    monkeypatch.setattr(config_heal, "ollama_models", lambda timeout=2.0: ["qwen3.5:2b-q4_K_M"])
    monkeypatch.setattr(config_heal, "endpoint_alive", lambda url: True)
    cfg = _base()
    cfg["models"]["llm"]["models"] = {"qwen3.5:2b-q4_K_M": {"num_ctx": 4096}}
    changes = config_heal.heal(_write(tmp_path, cfg))
    saved = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    assert saved["models"]["llm"]["models"]["qwen3.5:2b-q4_K_M"]["num_ctx"] == 8192
    assert any("num_ctx" in c for c in changes)


def test_generic_guidance_tiers_skip_fixed_guidance_models(tmp_path, monkeypatch):
    """#54 P1：flux 这类按 guidance 缩放补档位；z_image 固定 1.0 不许动。"""
    _stub_installed(monkeypatch)
    monkeypatch.setattr(config_heal, "ollama_models", lambda timeout=2.0: [])
    cfg = _base()
    cfg.setdefault("models", {}).setdefault("image", {}).update(
        {"flux": {"path": "x"}, "z_image": {"path": "y"}})
    config_heal.heal(_write(tmp_path, cfg))
    saved = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    flux_tiers = saved["models"]["image"]["flux"].get("guidance_tiers") or {}
    assert flux_tiers.get("标准") == 3.5 and flux_tiers.get("快速") == 2.98
    assert not (saved["models"]["image"]["z_image"].get("guidance_tiers"))


def test_embedding_models_are_not_chosen(monkeypatch):
    picked = config_heal._pick_chat_model(["nomic-embed-text"], "qwen3.8:latest")
    assert picked == ""
    assert config_heal._pick_chat_model(["nomic-embed-text", "qwen3.5:2b"], "x:1b") == "qwen3.5:2b"



def test_new_plugin_models_appear_in_config(tmp_path, monkeypatch):
    """2026-12-05：插件目录里的新模型（ssd1b / trellis2）要自动进入下拉候选。"""
    _stub_installed(monkeypatch)
    monkeypatch.setattr(config_heal, "ollama_models", lambda timeout=2.0: [])
    cfg = _base()
    changes = config_heal.heal(_write(tmp_path, cfg))
    saved = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    assert "ssd1b" in saved["models"]["image"]
    assert "trellis2" in saved["models"]["3d"]
    assert any("入库" in c for c in changes)
    # 只补条目，不抢用户的默认模型
    assert saved["stages"]["image"]["default_model"]
