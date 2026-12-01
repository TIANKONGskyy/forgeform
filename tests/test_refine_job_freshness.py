from types import SimpleNamespace
from tools import asset_refine_rig as ar


def test_refine_rejects_previous_output(tmp_path, monkeypatch):
    script = tmp_path / "smoke_direct3d.py"
    script.write_text("", encoding="utf-8")
    image = tmp_path / "image.png"
    mesh = tmp_path / "mesh.glb"
    image.write_bytes(b"image")
    mesh.write_bytes(b"mesh")
    old = tmp_path / "output" / "smoke_r512_s4_mt150000.glb"
    old.parent.mkdir()
    old.write_bytes(b"old")
    monkeypatch.setattr(ar, "_resolve", lambda name: script)
    monkeypatch.setattr(ar.subprocess, "run", lambda *args, **kw: SimpleNamespace(returncode=0, stdout=b"watertight=True", stderr=b""))
    result = ar.refine(image, mesh, tmp_path / "result.glb")
    assert not result["ok"]
    assert not (tmp_path / "result.glb").exists()
