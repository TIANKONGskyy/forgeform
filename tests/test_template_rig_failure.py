from pathlib import Path
from types import SimpleNamespace

from tools import asset_refine_rig


def test_missing_template_output_returns_explanation(tmp_path, monkeypatch):
    script = tmp_path / 'auto_rig.py'
    script.touch()
    monkeypatch.setattr(asset_refine_rig, '_resolve', lambda name: script)
    monkeypatch.setattr(asset_refine_rig.subprocess, 'run', lambda *a, **kw:
                        SimpleNamespace(returncode=1, stdout=b'', stderr=b'failed'))
    result = asset_refine_rig.rig(Path('mesh.stl'), tmp_path / 'out', tier='template')
    assert not result['ok']
    assert '没有产出' in result['error']
    assert 'failed' in result['log']


def test_paint_ui_explains_missing_dependencies(tmp_path, monkeypatch):
    import importlib.util
    from backend import capability_ui
    mesh, image = tmp_path / 'model.glb', tmp_path / 'reference.png'
    mesh.touch(); image.touch()
    monkeypatch.setattr(capability_ui, '_free_gpu', lambda: None)
    monkeypatch.setattr(capability_ui, '_out_dir', lambda name: tmp_path)
    module = SimpleNamespace(paint=lambda *a, **kw: {
        'ok': False, 'error': '环境自检未通过', 'problems': ['缺节点 A', '缺权重 B']})
    monkeypatch.setattr(importlib.util, 'spec_from_file_location', lambda *a: SimpleNamespace(
        loader=SimpleNamespace(exec_module=lambda module: None)))
    monkeypatch.setattr(importlib.util, 'module_from_spec', lambda spec: module)
    output, message = capability_ui.do_paint(str(mesh), str(image), '快速')
    assert output is None
    assert '缺节点 A' in message and '缺权重 B' in message


def test_riganything_reports_missing_runtime_before_launch(tmp_path, monkeypatch):
    script = tmp_path / 'run_riganything.py'
    script.touch()
    monkeypatch.setattr(asset_refine_rig, '_resolve', lambda name: script)
    result = asset_refine_rig.rig(tmp_path / 'mesh.glb', tmp_path / 'out', tier='riganything')
    assert not result['ok']
    assert 'RigAnything 源码' in result['error']
    assert 'RigAnything 权重' in result['error']
    assert 'RigAnything 配置' in result['error']
