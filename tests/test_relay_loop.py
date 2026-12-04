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
def _prepare_verify(monkeypatch, tmp_path, temp="60", image_ok=True, mesh_ok=True):
    from backend import describer

    png = tmp_path / "img.png"; png.write_bytes(b"x" * 2048)
    glb = tmp_path / "m.glb"; glb.write_bytes(b"y" * 4096)
    seen = []

    def fake_spawn(argv_list, timeout):
        """替代真实子进程：记录参数，按子命令返回固定结果。"""
        seen.append(list(argv_list))
        if argv_list and argv_list[0] == "_quality":
            quality = argv_list[argv_list.index("--quality") + 1]
            if not image_ok:
                return None, "exit=2; ComfyUI 没在运行"
            return {"quality": quality, "success": True, "seconds": 9.1,
                    "guidance_scale": 6.0, "scheduler": "DPMSolverMultistepScheduler",
                    "steps": 12, "model": "sd15", "path": str(png), "kb": 2}, ""
        if argv_list and argv_list[0] == "_quality_all":
            if not image_ok:
                return None, "exit=2; ComfyUI 没在运行"
            idx = argv_list.index("--qualities")
            quals = []
            for token in argv_list[idx + 1:]:
                if token.startswith("--"):
                    break
                quals.append(token)
            return {"qualities": [{"quality": q, "success": True, "seconds": 9.0,
                                   "guidance_scale": 6.0,
                                   "scheduler": "DPMSolverMultistepScheduler",
                                   "path": str(png), "kb": 2} for q in quals],
                    "residency": {"policy": "auto", "resident": ["image:sd15"], "loads": 1}}, ""
        if argv_list and argv_list[0] == "_mesh":
            if not mesh_ok:
                return None, "exit=2; 建模失败"
            return {"success": True, "seconds": 36.8, "model": "hunyuan_mini",
                    "path": str(glb), "kb": 4}, ""
        return None, "unknown"

    monkeypatch.setattr(relay, "_spawn_json", fake_spawn)
    monkeypatch.setattr(describer, "_call_ollama", lambda *a, **k: "我能帮你出一张图和建模")
    monkeypatch.setattr(relay, "collect", lambda: {
        "version": "3.47.6",
        "config": {"backend_mode": "direct", "image_model": "sd15"},
        "ollama_models": ["qwen3.5:2b"]})
    monkeypatch.setattr(relay, "_sh", lambda *a, **k: temp)
    monkeypatch.setattr(relay, "upload", lambda name, data: {"name": name, "size": len(data)})
    sent = {}
    def fake_send(node, kind, payload):
        sent.update({"node": node, "kind": kind, "payload": payload})
        return {"message": {"id": 9}}
    monkeypatch.setattr(relay, "send", fake_send)
    monkeypatch.setattr(relay, "_require_token", lambda: None)
    # 本地留档写到 tmp，别污染仓库
    monkeypatch.setattr(relay, "ROOT", tmp_path)
    (tmp_path / "outputs").mkdir(exist_ok=True)
    return sent, seen


def test_verify_collects_chat_image_and_uploads(monkeypatch, tmp_path, capsys):
    sent, seen = _prepare_verify(monkeypatch, tmp_path)
    assert relay.main(["verify", "--chat-times", "1", "--qualities", "快速"]) == 0
    assert sent["kind"] == "verify"
    summary = sent["payload"]["summary"]
    assert summary["version"] == "3.47.6"
    assert len(summary["chat"]) == 1 and summary["chat"][0]["blank"] is False
    assert summary["image"]["快速"]["success"] is True
    assert summary["image"]["快速"]["guidance_scale"] == 6.0
    assert sent["payload"]["blob"].startswith("verify-3.47.6-")
    # 每档一个子进程，且把 config 里的模型名传下去（否则默认走 flux）
    assert seen and seen[0][0] == "_quality"
    assert "--model" in seen[0] and seen[0][seen[0].index("--model") + 1] == "sd15"


def test_verify_runs_one_subprocess_per_quality(monkeypatch, tmp_path):
    sent, seen = _prepare_verify(monkeypatch, tmp_path)
    assert relay.main(["verify", "--chat-times", "1",
                       "--qualities", "快速", "标准", "高质量", "极致"]) == 0
    qualities = [c[c.index("--quality") + 1] for c in seen if c[0] == "_quality"]
    assert qualities == ["快速", "标准", "高质量", "极致"]
    assert len(sent["payload"]["summary"]["image"]) == 4


def test_verify_with_3d(monkeypatch, tmp_path):
    sent, seen = _prepare_verify(monkeypatch, tmp_path)
    assert relay.main(["verify", "--chat-times", "1", "--qualities", "标准", "--with-3d"]) == 0
    assert sent["payload"]["summary"]["model_3d"]["success"] is True
    assert any(c[0] == "_mesh" for c in seen)


def test_verify_refuses_when_gpu_hot(monkeypatch, tmp_path, capsys):
    sent, _ = _prepare_verify(monkeypatch, tmp_path, temp="91")
    assert relay.main(["verify", "--chat-times", "1"]) == 2
    assert sent == {}
    assert "先不跑" in capsys.readouterr().out


def test_verify_reuse_pipe_runs_one_subprocess(monkeypatch, tmp_path):
    """#54 2.2：--reuse-pipe 时所有档位一个进程，复用驻留模型（省掉每档加载）。"""
    sent, seen = _prepare_verify(monkeypatch, tmp_path)
    assert relay.main(["verify", "--chat-times", "1", "--reuse-pipe",
                       "--qualities", "快速", "标准"]) == 0
    quality_calls = [c for c in seen if c[0] in ("_quality", "_quality_all")]
    assert len(quality_calls) == 1 and quality_calls[0][0] == "_quality_all"
    assert len(sent["payload"]["summary"]["image"]) == 2


def test_verify_reports_image_failure(monkeypatch, tmp_path):
    sent, _ = _prepare_verify(monkeypatch, tmp_path, image_ok=False)
    assert relay.main(["verify", "--chat-times", "1", "--qualities", "快速"]) == 2
    assert sent["payload"]["ok"] is False


def test_verify_writes_local_copy_before_upload(monkeypatch, tmp_path):
    sent, _ = _prepare_verify(monkeypatch, tmp_path)
    assert relay.main(["verify", "--chat-times", "1", "--qualities", "快速"]) == 0
    copies = list((tmp_path / "outputs" / "verify").glob("*/verify.json"))
    assert copies, "结果必须先落盘（上传超时不能丢）"


def test_verify_survives_upload_timeout(monkeypatch, tmp_path):
    """上传超时：重试后仍失败 → 非 0 退出，但本地留档在。"""
    sent, _ = _prepare_verify(monkeypatch, tmp_path)
    attempts = {"n": 0}

    def failing_upload(name, data):
        attempts["n"] += 1
        raise TimeoutError("read timed out")

    monkeypatch.setattr(relay, "upload", failing_upload)
    monkeypatch.setattr(relay.time, "sleep", lambda *_: None)
    assert relay.main(["verify", "--chat-times", "1", "--qualities", "快速"]) == 2
    assert attempts["n"] == 3
    assert list((tmp_path / "outputs" / "verify").glob("*/verify.json"))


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
    from backend import describer

    def boom(*a, **k):
        raise ImportError("No module named 'backend'")

    monkeypatch.setattr(relay, "_spawn_json", lambda argv, timeout: (None, "exit=1; ImportError: backend"))
    monkeypatch.setattr(describer, "_call_ollama", boom)
    monkeypatch.setattr(relay, "collect", lambda: {"version": "3.47.8", "config": {},
                                                   "ollama_models": []})
    monkeypatch.setattr(relay, "_sh", lambda *a, **k: "60")
    uploaded = []
    monkeypatch.setattr(relay, "upload", lambda name, data: uploaded.append(name))
    monkeypatch.setattr(relay, "send", lambda *a, **k: {"message": {"id": 1}})
    monkeypatch.setattr(relay, "_require_token", lambda: None)
    monkeypatch.setattr(relay, "ROOT", tmp_path)
    (tmp_path / "outputs").mkdir(exist_ok=True)
    assert relay.main(["verify", "--chat-times", "1", "--qualities", "快速"]) == 2
    assert uploaded == []
    assert "拒绝上传空结果" in capsys.readouterr().out
