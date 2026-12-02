import json
from pathlib import Path

from backend import firstrun


def probe(tmp_path):
    return {'comfyui': str(tmp_path / 'comfy'), 'comfy3d': True, 'hy3dgen': True,
            'direct_image_runtime': True, 'diffusers': 1, 'gpu': 'GPU', 'vram_gb': 6.0,
            'models': {'image': ['anything'], 'mesh': ['anything']},
            'cloud': {'image': False, 'mesh': False, 'enhancer': False},
            'ollama': False, 'strata': False}


def test_packages_and_directories_alone_do_not_hide_starter(tmp_path, monkeypatch):
    p = probe(tmp_path)
    (tmp_path / 'comfy').mkdir()
    (tmp_path / 'image').mkdir()
    (tmp_path / 'mesh').mkdir()
    cfg = {'stages': {'image': {'default_model': 'img'}, '3d': {'default_model': 'mini'}},
           'models': {'image': {'img': {'path': str(tmp_path / 'image')}},
                      '3d': {'mini': {'path': str(tmp_path / 'mesh')}}}}
    monkeypatch.setattr(firstrun, '_probe', lambda: p)
    monkeypatch.setattr(firstrun, '_cfg', lambda: cfg)
    monkeypatch.setattr(firstrun, '_comfy_ready', lambda *_: (False, '服务节点未验证'))
    monkeypatch.setattr(firstrun, '_starter_profile', lambda _: {'key': 'starter', 'name': 'starter', 'gb': 14.0})
    monkeypatch.setattr(firstrun, 'ROOT', tmp_path)
    candidates = firstrun.plan()
    assert not any(c['key'] in ('reuse-comfyui', 'reuse-direct') for c in candidates)
    assert firstrun.auto()['key'] == 'minimal'
    assert not (tmp_path / 'config.json').exists()


def test_starter_profile_uses_detected_frameworks(tmp_path, monkeypatch):
    from backend.backends import detect, recommend
    from types import SimpleNamespace
    observed = {}
    frameworks = [SimpleNamespace(key='diffusers', alive=False)]
    local = SimpleNamespace(key='diffusers', alive=True)
    monkeypatch.setattr(firstrun, 'ROOT', tmp_path)
    monkeypatch.setattr(recommend, 'probe_hardware', lambda path: object())
    monkeypatch.setattr(detect, 'probe_all', lambda comfy_dir=None: frameworks)
    monkeypatch.setattr(detect, 'probe_local_diffusers', lambda roots: local)
    monkeypatch.setattr(recommend, 'summarize_assets', lambda f: observed.update(frameworks=f) or {})
    profile = SimpleNamespace(key='minimal', name='Existing', fits=True,
                              downloads=[SimpleNamespace(kind='image', size_gb=2)])
    monkeypatch.setattr(recommend, 'build_profiles', lambda *args: [profile])
    result = firstrun._starter_profile({'comfyui': ''})
    assert observed['frameworks'] == [local]
    assert result == {'key': 'minimal', 'name': 'Existing', 'gb': 2}


def test_partial_reuse_does_not_override_config(tmp_path, monkeypatch):
    p = probe(tmp_path)
    image = tmp_path / 'image'
    for folder in ('unet', 'vae', 'text_encoder'):
        (image / folder).mkdir(parents=True)
        (image / folder / 'weights.safetensors').write_bytes(b'x')
        (image / folder / 'config.json').write_text('{}')
    (image / 'tokenizer').mkdir()
    (image / 'scheduler').mkdir()
    (image / 'model_index.json').write_text('{}')
    cfg = {'backend': {'mode': 'auto', 'keep': 1},
           'stages': {'image': {'default_model': 'img'}, '3d': {'default_model': 'mini'}},
           'models': {'image': {'img': {'path': str(image)}},
                      '3d': {'mini': {'path': str(tmp_path / 'missing')}}}}
    original = json.dumps(cfg)
    (tmp_path / 'config.json').write_text(original)
    monkeypatch.setattr(firstrun, 'ROOT', tmp_path)
    monkeypatch.setattr(firstrun, '_probe', lambda: p)
    monkeypatch.setattr(firstrun, '_comfy_ready', lambda *_: (False, 'missing'))
    monkeypatch.setattr(firstrun, '_starter_profile', lambda _: {'key': 'starter', 'name': 'starter', 'gb': 14.0})
    direct = next(c for c in firstrun.plan() if c['key'] == 'reuse-direct')
    assert direct['stages'] == ['image']
    assert firstrun.auto()['key'] == 'minimal'
    assert (tmp_path / 'config.json').read_text() == original
    p['gpu'] = ''
    assert firstrun.auto()['key'] == 'ui-only'
    assert (tmp_path / 'config.json').read_text() == original


def test_comfy_readiness_requires_verified_services_and_weights(tmp_path, monkeypatch):
    cfg = {'models': {'image': {'qwen21_ref': {'checkpoint': 'qwen.safetensors'}}}}
    p = probe(tmp_path)
    monkeypatch.setattr(firstrun, '_cfg', lambda: cfg)
    monkeypatch.setattr(firstrun, '_probe', lambda: p)
    monkeypatch.setattr(firstrun, '_comfy_ready', lambda *_: (False, '缺少节点或权重'))
    assert not firstrun.model_ready('image', 'qwen21_ref')[0]


def test_sd15_readiness_checks_declared_safety_components(tmp_path):
    p = probe(tmp_path)
    image = tmp_path / 'image'
    for folder in ('unet', 'vae', 'text_encoder'):
        (image / folder).mkdir(parents=True)
        (image / folder / 'weights.safetensors').write_bytes(b'x')
        (image / folder / 'config.json').write_text('{}')
    for folder in ('tokenizer', 'scheduler'):
        (image / folder).mkdir()
    (image / 'model_index.json').write_text(json.dumps({'safety_checker': ['x', 'y'], 'feature_extractor': ['x', 'y']}))
    cfg = {'models': {'image': {'img': {'path': str(image)}}}}
    assert not firstrun._model_ready('image', 'img', cfg, p, allow_comfy=False)[0]
    (image / 'safety_checker').mkdir()
    (image / 'safety_checker' / 'model.safetensors').write_bytes(b'x')
    assert not firstrun._model_ready('image', 'img', cfg, p, allow_comfy=False)[0]
    (image / 'feature_extractor').mkdir()
    (image / 'feature_extractor' / 'preprocessor_config.json').write_text('{}')
    assert firstrun._model_ready('image', 'img', cfg, p, allow_comfy=False)[0]
