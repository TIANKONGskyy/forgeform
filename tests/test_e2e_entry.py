from types import SimpleNamespace


def test_e2e_passes_supported_arguments_to_image_and_mesh(tmp_path, monkeypatch):
    from tools import e2e_full

    image = tmp_path / "image.png"
    mesh = tmp_path / "model.glb"
    image.write_bytes(b"image")
    mesh.write_bytes(b"model")
    monkeypatch.setattr(e2e_full, "OUT", tmp_path / "output")
    monkeypatch.setattr(e2e_full, "RESULTS", [])
    monkeypatch.setattr(e2e_full, "mesh_info", lambda _: {"faces": 12, "watertight": True})

    class FakePipeline:
        def generate_images(self, prompt, *, count, model_key, quality_name, resolution, seed):
            assert resolution == "512×512 (快速)"
            return [SimpleNamespace(success=True, output_path=str(image))]

        def generate_3d(self, model_key, quality_name, image_path, max_facenum, seed):
            assert image_path == str(image) and model_key == "test-model"
            return SimpleNamespace(success=True, output_path=str(mesh))

    pipe = FakePipeline()
    assert e2e_full.step_images(pipe, ["test-image"])["test-image"] == str(image)
    assert e2e_full.step_3d(pipe, str(image), ["test-model"])["test-model"] == str(mesh)
