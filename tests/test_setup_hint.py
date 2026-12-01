# -*- coding: utf-8 -*-
import json
import pathlib


def test_setup_hint_empty_when_models_present(tmp_path, monkeypatch):
    """模型齐了就不该打扰用户。"""
    from backend import setup_hint

    comfy = tmp_path / "comfy"
    (comfy / "models" / "diffusion_models").mkdir(parents=True)
    (comfy / "models" / "diffusion_models" / "z.safetensors").write_bytes(b"x")
    mesh = tmp_path / "mesh"
    mesh.mkdir()
    (mesh / "config.json").write_text("{}", encoding="utf-8")
    (mesh / "model.fp16.safetensors").write_bytes(b"x")
    cfg = {
        "paths": {"comfyui": str(comfy)},
        "models": {
            "image": {"z_image": {"checkpoint": "z.safetensors"}},
            "3d": {"hunyuan_mini": {"path": str(mesh)}},
        },
    }
    (tmp_path / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
    monkeypatch.setattr(setup_hint, "ROOT", tmp_path)

    assert setup_hint.is_ready() is True
    assert setup_hint.banner_html() == ""


def test_setup_hint_lists_missing_and_commands(tmp_path, monkeypatch):
    """缺模型时要说清缺什么、跑哪条命令。"""
    from backend import setup_hint

    (tmp_path / "config.json").write_text(json.dumps({"paths": {}, "models": {}}), encoding="utf-8")
    monkeypatch.setattr(setup_hint, "ROOT", tmp_path)

    assert setup_hint.is_ready() is False
    html = setup_hint.banner_html()
    assert "还差" in html
    assert "first_run.py" in html
    assert "--with-image" in html
    assert "doctor.py --fix" in html


def test_setup_hint_mesh_only(tmp_path, monkeypatch):
    """只差出图时，不要提建模那条命令。"""
    from backend import setup_hint

    mesh = tmp_path / "mesh"
    mesh.mkdir()
    (mesh / "model.fp16.safetensors").write_bytes(b"x")
    cfg = {"paths": {}, "models": {"3d": {"hunyuan_mini": {"path": str(mesh)}}}}
    (tmp_path / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
    monkeypatch.setattr(setup_hint, "ROOT", tmp_path)

    html = setup_hint.banner_html()
    assert "first_run.py" in html
    assert "--with-image" in html


def test_setup_hint_rejects_config_only_or_partial_model(tmp_path, monkeypatch):
    from backend import setup_hint
    monkeypatch.setattr(setup_hint, "ROOT", tmp_path)
    mesh = tmp_path / "mesh"
    mesh.mkdir()
    (mesh / "config.json").write_text("{}", encoding="utf-8")
    cfg = {"models": {"3d": {"hunyuan_mini": {"path": "mesh"}}}}
    assert not setup_hint._hy3dgen_ok(cfg)
    (mesh / "model.safetensors").write_bytes(b"weights")
    (mesh / "model.safetensors.part").write_bytes(b"partial")
    assert not setup_hint._hy3dgen_ok(cfg)

def test_first_run_dry_run_is_safe():
    """--dry-run 只体检，不下载（真 roo() 下跑一遍，只看退出码与关键字）。"""
    import subprocess
    import sys

    root = pathlib.Path(__file__).resolve().parent.parent
    p = subprocess.run([sys.executable, str(root / "tools" / "first_run.py"), "--dry-run"],
                       cwd=str(root), capture_output=True, timeout=300)
    out = (p.stdout or b"").decode("utf-8", "replace")
    assert p.returncode == 0, out[-400:]
    # 机器上已装好 → 直接提示启动；没装 → 列计划并标 dry-run
    assert ("已经装好了" in out) or ("dry-run" in out and "direct" in out)


def test_first_run_dry_run_never_requests_fix_or_install(monkeypatch):
    import sys
    from tools import first_run

    calls = []
    monkeypatch.setattr(sys, "argv", ["first_run.py", "--dry-run", "--with-image"])
    monkeypatch.setattr(first_run, "_run", lambda args, timeout=7200: calls.append(args) or 0)
    monkeypatch.setattr(first_run, "_has_mesh", lambda: False)
    monkeypatch.setattr(first_run, "_has_image", lambda: False)

    assert first_run.main() == 0
    assert calls == [["tools/doctor.py"]]


def test_first_run_does_not_claim_success_without_downloaded_weights(monkeypatch, capsys):
    import sys
    from tools import first_run

    monkeypatch.setattr(sys, "argv", ["first_run.py", "--yes"])
    monkeypatch.setattr(first_run, "_run", lambda args, timeout=7200: 0)
    monkeypatch.setattr(first_run, "_has_mesh", lambda: False)
    monkeypatch.setattr(first_run, "_has_image", lambda: False)
    assert first_run.main() == 1
    assert "复检未发现" in capsys.readouterr().out
