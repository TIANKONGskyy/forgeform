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
    for name in ("hunyuan3d-dit-v2-mini", "hunyuan3d-vae-v2-mini"):
        folder = mesh / name
        folder.mkdir(parents=True)
        (folder / "config.yaml").write_text("model: stub", encoding="utf-8")
        (folder / "model.fp16.safetensors").write_bytes(b"x")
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


def test_setup_hint_lists_missing_and_app_actions(tmp_path, monkeypatch):
    """缺模型时指向桌面应用内的安装和配置入口。"""
    from backend import setup_hint

    (tmp_path / "config.json").write_text(json.dumps({"paths": {}, "models": {}}), encoding="utf-8")
    monkeypatch.setattr(setup_hint, "ROOT", tmp_path)

    assert setup_hint.is_ready() is False
    html = setup_hint.banner_html()
    assert "还差" in html
    assert "安装与环境" in html
    assert "模型与配置" in html


def test_setup_hint_mesh_only(tmp_path, monkeypatch):
    """只差出图时，不要提建模那条命令。"""
    from backend import setup_hint

    mesh = tmp_path / "mesh"
    for name in ("hunyuan3d-dit-v2-mini", "hunyuan3d-vae-v2-mini"):
        folder = mesh / name
        folder.mkdir(parents=True)
        (folder / "config.yaml").write_text("model: stub", encoding="utf-8")
        (folder / "model.fp16.safetensors").write_bytes(b"x")
    cfg = {"paths": {}, "models": {"3d": {"hunyuan_mini": {"path": str(mesh)}}}}
    (tmp_path / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
    monkeypatch.setattr(setup_hint, "ROOT", tmp_path)

    html = setup_hint.banner_html()
    assert "出图模型" in html
    assert "建模权重" not in html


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


def test_setup_hint_recognizes_local_diffusers_and_rejects_missing_component(tmp_path, monkeypatch):
    from backend import setup_hint
    monkeypatch.setattr(setup_hint, "ROOT", tmp_path)
    root = tmp_path / "sd15"
    for name in ("unet", "vae", "text_encoder"):
        folder = root / name
        folder.mkdir(parents=True)
        (folder / "config.json").write_text("{}")
        (folder / "model.safetensors").write_bytes(b"x")
    for name in ("scheduler", "tokenizer"):
        (root / name).mkdir()
    (root / "model_index.json").write_text('{"safety_checker": ["x", "y"]}')
    cfg = {"models": {"image": {"sd15": {"path": "sd15"}}}}
    assert not setup_hint._image_ok(cfg)
    (root / "safety_checker").mkdir()
    (root / "safety_checker" / "model.safetensors").write_bytes(b"x")
    assert setup_hint._image_ok(cfg)

def test_first_run_dry_run_is_safe():
    """--dry-run 只体检，不下载（真跑一遍，只看退出码与关键字）。"""
    import subprocess
    import sys

    root = pathlib.Path(__file__).resolve().parent.parent
    p = subprocess.run([sys.executable, str(root / "tools" / "first_run.py"), "--dry-run"],
                       cwd=str(root), capture_output=True, timeout=300)
    out = (p.stdout or b"").decode("utf-8", "replace")
    assert p.returncode == 0, out[-400:]
    # 这条守的是"体检不下载"，不是某一句固定文案 —— 机器上的模型状态会变
    # （2026-12-07：修好 3D 权重后输出从"还没有建模模型"变成"建模能用了"，
    #  旧断言只认 'dry-run'/'已经装好了' 两个词，于是被误判成失败）。
    assert "首次安装" in out, out[-400:]
    assert ("dry-run" in out) or ("已经装好了" in out) or ("建模能用了" in out), out[-400:]
    # 真的下载会拉起这些；dry-run 里一个都不该出现
    for forbidden in ("Downloading", "正在下载", "pip install -r"):
        assert forbidden not in out, f"dry-run 不应执行 {forbidden!r}"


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
