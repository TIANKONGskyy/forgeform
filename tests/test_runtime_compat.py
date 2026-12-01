import json
import struct
from types import SimpleNamespace


def test_old_checkpoint_and_new_dinov2_report_mismatch(tmp_path, monkeypatch):
    from backend import runtime_compat

    package = tmp_path / "transformers"
    source = package / "models" / "dinov2" / "modeling_dinov2.py"
    source.parent.mkdir(parents=True)
    source.write_text("self.q_proj = object()", encoding="utf-8")
    monkeypatch.setattr(runtime_compat.importlib.util, "find_spec",
                        lambda _: SimpleNamespace(origin=str(package / "__init__.py")))
    header = json.dumps({"conditioner.main_image_encoder.model.encoder.layer.0.attention.attention.query.weight": {}}).encode()
    weights = tmp_path / "model.fp16.safetensors"
    weights.write_bytes(struct.pack("<Q", len(header)) + header)
    assert "DINOv2" in runtime_compat.legacy_dinov2_mismatch(weights)
    source.write_text("class Dinov2SelfAttention: pass", encoding="utf-8")
    assert runtime_compat.legacy_dinov2_mismatch(weights) == ""


def test_missing_checkpoint_is_not_claimed_incompatible(tmp_path):
    from backend.runtime_compat import legacy_dinov2_mismatch
    assert legacy_dinov2_mismatch(tmp_path / "missing.safetensors") == ""


def test_alternative_runtime_must_pass_probe(tmp_path, monkeypatch):
    from backend import runtime_compat
    candidate = tmp_path / "python.exe"
    candidate.write_bytes(b"placeholder")
    monkeypatch.setenv("FORGEFORM_3D_PYTHON", str(candidate))
    monkeypatch.setenv("PATH", "")
    monkeypatch.setattr(runtime_compat.subprocess, "run", lambda *a, **k:
                        SimpleNamespace(returncode=0, stdout='{"compatible": false}'))
    assert runtime_compat.find_legacy_3d_python({}) == ""
    monkeypatch.setattr(runtime_compat.subprocess, "run", lambda *a, **k:
                        SimpleNamespace(returncode=0, stdout='{"compatible": true}'))
    assert runtime_compat.find_legacy_3d_python({}) == str(candidate)


def test_worker_result_must_belong_to_output_directory(tmp_path, monkeypatch):
    import subprocess
    import pytest
    from backend.backends.direct import DirectBackend

    backend = object.__new__(DirectBackend)
    backend.out_root = tmp_path / "out"
    backend.config = {"paths": {"output": str(backend.out_root)}}
    backend._log = lambda _: None
    output = backend.out_root / "3d" / "model.glb"
    output.parent.mkdir(parents=True)
    output.write_bytes(b"glb")
    outside = tmp_path / "outside.glb"
    outside.write_bytes(b"glb")

    def response(path):
        return SimpleNamespace(returncode=0, stdout="FORGEFORM_WORKER_RESULT " + json.dumps([str(path)]), stderr="")

    monkeypatch.setattr(subprocess, "run", lambda *a, **k: response(output))
    assert backend._run_3d_in_worker("python", {}) == [output]
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: response(outside))
    with pytest.raises(RuntimeError, match="无效产物"):
        backend._run_3d_in_worker("python", {})
