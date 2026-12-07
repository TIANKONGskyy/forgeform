import json
import os
from pathlib import Path
import struct
import subprocess
import sys

import pytest

from backend.backends.recommend import Download, Profile
from backend.studio import Studio


@pytest.mark.parametrize('changed, succeeds', [(True, False), (False, True)])
def test_install_checks_downloaded_weights_with_target_runtime(tmp_path, monkeypatch, changed, succeeds):
    root = tmp_path / 'app'
    root.mkdir()
    (root / 'config.json').write_text('{"backend": {"mode": "old"}}', encoding='utf-8')
    (root / '.venv').mkdir()
    (root / '.venv' / '.deps-ok').touch()
    checkpoint = root / 'models' / 'hunyuan3d-dit-v2-mini' / 'model.fp16.safetensors'
    checkpoint.parent.mkdir(parents=True)
    header = json.dumps({'main_image_encoder.model.encoder.layer.0.attention.attention.query.weight': {}}).encode()
    checkpoint.write_bytes(struct.pack('<Q', len(header)) + header)
    packages = tmp_path / 'packages'
    transformer = packages / 'transformers' / 'models' / 'dinov2'
    transformer.mkdir(parents=True)
    (packages / 'transformers' / '__init__.py').touch()
    (transformer / 'modeling_dinov2.py').write_text('self.q_proj = 1' if changed else 'old DINO layout')
    app = Studio(root)
    app.plans['test'] = Profile('test', 'test', '', 'direct', downloads=[
        Download('framework', 'pydeps', 'deps'),
        Download('mesh', 'hunyuan_mini', 'repo', str(root / 'models')),
    ], config_patch={'backend': {'mode': 'direct'}})
    commands = []
    def fake_command(argv, **kwargs):
        commands.append(argv)
        if len(argv) > 2 and argv[1] == '-c' and 'legacy_dinov2_mismatch' in argv[2]:
            env = dict(os.environ, PYTHONUTF8='1', PYTHONPATH=os.pathsep.join((str(packages), str(Path(__file__).resolve().parents[1]))))
            result = subprocess.run([sys.executable, *argv[1:]], cwd=root, env=env, capture_output=True, text=True, encoding='utf-8')
            if result.returncode:
                raise RuntimeError(result.stderr)
            from types import SimpleNamespace
            monkeypatch.setattr('backend.studio.subprocess.run', lambda *a, **k: SimpleNamespace(stdout=''))
    app.command = fake_command
    if succeeds:
        app.install('test')
        assert json.loads((root / 'config.json').read_text(encoding='utf-8'))['backend']['mode'] == 'direct'
    else:
        with pytest.raises(RuntimeError, match='DINOv2.*配置未保存'):
            app.install('test')
        assert json.loads((root / 'config.json').read_text(encoding='utf-8'))['backend']['mode'] == 'old'
    assert any('transformers==5.14.1' in command for command in commands)
    assert any('legacy_dinov2_mismatch' in ' '.join(command) for command in commands)
