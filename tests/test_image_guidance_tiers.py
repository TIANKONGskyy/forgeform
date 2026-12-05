# -*- coding: utf-8 -*-
"""出图参数链路（2026-12-04 笔记本 #25 现场补的三处）。

1. **档位对 CFG 生效**：以前 快速/标准 只改步数，CFG 永远是插件默认 7.5。
   档位表放在 `config.json → models.image.sd15.guidance_tiers`（YAML 简版解析器不收嵌套，
   配置是 JSON 天然支持）；只有声明了表的模型才吃档位，z_image 固定 1.0 不受影响。
2. **噪声闸按模型族分档**：SD1.5 合法出图 0.0161 被 0.015 误判成"量化坏了"。
3. **scheduler 可切**：sd15 → DPM-Solver++（12 步以下比 PNDM 稳）。
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from PIL import Image

from backend.backends import direct
from backend import config_heal, pipeline

SD15_TIERS = {"快速": 6.0, "标准": 7.5, "高质量": 8.0, "极致": 8.5}


def _pipe_instance(tmp_path, backend_mode="direct"):
    p = object.__new__(pipeline.Pipeline)
    p.config = {'paths': {'output': str(tmp_path)},
                'models': {'image': {}}, 'stages': {'image': {}}}
    p.backend_mode = backend_mode
    p.state = SimpleNamespace(image_paths=[])
    p._log = lambda *a: None
    p._wait_gpu_cool = lambda: None
    p._ensure_english = lambda text: text
    (tmp_path / 'images').mkdir(exist_ok=True)
    return p


class _Recorder:
    def __init__(self):
        self.calls = []

    def build_workflow(self, stage, params):
        self.calls.append(dict(params))
        return {}

    def submit_workflow(self, *a, **kw):
        return 'job'

    def wait_for_completion(self, *a, **kw):
        return {'outputs': {}, 'metadata': {}}

    def get_result_image(self, *a, **kw):
        return 'http://example.invalid/image'


def test_sd15_plugin_declares_scheduler_but_not_nested_tiers():
    from backend.plugins.spec import resolve
    params = resolve('image', 'sd15').params()
    assert params.get('scheduler') == 'DPMSolverMultistepScheduler'
    assert not params.get('guidance_tiers')      # 简版 YAML 解析器不收嵌套


def test_config_heal_backfills_sd15_tiers(tmp_path):
    path = tmp_path / "config.json"
    path.write_text('{"models": {"image": {"sd15": {"path": "x", "steps": 25}}}}', encoding="utf-8")
    import backend.config_heal as heal_mod
    import json
    orig_models = heal_mod.ollama_models
    try:
        heal_mod.ollama_models = lambda timeout=2.0: []
        changes = heal_mod.heal(path)
    finally:
        heal_mod.ollama_models = orig_models
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["models"]["image"]["sd15"]["guidance_tiers"] == SD15_TIERS
    assert any("guidance_tiers" in c for c in changes)


@pytest.mark.parametrize(('quality', 'expect'), [
    ('快速', 6.0), ('标准', 7.5), ('高质量', 8.0), ('极致', 8.5),
])
def test_pipeline_passes_tier_guidance(tmp_path, monkeypatch, quality, expect):
    monkeypatch.setattr(pipeline, '_release_chat_gpu', lambda: None)
    monkeypatch.setattr(pipeline.requests, 'get',
                        lambda *a, **k: SimpleNamespace(status_code=200, content=b'image'))
    p = _pipe_instance(tmp_path)
    rec = _Recorder()
    p.comfy = rec
    p.config['models']['image']['sd15'] = {'steps': 25, 'guidance_tiers': SD15_TIERS}
    result = p.generate_images('red mug', model_key='sd15', resolution='512×512',
                               quality_name=quality, seed=0, skip_cache=True)
    assert result and result[0].success
    assert rec.calls[-1]['guidance_scale'] == expect
    assert rec.calls[-1]['guidance'] == expect


def test_model_without_tiers_keeps_plugin_default(tmp_path, monkeypatch):
    """z_image 固定 guidance=1.0：档位不能把它改掉。"""
    monkeypatch.setattr(pipeline, '_release_chat_gpu', lambda: None)
    p = _pipe_instance(tmp_path, backend_mode='comfyui')
    rec = _Recorder()
    rec.get_result_image = lambda *a, **kw: ''
    p.comfy = rec
    p.config['models']['image']['z_image'] = {'steps': 8}
    p.generate_images('red mug', model_key='z_image', resolution='512×512',
                      quality_name='标准', seed=0, skip_cache=True)
    assert 'guidance_scale' not in rec.calls[-1]
    assert rec.calls[-1]['guidance'] == 3.5


def test_noise_threshold_is_per_model_family():
    assert direct.NOISE_THRESHOLD_BY_PIPE['StableDiffusionPipeline'] > 0.0161
    assert direct.NOISE_THRESHOLD == 0.015


def _pndm():
    import diffusers
    return diffusers.PNDMScheduler(beta_start=0.00085, beta_end=0.012,
                                   num_train_timesteps=1000)


def test_ram_decision_offloads_instead_of_failing():
    """#50：6.1 GB 需要、5.5 GB 可用 → 走 offload，不是直接报错。"""
    assert direct._ram_decision(5.08, 8.0) == "ok"
    assert direct._ram_decision(5.08, 5.5) == "offload"
    assert direct._ram_decision(5.08, 3.0) == "fail"
    assert direct._ram_decision(0, 1.0) == "ok"


def test_scheduler_switch_to_dpm_solver(tmp_path):
    backend = direct.DirectBackend({'paths': {'output': str(tmp_path)},
                                    'models': {'image': {}}})
    try:
        pipe = SimpleNamespace(scheduler=_pndm())
        out = backend._apply_scheduler(pipe, 'DPMSolverMultistepScheduler')
        assert type(out).__name__ == 'DPMSolverMultistepScheduler'
    finally:
        backend.close()


def test_unknown_scheduler_raises(tmp_path):
    backend = direct.DirectBackend({'paths': {'output': str(tmp_path)},
                                    'models': {'image': {}}})
    try:
        pipe = SimpleNamespace(scheduler=_pndm())
        with pytest.raises(ValueError, match='未知的 scheduler'):
            backend._apply_scheduler(pipe, 'NoSuchScheduler')
    finally:
        backend.close()


def test_plain_resolution_uses_requested_dimensions(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, '_release_chat_gpu', lambda: None)
    monkeypatch.setattr(pipeline.requests, 'get', lambda *a, **k: SimpleNamespace(status_code=200, content=b'image'))
    p = _pipe_instance(tmp_path)
    rec = _Recorder()
    p.comfy = rec
    p.config['models']['image']['sd15'] = {'steps': 25, 'guidance_tiers': SD15_TIERS}
    p.generate_images('red mug', model_key='sd15', resolution='512×512', skip_cache=True)
    assert (rec.calls[-1]['width'], rec.calls[-1]['height']) == (512, 512)


def test_explicit_cfg_overrides_quality_tier(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, '_release_chat_gpu', lambda: None)
    monkeypatch.setattr(pipeline.requests, 'get', lambda *a, **k: SimpleNamespace(status_code=200, content=b'image'))
    p = _pipe_instance(tmp_path)
    rec = _Recorder()
    p.comfy = rec
    p.config['models']['image']['sd15'] = {'steps': 25, 'guidance_tiers': SD15_TIERS}
    p.generate_images('red mug', model_key='sd15', resolution='512×512', quality_name='标准',
                      guidance_override=6.0, skip_cache=True)
    assert rec.calls[-1]['guidance_scale'] == 6.0
    assert rec.calls[-1]['guidance'] == 6.0
