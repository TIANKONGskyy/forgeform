from pathlib import Path

from PIL import Image


def _image(path, color):
    Image.new("RGB", (8, 8), color).save(path)
    return path


def _store(tmp_path, monkeypatch):
    from backend import assets
    monkeypatch.setattr(assets, "ASSETS", tmp_path / "assets")
    monkeypatch.setattr(assets, "INDEX", tmp_path / "assets" / "index.json")
    monkeypatch.setattr(assets, "LOCK", tmp_path / "assets" / ".index.lock")
    return assets


def test_image_register_reference_and_edit(tmp_path, monkeypatch):
    from backend import asset_ops
    import backend.pipeline as pipeline

    assets = _store(tmp_path, monkeypatch)
    original = _image(tmp_path / "original.png", "red")
    result = _image(tmp_path / "new.png", "blue")
    row = asset_ops.register_image(str(original), source="upload")
    assert row["kind"] == "image"
    assert asset_ops.reference(row["id"]) == (True, str(assets.absolute(row)))

    class FakePipeline:
        config = {"stages": {"image": {"default_model": "my-image"}}}
        def __init__(self, *a, **kw): pass
        def generate_images(self, prompt, **kw):
            assert prompt == "改成蓝色"
            assert kw["reference_image"] == str(assets.absolute(row))
            assert kw["model_key"] == "my-image"
            return [type("Result", (), {"success": True, "output_path": str(result)})()]

    monkeypatch.setattr(pipeline, "Pipeline", FakePipeline)
    assert asset_ops.revise(row["id"], "改成蓝色") == (True, str(result))
    assert len(assets.list_assets("image")) == 2
    assert original.is_file()


def test_deleted_asset_copy_is_recreated_on_registration(tmp_path, monkeypatch):
    from backend import asset_ops
    assets = _store(tmp_path, monkeypatch)
    original = _image(tmp_path / "original.png", "red")
    first = asset_ops.register_image(str(original))
    assets.absolute(first).unlink()
    second = asset_ops.register_image(str(original))
    assert second["id"] != first["id"]
    assert assets.absolute(second).is_file()


def test_non_glb_mesh_cannot_be_referenced_as_glb(tmp_path, monkeypatch):
    from backend import asset_ops
    assets = _store(tmp_path, monkeypatch)
    stl = tmp_path / "part.stl"
    stl.write_bytes(b"mesh")
    row = assets.register(stl, "mesh")
    ok, message = asset_ops.reference(row["id"])
    assert not ok and "GLB" in message
    assert stl.is_file() and assets.absolute(row).is_file()


def test_upload_and_edit_uses_new_upload_but_reuses_current_edit(tmp_path, monkeypatch):
    import importlib
    from unittest.mock import patch

    with patch("threading.Thread.start"):
        app = importlib.import_module("app")
    calls = []

    def upload(file_obj, state):
        calls.append(str(file_obj))
        yield ({**state, "ref_upload": "new-preview", "_ref_upload_source": str(Path(file_obj).resolve())},)

    def edit(prompt, state):
        yield state, prompt

    monkeypatch.setattr(app, "on_reference_uploaded", upload)
    monkeypatch.setattr(app, "on_edit_with_prompt", edit)
    new_file = _image(tmp_path / "new.png", "blue")
    state = {"ref_upload": "old-preview", "_ref_upload_source": str(tmp_path / "old.png")}
    result = list(app.on_upload_and_edit(str(new_file), "改一下", state))
    assert calls == [str(new_file)] and result[-1][0]["ref_upload"] == "new-preview"
    list(app.on_upload_and_edit(str(new_file), "再改", result[-1][0]))
    assert calls == [str(new_file)]


def test_asset_revise_updates_dialog_only_after_success(tmp_path, monkeypatch):
    import importlib
    from types import SimpleNamespace
    from unittest.mock import patch
    from backend import asset_ops

    with patch("threading.Thread.start"):
        app = importlib.import_module("app")
    _store(tmp_path, monkeypatch)
    src = _image(tmp_path / "source.png", "red")
    row = asset_ops.register_image(str(src))
    out = _image(tmp_path / "new.png", "blue")
    events = []
    conv = SimpleNamespace(cancel_autopilot=lambda *a: None,
                           _append_conversation=lambda *a, **k: events.append((a, k)))
    monkeypatch.setattr(app, "conv", conv)
    monkeypatch.setattr(app, "_update_ui", lambda *a, **kw: ("ui",))
    monkeypatch.setattr(app.pm, "save_project", lambda state: None)
    monkeypatch.setattr(app, "_select_prepared_reference", lambda state, path: str(out))
    monkeypatch.setattr(asset_ops, "revise", lambda *a, **kw: (False, "模型不可用"))
    state = {"path": str(tmp_path), "phase": "selecting"}
    failed = list(app.on_asset_revise(row["id"], "改成蓝色", state))
    assert "修改失败" in failed[-1][1] and not events
    monkeypatch.setattr(asset_ops, "revise", lambda *a, **kw: (True, str(out)))
    completed = list(app.on_asset_revise(row["id"], "改成蓝色", state))
    assert "已生成" in completed[-1][1] and len(events) == 2
    assert completed[-1][0]["_asset_reference"] is True
