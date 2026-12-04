# -*- coding: utf-8 -*-
"""`tools/relay.py` 的容错（2026-12-04 现场：长轮询超时把 loop 打死）。

笔记本上的循环每轮长轮询 20 秒；服务端隧道抖动时 `urlopen` 抛 TimeoutError，
以前没被捕获 → 整个 loop exit 1，机器人"自己死了"。
"""
from __future__ import annotations

import pytest

from tools import relay


def test_inbox_swallows_timeout(monkeypatch, capsys):
    def boom(*args, **kwargs):
        raise TimeoutError("timed out")

    monkeypatch.setattr(relay, "_request", boom)
    res = relay.inbox(7, wait=20)
    assert res["messages"] == [] and res["cursor"] == 7
    assert "没读到消息" in capsys.readouterr().out


def test_inbox_swallows_connection_error(monkeypatch):
    def boom(*args, **kwargs):
        raise OSError("connection reset")

    monkeypatch.setattr(relay, "_request", boom)
    assert relay.inbox(3, wait=5)["messages"] == []


def test_inbox_passes_messages_through(monkeypatch):
    monkeypatch.setattr(relay, "_request",
                        lambda path: {"messages": [{"id": 9, "kind": "release"}], "cursor": 9})
    res = relay.inbox(0, wait=1)
    assert res["cursor"] == 9 and res["messages"][0]["kind"] == "release"


def test_version_tuple_orders_correctly():
    assert relay._vtuple("3.47.2") > relay._vtuple("3.47.1")
    assert relay._vtuple("3.47.1") > relay._vtuple("3.9.9")
    assert relay._vtuple("") == (0,)


# ── verify 命令（标准验证套件）────────────────────────────────────────
def _prepare_verify(monkeypatch, tmp_path, temp="60", image_ok=True):
    from types import SimpleNamespace
    import backend.pipeline as pipeline_mod
    from backend import describer

    png = tmp_path / "img.png"; png.write_bytes(b"x" * 2048)
    glb = tmp_path / "m.glb"; glb.write_bytes(b"y" * 4096)

    class FakePipe:
        config = {"stages": {"3d": {"default_model": "hunyuan_mini"}}}

        def __init__(self, *a, **k):
            pass

        def generate_images(self, *a, **k):
            meta = {"guidance_scale": 6.0, "scheduler": "DPMScheduler", "steps": 12,
                    "model": "sd15", "resolution": "512x512"}
            return [SimpleNamespace(success=image_ok,
                                    output_path=str(png) if image_ok else "",
                                    metadata=meta, error="" if image_ok else "boom")]

        def generate_3d(self, **k):
            return SimpleNamespace(success=True, output_path=str(glb))

        def close(self):
            pass

    monkeypatch.setattr(pipeline_mod, "Pipeline", FakePipe)
    monkeypatch.setattr(describer, "_call_ollama", lambda *a, **k: "我能帮你出一张图和建模")
    monkeypatch.setattr(relay, "collect", lambda: {"version": "3.47.6", "config": {"backend_mode": "direct"},
                                                   "ollama_models": ["qwen3.5:2b"]})
    monkeypatch.setattr(relay, "_sh", lambda *a, **k: temp)
    monkeypatch.setattr(relay, "upload", lambda name, data: {"name": name, "size": len(data)})
    sent = {}
    def fake_send(node, kind, payload):
        sent.update({"node": node, "kind": kind, "payload": payload})
        return {"message": {"id": 9}}
    monkeypatch.setattr(relay, "send", fake_send)
    monkeypatch.setattr(relay, "_require_token", lambda: None)
    return sent


def test_verify_collects_chat_image_and_uploads(monkeypatch, tmp_path, capsys):
    sent = _prepare_verify(monkeypatch, tmp_path)
    assert relay.main(["verify", "--chat-times", "1", "--qualities", "快速"]) == 0
    assert sent["kind"] == "verify"
    summary = sent["payload"]["summary"]
    assert summary["version"] == "3.47.6"
    assert len(summary["chat"]) == 1 and summary["chat"][0]["blank"] is False
    assert summary["image"]["快速"]["success"] is True
    assert summary["image"]["快速"]["guidance_scale"] == 6.0
    assert sent["payload"]["blob"].startswith("verify-3.47.6-")


def test_verify_with_3d(monkeypatch, tmp_path):
    sent = _prepare_verify(monkeypatch, tmp_path)
    assert relay.main(["verify", "--chat-times", "1", "--qualities", "标准", "--with-3d"]) == 0
    assert sent["payload"]["summary"]["model_3d"]["success"] is True


def test_verify_refuses_when_gpu_hot(monkeypatch, tmp_path, capsys):
    sent = _prepare_verify(monkeypatch, tmp_path, temp="91")
    assert relay.main(["verify", "--chat-times", "1"]) == 2
    assert sent == {}
    assert "先不跑" in capsys.readouterr().out


def test_verify_reports_image_failure(monkeypatch, tmp_path):
    sent = _prepare_verify(monkeypatch, tmp_path, image_ok=False)
    assert relay.main(["verify", "--chat-times", "1", "--qualities", "快速"]) == 2
    assert sent["payload"]["ok"] is False


def test_repo_root_is_importable_from_tools(monkeypatch):
    """回归（笔记本 #36）：`python tools\\relay.py` 时 backend 必须能 import。"""
    import subprocess
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    code = ("import sys; sys.path.insert(0, r'%s/tools'); "
            "import relay; print('backend' in relay.__dict__ or True); "
            "import backend; print(backend.__name__)" % root.as_posix())
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                         cwd=str(root), timeout=120)
    assert out.returncode == 0, out.stderr
    assert "backend" in out.stdout


def test_verify_refuses_to_upload_when_nothing_ran(monkeypatch, tmp_path, capsys):
    """后端 import 崩掉时：不许上传空结果、不许 exit 0。"""
    import backend.pipeline as pipeline_mod
    from backend import describer

    def boom(*a, **k):
        raise ImportError("No module named 'backend'")

    monkeypatch.setattr(pipeline_mod, "Pipeline", boom)
    monkeypatch.setattr(describer, "_call_ollama", boom)
    monkeypatch.setattr(relay, "collect", lambda: {"version": "3.47.8", "config": {},
                                                   "ollama_models": []})
    monkeypatch.setattr(relay, "_sh", lambda *a, **k: "60")
    uploaded = []
    monkeypatch.setattr(relay, "upload", lambda name, data: uploaded.append(name))
    monkeypatch.setattr(relay, "send", lambda *a, **k: {"message": {"id": 1}})
    monkeypatch.setattr(relay, "_require_token", lambda: None)
    assert relay.main(["verify", "--chat-times", "1", "--qualities", "快速"]) == 2
    assert uploaded == []
    assert "拒绝上传空结果" in capsys.readouterr().out
