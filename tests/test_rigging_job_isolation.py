from types import SimpleNamespace
import pytest
from backend import rigging


def test_failed_rig_never_returns_previous_output(tmp_path, monkeypatch):
    source = tmp_path / "source.glb"
    source.write_bytes(b"source")
    output = tmp_path / "out"
    output.mkdir()
    (output / "old_rigged.glb").write_bytes(b"old")
    monkeypatch.setattr(rigging, "LOCK", tmp_path / "lock")
    monkeypatch.setattr(rigging, "_busy_reason", lambda: "")
    monkeypatch.setattr(rigging, "_gpu_info", lambda: (None, None))
    monkeypatch.setattr(rigging.subprocess, "run", lambda *args, **kwargs: SimpleNamespace(returncode=1, stdout=b"", stderr=b"failed"))
    with pytest.raises(RuntimeError, match="退出码 1"):
        rigging.bind_model(source, output)
    assert (output / "old_rigged.glb").read_bytes() == b"old"
    assert not rigging.LOCK.exists()


def test_successful_rig_returns_only_current_job(tmp_path, monkeypatch):
    source = tmp_path / "source.glb"
    source.write_bytes(b"source")
    output = tmp_path / "out"
    monkeypatch.setattr(rigging, "LOCK", tmp_path / "lock")
    monkeypatch.setattr(rigging, "_busy_reason", lambda: "")
    monkeypatch.setattr(rigging, "_gpu_info", lambda: (None, None))
    monkeypatch.setattr(rigging, "_validate_glb", lambda path: {"joints": 14, "skins": 1})
    def run(args, **kwargs):
        from pathlib import Path
        if "--out" in args:
            Path(args[args.index("--out") + 1]).write_bytes(b"new")
        else:
            Path(args[args.index("--out-dir") + 1], "current_rigged.glb").write_bytes(b"new")
        return SimpleNamespace(returncode=0, stdout=b"ok", stderr=b"")
    monkeypatch.setattr(rigging.subprocess, "run", run)
    result = rigging.bind_model(source, output)
    assert __import__("pathlib").Path(result["path"]).read_bytes() == b"new"
    assert not list(output.glob("rig-job-*"))
