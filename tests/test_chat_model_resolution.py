# -*- coding: utf-8 -*-
"""对话模型"没装就 404"回归（2026-12-03 现场日志）。

现场（6 GB 笔记本，v3.36.0）：
    [agent] 流式规划失败: <HTTPError 404: 'Not Found'>
    [DSH] schema 不被接受（HTTPError），退回 json 模式
    [agent] 第 1 次 JSON 解析失败… '[描述生成失败: HTTP Error 404: Not Found]'
    [hybrid] 路由: text→ollama          ← 服务本身是好的
Ollama 侧确实收到 POST /api/generate 并返回 404：config 里写的模型名那台机器上没有。

这里锁死三件事：
  1. 发请求前按 /api/tags 校正模型名（缺了就换成本机已装的，只提示一次）；
  2. 一个模型都没装时立刻给结论，不再白发请求；
  3. 流式聊天也要走 remote（原来只有非流式走，导致"只有聊天变呆"）。
"""
from __future__ import annotations

import urllib.error

import pytest

from backend import agent, describer


def _reset(monkeypatch, installed, configured="qwen3.8:latest"):
    monkeypatch.setattr(describer, "OLLAMA_MODEL", configured)
    monkeypatch.setattr(describer, "_MODEL_CACHE", {
        "at": 0.0, "installed": [], "resolved": "", "resolved_at": 0.0,
        "negative": "", "negative_at": 0.0, "announced": False,
    })
    monkeypatch.setattr(describer, "installed_models",
                        lambda timeout=3.0: list(installed))
    monkeypatch.setattr(describer, "_agent_cfg_light", lambda: {"provider": "ollama"})
    return installed


def test_resolve_switches_to_installed_model_and_says_so(monkeypatch, capsys):
    _reset(monkeypatch, ["qwen3.5:2b-q4_K_M"])
    assert describer.resolve_model() == "qwen3.5:2b-q4_K_M"
    assert describer.OLLAMA_MODEL == "qwen3.5:2b-q4_K_M"
    out = capsys.readouterr().out
    assert "qwen3.8:latest" in out and "qwen3.5:2b-q4_K_M" in out


def test_resolve_is_silent_when_configured_model_exists(monkeypatch, capsys):
    _reset(monkeypatch, ["qwen3.5:2b-q4_K_M"], configured="qwen3.5:2b-q4_K_M")
    assert describer.resolve_model() == "qwen3.5:2b-q4_K_M"
    assert capsys.readouterr().out == ""


def test_resolve_normalizes_missing_latest_tag(monkeypatch, capsys):
    # 配置里省了 :latest，Ollama 的 tags 里写全了 —— 视为同一个模型，不该乱换
    _reset(monkeypatch, ["qwen2.5:latest"], configured="qwen2.5")
    assert describer.resolve_model() == "qwen2.5:latest"
    assert capsys.readouterr().out == ""


def test_pick_model_prefers_same_family_then_qwen():
    assert describer._pick_model("qwen3.5:9b", ["llama3:8b", "qwen3.5:2b"]) == "qwen3.5:2b"
    assert describer._pick_model("ghost:1b", ["nomic-embed-text", "llama3:8b"]) == "llama3:8b"


def test_explicit_model_switch_invalidates_previous_resolution(monkeypatch):
    _reset(monkeypatch, ['qwen3.5:2b-q4_K_M', 'qwen3.5:4b-q4_K_M'],
           configured='qwen3.5:2b-q4_K_M')
    assert describer.resolve_model() == 'qwen3.5:2b-q4_K_M'
    describer.set_model('qwen3.5:4b-q4_K_M')
    assert describer.resolve_model() == 'qwen3.5:4b-q4_K_M'


def test_no_installed_model_returns_clear_message_without_http(monkeypatch):
    _reset(monkeypatch, [])
    calls = []
    monkeypatch.setattr(describer, "_generate_once",
                        lambda *a, **k: calls.append(1) or "{}")
    out = describer._call_ollama("hi")
    assert out == describer.NO_MODEL_MSG
    assert calls == []


def test_stream_without_model_yields_message(monkeypatch):
    _reset(monkeypatch, [])
    chunks = list(describer._stream_once("hi", "qwen3.8:latest", False, 10, 0.2, 5, {}))
    assert chunks == [describer.NO_MODEL_MSG]


def test_call_ollama_retries_with_resolved_model_after_404(monkeypatch):
    _reset(monkeypatch, ["qwen3.5:2b-q4_K_M"])
    seen = []

    def fake_generate(prompt, model, *args, **kwargs):
        seen.append(model)
        if len(seen) == 1:
            raise urllib.error.HTTPError("http://x", 404, "Not Found", {}, None)
        return '{"reply": "ok"}'

    monkeypatch.setattr(describer, "_generate_once", fake_generate)
    assert describer._call_ollama("hi") == '{"reply": "ok"}'
    assert seen == ["qwen3.5:2b-q4_K_M", "qwen3.5:2b-q4_K_M"]


def test_retry_uses_profile_for_newly_resolved_model(monkeypatch):
    installed = ['model_a:latest']
    _reset(monkeypatch, installed, configured='model_a:latest')
    monkeypatch.setattr(describer, 'LLM_CFG', {'models': {
        'model_a:latest': {'num_ctx': 4096}, 'model_b:latest': {'num_ctx': 8192}}})
    seen = []
    def fake_generate(prompt, model, think, num_predict, temp, timeout, num_ctx, **kwargs):
        seen.append((model, num_ctx))
        if len(seen) == 1:
            installed[:] = ['model_b:latest']
            raise urllib.error.HTTPError('http://x', 404, 'missing', {}, None)
        return 'ok'
    monkeypatch.setattr(describer, '_generate_once', fake_generate)
    assert describer._call_ollama('hello') == 'ok'
    assert seen == [('model_a:latest', 4096), ('model_b:latest', 8192)]


def test_stream_uses_profile_for_actual_resolved_model(monkeypatch):
    _reset(monkeypatch, ['model_b:latest'], configured='model_a:latest')
    monkeypatch.setattr(agent, '_provider', lambda: 'ollama')
    monkeypatch.setattr(describer, 'LLM_CFG', {'models': {
        'model_a:latest': {'num_ctx': 4096}, 'model_b:latest': {'num_ctx': 8192}}})
    seen = []
    def fake_stream(prompt, model, think, num_predict, temp, timeout, status, num_ctx, **kwargs):
        seen.append((model, num_ctx))
        yield 'ok'
    monkeypatch.setattr(describer, '_stream_once', fake_stream)
    assert list(agent._stream_model('hello')) == ['ok']
    assert seen == [('model_b:latest', 8192)]


def test_stream_remote_without_config_yields_nothing(monkeypatch):
    monkeypatch.setattr(describer, "LLM_CFG", {"remote": {"base_url": "", "model": ""}})
    assert list(describer._stream_remote("hi")) == []


def test_agent_stream_uses_remote_when_configured(monkeypatch):
    monkeypatch.setattr(agent, "_provider", lambda: "remote")
    monkeypatch.setattr(describer, "remote_ready", lambda: True)
    calls = []

    def fake_stream(prompt, timeout=120, status=None, json_mode=False, json_schema=None):
        calls.append(prompt)
        yield '{"reply": "远程"}'

    monkeypatch.setattr(describer, "_stream_remote", fake_stream)
    out = list(agent._stream_model("做只猫"))
    assert calls and out[-1] == '{"reply": "远程"}'


def test_agent_stream_falls_back_to_local_when_remote_empty(monkeypatch):
    monkeypatch.setattr(agent, "_provider", lambda: "remote")
    monkeypatch.setattr(describer, "remote_ready", lambda: True)
    monkeypatch.setattr(describer, "_stream_remote",
                        lambda *a, **k: iter(()))
    monkeypatch.setattr(describer, "OLLAMA_MODEL", "qwen3.5:2b")
    monkeypatch.setattr(describer, "_profile",
                        lambda model=None: {"think": False, "num_predict": 8,
                                            "temperature": 0.2, "num_ctx": 2048})
    monkeypatch.setattr(describer, "resolve_model", lambda force=False: "qwen3.5:2b")
    local = []

    def fake_once(prompt, model, *args, **kwargs):
        local.append(model)
        yield '{"reply": "本地"}'

    monkeypatch.setattr(describer, "_stream_once", fake_once)
    out = list(agent._stream_model("做只猫"))
    assert local == ["qwen3.5:2b"] and out[-1] == '{"reply": "本地"}'


def test_provider_available_remote_without_config_falls_back_to_local(monkeypatch):
    monkeypatch.setattr(agent, "_agent_cfg", lambda: {"provider": "remote"})
    monkeypatch.setattr(describer, "remote_ready", lambda: False)
    monkeypatch.setattr(describer, "resolve_model", lambda force=False: "qwen3.5:2b")
    assert agent.provider_available() is True


def test_provider_available_reports_unusable_without_any_model(monkeypatch):
    monkeypatch.setattr(agent, "_agent_cfg", lambda: {"provider": "ollama"})
    monkeypatch.setattr(describer, "resolve_model", lambda force=False: "")
    assert agent.provider_available() is False


def test_404_failure_maps_to_clear_message(monkeypatch):
    _reset(monkeypatch, ["qwen3.5:2b-q4_K_M"])

    def always_404(*args, **kwargs):
        raise urllib.error.HTTPError("http://x", 404, "Not Found", {}, None)

    monkeypatch.setattr(describer, "_generate_once", always_404)
    assert describer._call_ollama("hi") == describer.NO_MODEL_MSG


def test_empty_body_skips_uninstalled_fallback_and_says_why(monkeypatch, capsys):
    """现场：主模型空正文 + 回退模型没装 → 最终返回空串，界面只有一条空消息。"""
    _reset(monkeypatch, ["qwen3.5:2b-q4_K_M"])
    monkeypatch.setattr(describer, "LLM_CFG", {"fallback_model": "gpt-oss:20b",
                                               "default_num_predict": 1200,
                                               "temperature": 0.4, "models": {}})
    calls = []

    def empty(*args, **kwargs):
        calls.append(args)
        return ""

    monkeypatch.setattr(describer, "_generate_once", empty)
    out = describer._call_ollama("hi")
    assert out and "没有返回正文" in out          # 不再是空串
    assert len(calls) == 2                        # 主调用 + 安全档，不试没装的 fallback
    assert any("本机没装" in line for line in capsys.readouterr().out.splitlines())


def test_failure_text_404_maps_to_no_model(monkeypatch):
    import urllib.error
    assert describer._failure_text(urllib.error.HTTPError("u", 404, "Not Found", {}, None)) == describer.NO_MODEL_MSG


def _ip_stubs(monkeypatch, reply):
    from backend import describer
    describer._IMG_EN_CACHE.clear()
    monkeypatch.setattr(describer, "_detect_known_ip",
                        lambda zh: {"zh_name": "钢铁侠", "base_en": "Iron Man"} if "钢铁侠" in zh else None)
    monkeypatch.setattr(describer, "_ip_specific_pose", lambda zh, d: "standing")
    monkeypatch.setattr(describer, "_ip_specific_attrs", lambda zh: "red and golden armor")
    return describer


def test_ip_prompt_merges_model_details(monkeypatch):
    """#54 P0：IP 角色不再一律模板直出，模型的细节要拼进去。"""
    describer = _ip_stubs(monkeypatch, "holding a hammer")
    monkeypatch.setattr(describer, "_chat_call",
                        lambda *a, **k: "holding a hammer, night city rooftop, cinematic lighting")
    out = describer.enhance_image_prompt("做一个钢铁侠，举着锤子站在夜里的楼顶，电影感", timeout=30)
    assert "Iron Man" in out and "red and golden armor" in out
    assert "holding a hammer" in out and "cinematic lighting" in out


def test_ip_prompt_ignores_chinese_model_output(monkeypatch):
    """模型没翻译（回中文）时宁可退回模板，也不能把中文塞进 SD 提示词。"""
    describer = _ip_stubs(monkeypatch, "x")
    monkeypatch.setattr(describer, "_chat_call", lambda *a, **k: "举着锤子，夜晚楼顶")
    out = describer.enhance_image_prompt("做一个钢铁侠，举着锤子站在夜里的楼顶", timeout=30)
    assert "Iron Man" in out
    assert "举着锤子" not in out


def test_ip_prompt_falls_back_when_model_errors(monkeypatch):
    describer = _ip_stubs(monkeypatch, "x")

    def boom(*a, **k):
        raise TimeoutError("model timeout")

    monkeypatch.setattr(describer, "_chat_call", boom)
    out = describer.enhance_image_prompt("做一个钢铁侠，举着锤子站在夜里的楼顶", timeout=30)
    assert "Iron Man" in out and "standing" in out


def test_image_failure_reply_keeps_actionable_reason():
    from backend.conversation import _image_fail_reply
    msg = _image_fail_reply(
        "HTTPConnectionPool(host='127.0.0.1', port=8188): Max retries exceeded with url: /prompt")
    assert "ComfyUI" in msg and "install_comfy" in msg
    assert _image_fail_reply("").startswith("图片生成失败")


# ── 真 HTTP 往返：不用 mock 掉 urllib，直接对着一个假 Ollama 说话 ──────────
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class _FakeOllama(BaseHTTPRequestHandler):
    models: list = []
    seen: list = []

    def log_message(self, *args):   # 别往 pytest 输出里灌访问日志
        pass

    def _json(self, code, obj):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/api/tags":
            self._json(200, {"models": [{"name": n} for n in self.models]})
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(length) or b"{}")
        _FakeOllama.seen.append({"path": self.path, **payload})
        if self.path != "/api/generate":
            self._json(404, {"error": "not found"})
            return
        if payload.get("model") not in self.models:
            # Ollama 对没装的模型就是 404 + model not found（现场日志的来源）
            self._json(404, {"error": f'model "{payload.get("model")}" not found'})
            return
        self._json(200, {"response": '{"reply": "ok"}', "done": True})


@pytest.fixture
def fake_ollama(monkeypatch):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeOllama)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    monkeypatch.setattr(describer, "OLLAMA_URL", base)
    _FakeOllama.seen = []
    _FakeOllama.models = []
    yield _FakeOllama
    server.shutdown()
    server.server_close()


def test_real_http_switches_model_before_sending(monkeypatch, fake_ollama, capsys):
    fake_ollama.models = ["qwen3.5:2b-q4_K_M"]
    monkeypatch.setattr(describer, "OLLAMA_MODEL", "qwen3.8:latest")
    monkeypatch.setattr(describer, "_MODEL_CACHE", {
        "at": 0.0, "installed": [], "resolved": "", "resolved_at": 0.0,
        "negative": "", "negative_at": 0.0, "announced": False,
    })
    monkeypatch.setattr(describer, "_agent_cfg_light", lambda: {"provider": "ollama"})

    assert describer._call_ollama("hi") == '{"reply": "ok"}'
    assert [p["model"] for p in fake_ollama.seen if p["path"] == "/api/generate"] == \
        ["qwen3.5:2b-q4_K_M"]
    assert "自动改用" in capsys.readouterr().out


def test_real_http_no_model_never_sends_generate(monkeypatch, fake_ollama):
    fake_ollama.models = []
    monkeypatch.setattr(describer, "OLLAMA_MODEL", "qwen3.8:latest")
    monkeypatch.setattr(describer, "_MODEL_CACHE", {
        "at": 0.0, "installed": [], "resolved": "", "resolved_at": 0.0,
        "negative": "", "negative_at": 0.0, "announced": False,
    })
    monkeypatch.setattr(describer, "_agent_cfg_light", lambda: {"provider": "ollama"})

    assert describer._call_ollama("hi") == describer.NO_MODEL_MSG
    assert [p for p in fake_ollama.seen if p["path"] == "/api/generate"] == []



def test_ollama_default_idle_lease_is_finite(monkeypatch):
    from backend import describer
    monkeypatch.setattr(describer, 'LLM_CFG', {'models': {}})
    assert describer._ollama_keep_alive('model') == '1m'
    monkeypatch.setattr(describer, 'LLM_CFG', {'keep_alive': '10m', 'models': {}})
    assert describer._ollama_keep_alive('model') == '10m'


def test_http_failure_includes_bounded_server_reason():
    import io
    from urllib.error import HTTPError
    from backend.describer import _failure_text
    err = HTTPError('http://127.0.0.1', 500, 'error', {}, io.BytesIO(b'{"error":"model runner stopped"}'))
    assert 'model runner stopped' in _failure_text(err)
