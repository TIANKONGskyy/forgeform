import importlib.util
import sys
from pathlib import Path


def _module(monkeypatch):
    root = Path(__file__).resolve().parents[1]
    monkeypatch.syspath_prepend(str(root / "tools"))
    spec = importlib.util.spec_from_file_location("bootstrap_test", root / "tools/bootstrap_models.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_failed_dependency_does_not_hang_or_run_downstream(monkeypatch):
    module = _module(monkeypatch)
    called = []
    def fail():
        raise RuntimeError("failure")
    result = module.Runner(lambda text: None).run([
        ("install", fail, []), ("dependent", lambda: called.append(True), ["install"]),
    ])
    assert result["failed"] == {"install", "dependent"}
    assert not called


def test_unknown_dependency_does_not_hang(monkeypatch):
    module = _module(monkeypatch)
    result = module.Runner(lambda text: None).run([("task", lambda: None, ["missing"])])
    assert result["failed"] == {"task"}


def test_missing_multiview_manifest_is_not_success(monkeypatch):
    module = _module(monkeypatch)
    assert module.main(["--only", "mv", "--dry-run"]) == 1


def test_failed_install_does_not_write_config_and_portable_dependency(monkeypatch):
    module = _module(monkeypatch)
    captured = {}
    def run(self, jobs):
        captured.update({name: deps for name, _, deps in jobs})
        return {"done": set(), "failed": {"解压 ComfyUI"}, "results": {}}
    monkeypatch.setattr(module.Runner, "run", run)
    monkeypatch.setattr(module, "patch_config", lambda *args: (_ for _ in ()).throw(AssertionError("config changed")))
    assert module.main(["--only", "core", "--comfy", "portable"]) == 1
    assert captured["3D-Pack 仓库"] == ["解压 ComfyUI"]
    assert captured["解压 ComfyUI"] == ["下载权重"]
    assert "下载权重" in captured


def test_direct_suite_does_not_install_comfy_or_3d_pack(monkeypatch):
    module = _module(monkeypatch)
    captured = {}
    def run(self, jobs):
        captured.update({name: deps for name, _, deps in jobs})
        return {"done": set(), "failed": {"hy3dgen 直连权重"}, "results": {}}
    monkeypatch.setattr(module.Runner, "run", run)
    assert module.main(["--only", "direct"]) == 1
    assert list(captured) == ["hy3dgen 直连权重"]


def test_existing_config_alone_does_not_skip_model_download(tmp_path, monkeypatch):
    module = _module(monkeypatch)
    target = tmp_path / "hunyuan3d-2mini"
    target.mkdir()
    (target / "config.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("FORGEFORM_HY3DGEN_DIR", str(tmp_path))
    class Hub:
        @staticmethod
        def snapshot_download(*args, **kwargs):
            for name in ("hunyuan3d-dit-v2-mini", "hunyuan3d-vae-v2-mini"):
                folder = target / name
                folder.mkdir()
                (folder / "config.yaml").write_text("model: stub")
                (folder / "model.fp16.safetensors").write_bytes(b"weight")
    monkeypatch.setitem(sys.modules, "huggingface_hub", Hub)
    assert module._install_hy3dgen_direct(lambda text: None) == "ok"


def test_partial_mini_weights_do_not_claim_success(tmp_path, monkeypatch):
    import pytest
    module = _module(monkeypatch)
    target = tmp_path / "hunyuan3d-2mini" / "hunyuan3d-dit-v2-mini"
    target.mkdir(parents=True)
    (target / "config.yaml").write_text("model: stub")
    (target / "model.fp16.safetensors").write_bytes(b"weight")
    monkeypatch.setenv("FORGEFORM_HY3DGEN_DIR", str(tmp_path))
    class Hub:
        @staticmethod
        def snapshot_download(*args, **kwargs):
            pass
    monkeypatch.setitem(sys.modules, "huggingface_hub", Hub)
    with pytest.raises(RuntimeError, match="不完整"):
        module._install_hy3dgen_direct(lambda text: None)


def test_direct_default_model_location_is_portable(tmp_path, monkeypatch):
    module = _module(monkeypatch)
    monkeypatch.delenv("FORGEFORM_HY3DGEN_DIR", raising=False)
    monkeypatch.setattr(module, "ROOT", tmp_path)
    assert module._hy3dgen_target() == tmp_path / "models" / "hy3dgen" / "hunyuan3d-2mini"


def test_pack_failed_download_never_moves_existing_weights(tmp_path, monkeypatch):
    import pytest
    import requests
    module = _module(monkeypatch)
    monkeypatch.setattr(module, "COMFY", tmp_path)
    weight = tmp_path / "custom_nodes/ComfyUI-3D-Pack-main/Checkpoints/important.safetensors"
    weight.parent.mkdir(parents=True)
    weight.write_bytes(b"valuable")
    monkeypatch.setattr(requests, "get", lambda *args, **kwargs: (_ for _ in ()).throw(OSError("offline")))
    with pytest.raises(RuntimeError):
        module._clone_pack(lambda text: None)
    assert weight.read_bytes() == b"valuable"


def test_pack_merge_preserves_checkpoints(tmp_path, monkeypatch):
    import io
    import zipfile
    import requests
    module = _module(monkeypatch)
    monkeypatch.setattr(module, "COMFY", tmp_path)
    weight = tmp_path / "custom_nodes/ComfyUI-3D-Pack-main/Checkpoints/important.safetensors"
    weight.parent.mkdir(parents=True)
    weight.write_bytes(b"valuable")
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as z:
        z.writestr("Pack-main/__init__.py", "# package")
        z.writestr("Pack-main/nodes.py", "# nodes")
        z.writestr("Pack-main/Checkpoints/important.safetensors", "bad")
    class Response:
        status_code = 200
        content = stream.getvalue()
    monkeypatch.setattr(requests, "get", lambda *args, **kwargs: Response())
    assert module._clone_pack(lambda text: None).startswith("zip")
    assert weight.read_bytes() == b"valuable"
    assert (weight.parent.parent / "nodes.py").is_file()


def test_doctor_does_not_treat_config_only_as_model(tmp_path, monkeypatch):
    import json
    import tools.doctor as doctor
    monkeypatch.setattr(doctor, "ROOT", tmp_path)
    model = tmp_path / "mesh"
    model.mkdir()
    (model / "config.json").write_text("{}", encoding="utf-8")
    (tmp_path / "config.json").write_text(json.dumps({"models": {"3d": {"mini": {"path": "mesh"}}}}), encoding="utf-8")
    assert not doctor.check_weights()["ok"]
    (model / "model.safetensors").write_bytes(b"weights")
    assert doctor.check_weights()["ok"]


def test_comfy_installer_stops_and_reports_failed_step(monkeypatch):
    import tools.install_comfy as installer
    called = []
    monkeypatch.setattr(sys, "argv", ["install_comfy.py", "--minimal"])
    monkeypatch.setattr(installer, "step_venv", lambda: (_ for _ in ()).throw(RuntimeError("fail")))
    monkeypatch.setattr(installer, "step_torch", lambda: called.append("torch"))
    monkeypatch.setattr(installer, "_sh", lambda *args, **kwargs: "")
    assert installer.main() == 1
    assert not called


def test_independent_install_tasks_run_concurrently_before_dependent_config(monkeypatch):
    import threading
    module = _module(monkeypatch)
    barrier = threading.Barrier(2, timeout=5)
    completed = set()
    lock = threading.Lock()
    def prepare(name):
        barrier.wait()
        with lock:
            completed.add(name)
    def configure():
        assert completed == {'download', 'runtime'}
        return 'configured'
    result = module.Runner(lambda text: None).run([
        ('download', lambda: prepare('download'), []),
        ('runtime', lambda: prepare('runtime'), []),
        ('config', configure, ['download', 'runtime']),
    ])
    assert result['failed'] == set()
    assert result['results']['config'] == 'configured'
