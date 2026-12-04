from types import SimpleNamespace

import pytest
from PIL import Image

from backend.backends import direct


@pytest.mark.parametrize(('explicit', 'expected'), [(None, 7.5), (3.5, 3.5)])
def test_direct_reports_effective_guidance_and_scheduler(tmp_path, monkeypatch, explicit, expected):
    backend = direct.DirectBackend({'paths': {'output': str(tmp_path)},
                                    'models': {'image': {'sd15': {'path': str(tmp_path)}}}})
    calls = []
    class Scheduler: pass
    class Pipe:
        scheduler = Scheduler()
        def __call__(self, **kwargs):
            calls.append(kwargs)
            return SimpleNamespace(images=[Image.new('RGB', (16, 16), 'white')])
    monkeypatch.setattr(backend._keeper, 'get', lambda *args: Pipe())
    monkeypatch.setattr(direct, '_noise_score', lambda image: 0)
    try:
        params = {'model_key': 'sd15', 'prompt': 'duck', 'guidance': 3.0}
        if explicit is not None:
            params['guidance_scale'] = explicit
        backend._run_image(params)
        assert calls[0]['guidance_scale'] == expected
        assert backend._last_image_metadata['guidance_scale'] == expected
        assert backend._last_image_metadata['scheduler'] == 'Scheduler'
    finally:
        backend.close()


def test_pipeline_override_and_cache_use_actual_settings(tmp_path, monkeypatch):
    from backend import pipeline
    monkeypatch.setattr(pipeline, '_release_chat_gpu', lambda: None)
    monkeypatch.setattr(pipeline.requests, 'get', lambda *a, **k: SimpleNamespace(status_code=200, content=b'image'))
    calls = []
    class Backend:
        def build_workflow(self, stage, params):
            calls.append(dict(params))
            return {}
        def submit_workflow(self, *a, **kw): return 'job'
        def wait_for_completion(self, *a, **kw):
            return {'outputs': {}, 'metadata': {'guidance_scale': calls[-1]['guidance_scale'], 'scheduler': 'TestScheduler'}}
        def get_result_image(self, *a, **kw): return 'http://example.invalid/image'
    p = object.__new__(pipeline.Pipeline)
    p.config = {'paths': {'output': str(tmp_path)}, 'models': {'image': {'sd15': {'steps': 25}}}, 'stages': {'image': {}}}
    p.backend_mode = 'direct'
    p.comfy = Backend()
    p.state = SimpleNamespace(image_paths=[])
    p._log = lambda *a: None
    p._wait_gpu_cool = lambda: None
    p._ensure_english = lambda text: text
    (tmp_path / 'images').mkdir()
    def run(value):
        return p.generate_images('red mug', model_key='sd15', resolution='512×512 (快速)',
                                 seed=123, guidance_override=value)[0]
    first = run(3.5)
    assert first.success and first.metadata['guidance_scale'] == 3.5
    assert calls[-1]['guidance_scale'] == 3.5
    assert run(3.5).metadata['cached'] is True
    changed = run(7.5)
    assert changed.success and changed.metadata['guidance_scale'] == 7.5
    assert len(calls) == 2
