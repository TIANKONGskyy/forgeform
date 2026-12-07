from types import SimpleNamespace
from PIL import Image

from backend import pipeline


def test_low_memory_limit_reaches_mesh_backend_even_with_explicit_override(tmp_path, monkeypatch):
    image = tmp_path / 'input_prep.png'
    Image.new('RGBA', (4, 4), (255, 255, 255, 0)).save(image)
    submitted = {}
    class Backend:
        def build_workflow(self, stage, params):
            submitted.update(params)
            raise RuntimeError('stop after observing parameters')
    p = pipeline.Pipeline.__new__(pipeline.Pipeline)
    p.config = {'runtime': {'max_3d_octree': 192}, 'models': {'3d': {'mini': {'name': 'mini'}}},
                'paths': {'output': str(tmp_path)}}
    p.state = SimpleNamespace(selected_image_path='')
    p.comfy = Backend()
    p.backend_mode = 'direct'
    p._log = lambda msg: None
    p._free_vram = lambda: None
    p._wait_gpu_cool = lambda: None
    p._upload_image = lambda *args: 'image.png'
    monkeypatch.setattr(pipeline, '_release_chat_gpu', lambda: None)
    p.generate_3d('mini', '极致', str(image), octree_override=768)
    assert submitted['octree_resolution'] == 192


def test_no_runtime_limit_preserves_explicit_quality(monkeypatch):
    # 显存分档（<8 GB → 256）是**运行时**限制，不是配置限制；这个用例测的是
    # 「配置里没写上限时不要乱降」。把显存探针置零，才能只测配置那条线。
    monkeypatch.setattr(pipeline, '_vram_gb', lambda: 0.0)
    assert pipeline._limit_3d_octree(512, {}) == (512, None)
    assert pipeline._limit_3d_octree(128, {'runtime': {'max_3d_octree': 192}}) == (128, 192)
    assert pipeline._limit_3d_octree(512, {'runtime': {'max_3d_octree': 'bad'}}) == (512, None)


def test_image_dimensions_are_limited_proportionally():
    cfg = {'runtime': {'max_image_dimension': 512}}
    assert pipeline._limit_image_dimensions(1024, 1024, cfg) == (512, 512)
    assert pipeline._limit_image_dimensions(1024, 768, cfg) == (512, 384)
    assert pipeline._limit_image_dimensions(512, 384, cfg) == (512, 384)
    assert pipeline._limit_image_dimensions(1024, 1024, {}) == (1024, 1024)


def test_direct_image_uses_submitted_size_and_negative_prompt(tmp_path, monkeypatch):
    import pytest
    pytest.importorskip("torch", reason="direct inference dependencies are optional in basic CI")
    from backend.backends import direct
    captured = {}
    class FakePipeline:
        def __call__(self, **kwargs):
            captured.update(kwargs)
            return SimpleNamespace(images=[Image.new('RGB', (8, 8), 'white')])
    class Keeper:
        def get(self, key, builder):
            return FakePipeline()
    backend = direct.DirectBackend.__new__(direct.DirectBackend)
    backend.config = {'models': {'image': {'sd15': {'path': 'model'}}}}
    backend._resolve = lambda stage, params: ('sd15', {'width': 1024, 'height': 1024, 'guidance': 7.5}, None)
    backend._keeper = Keeper()
    backend._log = lambda message: None
    backend.out_root = tmp_path
    (tmp_path / 'images').mkdir()
    monkeypatch.setattr(direct, '_noise_score', lambda image: 0)
    backend._run_image({'prompt': 'cup', 'negative_prompt': 'blur', 'width': 512, 'height': 384})
    assert captured['width'] == 512 and captured['height'] == 384
    assert captured['negative_prompt'] == 'blur'
