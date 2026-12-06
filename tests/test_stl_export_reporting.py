from types import SimpleNamespace


def test_export_reports_actual_base_and_respects_configuration(tmp_path, monkeypatch):
    from backend import mesh_optimizer, pipeline

    glb = tmp_path / "source.glb"
    glb.write_bytes(b"model")
    seen = []

    class FakeOptimizer:
        def __init__(self, output_dir): pass
        def optimize(self, input_path, config):
            seen.append(config.flatten_base)
            return mesh_optimizer.OptResult(success=True, output_path=str(tmp_path / "out.stl"),
                watertight=True, log=["底面平整：已加底座"] if config.flatten_base else [])

    monkeypatch.setattr(mesh_optimizer, "MeshOptimizer", FakeOptimizer)
    pipe = object.__new__(pipeline.Pipeline)
    pipe.config = {"paths": {"output": str(tmp_path)}, "stages": {"stl": {"add_base": False}}}
    pipe.state = SimpleNamespace(steps_done=[])
    pipe._log = lambda *args: None
    result = pipe.export_stl(str(glb))
    assert result.success and not result.metadata["base_added"] and seen == [False]
    pipe.config["stages"]["stl"]["add_base"] = True
    result = pipe.export_stl(str(glb))
    assert result.metadata["base_added"] and seen == [False, True]
    result = pipe.export_stl(str(glb), add_base=False)
    assert result.success and not result.metadata['base_added'] and seen[-1] is False
    pipe.config['stages']['stl'].clear()
    result = pipe.export_stl(str(glb))
    assert result.success and not result.metadata['base_added'] and seen[-1] is False
    result = pipe.export_stl(str(glb), add_base=True)
    assert result.success and result.metadata['base_added'] and seen[-1] is True


def test_default_export_keeps_original_geometry_and_file(tmp_path):
    import numpy as np
    import trimesh
    from backend.mesh_optimizer import MeshOptimizer, OptConfig
    original = tmp_path / 'input.stl'
    trimesh.creation.box(extents=[20, 30, 40]).export(original)
    before = original.read_bytes()
    config = OptConfig(target_size_mm=40, repair=False, simplify=False, smooth=False,
                       remove_floating=False, solidify=False)
    result = MeshOptimizer(tmp_path / 'out').optimize(original, config)
    assert result.success and original.read_bytes() == before
    assert np.allclose(sorted(result.mesh.extents), [20, 30, 40], atol=1e-5)
    assert not any('slice_bottom' in line or '已加底座' in line for line in result.log)
    assert abs(result.mesh.bounds[0][2]) < 1e-6


def test_explicit_cut_and_base_are_separate_opt_ins(tmp_path, monkeypatch):
    import trimesh
    from backend.mesh_optimizer import MeshOptimizer, OptConfig
    original = tmp_path / 'input.stl'
    trimesh.creation.box(extents=[20, 30, 40]).export(original)
    calls = []
    monkeypatch.setattr(MeshOptimizer, '_slice_bottom', lambda self, mesh, mm, log: calls.append(('cut', mm)) or mesh)
    monkeypatch.setattr(MeshOptimizer, '_flatten_base', lambda self, mesh, log: calls.append(('base',)) or mesh)
    cfg = OptConfig(target_size_mm=40, repair=False, smooth=False, remove_floating=False,
                    solidify=False, flatten_base=True)
    assert MeshOptimizer(tmp_path / 'out').optimize(original, cfg).success
    assert calls == [('base',)]
    calls.clear()
    cfg.flatten_base = False
    cfg.slice_bottom_mm = 2.0
    assert MeshOptimizer(tmp_path / 'out').optimize(original, cfg).success
    assert calls == [('cut', 2.0)]


def test_explicit_base_preferences_and_user_history_only():
    from backend.conversation import _base_preference_in_text, _stl_base_preference
    for text in ('不要底座', '不需要额外的底座', '底座去掉', 'without a base'):
        assert _base_preference_in_text(text) is False
    for text in ('加一个底座', '需要底座', '不要去掉底座', 'add a base'):
        assert _base_preference_in_text(text) is True
    assert _base_preference_in_text('底座要不要') is None
    state = {'base_prompt': '猫，不要底座', 'conversation': [
        {'role': 'user', 'content': '换成蓝色'},
        {'role': 'assistant', 'content': '', 'ai_reply': '建议加底座'}]}
    assert _stl_base_preference(state) is False
    state['stl_add_base'] = True
    assert _stl_base_preference(state) is True


def test_watertight_status_uses_exported_stl_not_in_memory(tmp_path, monkeypatch):
    import trimesh
    from backend.mesh_optimizer import MeshOptimizer, OptConfig
    original = tmp_path / 'input.stl'
    trimesh.creation.box().export(original)
    output = tmp_path / 'open.stl'
    def export_open(self, mesh, path, config):
        assert mesh.is_watertight
        trimesh.Trimesh(vertices=[[0, 0, 0], [1, 0, 0], [0, 1, 0]],
                        faces=[[0, 1, 2]], process=False).export(output)
        return output
    monkeypatch.setattr(MeshOptimizer, '_export', export_open)
    cfg = OptConfig(repair=False, smooth=False, remove_floating=False, solidify=False)
    result = MeshOptimizer(tmp_path / 'out').optimize(original, cfg)
    assert result.success and not result.watertight
    assert any('导出后的 STL 非水密' in line for line in result.log)


def test_base_preference_survives_project_reload(tmp_path, monkeypatch):
    from backend import project_manager as pm
    monkeypatch.setattr(pm, 'PROJECTS_DIR', tmp_path)
    state = pm.create_project()
    for preference in (False, True, None):
        state['stl_add_base'] = preference
        pm.save_project(state)
        state = pm.load_project(state['folder'])
        assert state['stl_add_base'] is preference
