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
