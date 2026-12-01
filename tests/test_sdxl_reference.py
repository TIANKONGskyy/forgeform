def test_sdxl_reference_uses_encoded_input_and_denoise():
    from backend.comfy_client import ComfyUIClient

    client = ComfyUIClient({})
    model = {"family": "sdxl", "checkpoint": "model.safetensors"}
    workflow = client.build_workflow("image", {"model_config": model, "init_image": "input.png",
                                               "prompt": "blue cup", "denoise": 0.6})["prompt"]
    assert workflow["8"]["class_type"] == "LoadImage"
    assert workflow["4"]["class_type"] == "VAEEncode"
    assert workflow["5"]["inputs"]["latent_image"] == ["4", 0]
    assert workflow["5"]["inputs"]["denoise"] == 0.6


def test_sdxl_text_generation_still_uses_empty_latent():
    from backend.comfy_client import ComfyUIClient

    workflow = ComfyUIClient({}).build_workflow("image", {
        "model_config": {"family": "sdxl", "checkpoint": "model.safetensors"},
        "prompt": "cup"})["prompt"]
    assert workflow["4"]["class_type"] == "EmptyLatentImage"
    assert workflow["5"]["inputs"]["denoise"] == 1.0


def test_hybrid_falls_back_to_sdxl_and_reports_mode(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from backend import model_manager, pipeline

    monkeypatch.setattr(model_manager, "list_models", lambda: [
        {"kind": "image", "key": "sdxl", "installed": True},
        {"kind": "image", "key": "qwen21_ref", "installed": False},
    ])
    monkeypatch.setattr(pipeline, "_release_chat_gpu", lambda: None)
    monkeypatch.setattr(pipeline.requests, "get", lambda *a, **kw: SimpleNamespace(status_code=200, content=b"image"))
    captured = {}

    class Comfy:
        def pick(self, *args):
            return object()  # ComfyUIClient has no name attribute
        def build_workflow(self, stage, params):
            captured.update(params)
            return {}
        def submit_workflow(self, *args, **kwargs): return "job"
        def wait_for_completion(self, *args, **kwargs): return {"outputs": {}}
        def get_result_image(self, *args, **kwargs): return "http://example.invalid/image"

    pipe = object.__new__(pipeline.Pipeline)
    pipe.config = {"paths": {"output": str(tmp_path)},
                   "models": {"image": {"z_image": {"checkpoint": "z"},
                                        "sdxl": {"family": "sdxl", "checkpoint": "s", "steps": 25}}},
                   "stages": {"image": {}}}
    pipe.backend_mode = "hybrid"
    pipe.comfy = Comfy()
    pipe.state = SimpleNamespace(image_paths=[])
    pipe._log = lambda *a: None
    pipe._wait_gpu_cool = lambda: None
    pipe._upload_image = lambda *a: "uploaded.png"
    pipe._ensure_english = lambda prompt: prompt
    (tmp_path / "images").mkdir()
    result = pipe.generate_images("blue cup", model_key="z_image", reference_image="input.png",
                                  resolution="512×512 (快速)", skip_cache=True)[0]
    assert result.success and result.metadata["edit_mode"] == "sdxl_img2img"
    assert captured["init_image"] == "uploaded.png" and captured["denoise"] == 0.8
    assert captured["model_key"] == "sdxl" and "reference_image" not in captured
