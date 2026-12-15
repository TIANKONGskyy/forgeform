"""Use real binary GLB and STL round trips. No models, GPU or user assets."""
from pathlib import Path

import numpy as np
import pytest
import trimesh

from backend.mesh_optimizer import MeshOptimizer, OptConfig


def test_nested_instances_keep_positions_and_scale_once(tmp_path, monkeypatch):
    monkeypatch.delenv("LAY_DOWN_FOR_PRINT", raising=False)
    source = tmp_path / "assembly.glb"
    scene = trimesh.Scene()
    scene.add_geometry(trimesh.creation.box([2, 4, 3]), geom_name="part", node_name="first")
    scene.graph.update(frame_to="group", matrix=trimesh.transformations.translation_matrix([3, 0, 0]))
    scene.graph.update(frame_from="group", frame_to="second", geometry="part",
                       matrix=trimesh.transformations.translation_matrix([3, 0, 0]))
    scene.export(source)
    opt = MeshOptimizer(tmp_path / "out")
    mesh = opt._load_mesh(source)
    np.testing.assert_allclose(mesh.extents, [8, 3, 4])
    result = opt.optimize(source, OptConfig(target_size_mm=100))
    assert result.success, result.error
    final = trimesh.load(result.output_path, force="mesh")
    assert final.is_watertight and final.is_volume and final.body_count == 2
    np.testing.assert_allclose(final.extents, [100, 37.5, 50])
    np.testing.assert_allclose(final.bounds[0], [-50, -18.75, 0], atol=1e-5)


@pytest.mark.parametrize("value", [0, -5, float("nan"), float("inf"), None, "bad"])
def test_invalid_size_preserves_previous_stl(tmp_path, value):
    src = tmp_path / "source.stl"
    trimesh.creation.box().export(src)
    previous = tmp_path / "source_optimized.stl"
    previous.write_bytes(b"previous version")
    result = MeshOptimizer(tmp_path).optimize(src, OptConfig(target_size_mm=value))
    assert not result.success and "尺寸" in result.error
    assert not result.output_path
    assert previous.read_bytes() == b"previous version"


def test_restore_longest_dimension_after_smoothing(tmp_path):
    src = tmp_path / "sphere.stl"
    trimesh.creation.icosphere(subdivisions=2).export(src)
    opt = MeshOptimizer(tmp_path)
    result = opt.optimize(src, OptConfig(target_size_mm=80.125, smooth_iterations=3))
    assert result.success, result.error
    final = trimesh.load(result.output_path, force="mesh")
    assert max(final.extents) == pytest.approx(80.125, abs=1e-5)
    assert final.bounds[0, 2] == pytest.approx(0.0, abs=1e-5)
    assert final.is_volume
    assert any("[Size]" in line for line in result.log)


def test_smoothing_never_applies_two_shrinks_in_a_row(tmp_path):
    mesh = trimesh.creation.icosphere(subdivisions=2)
    original_volume = mesh.volume
    smoothed = MeshOptimizer(tmp_path)._smooth(mesh, OptConfig(smooth_iterations=3), [])
    assert abs(smoothed.volume / original_volume - 1) < 0.02


def test_repair_respects_disabled_fragment_removal(tmp_path):
    src = tmp_path / "pair.stl"
    box = trimesh.creation.box()
    trimesh.util.concatenate([box, box.copy().apply_translation([2, 0, 0])]).export(src)
    result = MeshOptimizer(tmp_path).optimize(src, OptConfig(remove_floating=False))
    assert result.success, result.error
    assert trimesh.load(result.output_path, force="mesh").body_count == 2


def test_write_interruption_keeps_previous_file(tmp_path, monkeypatch):
    src = tmp_path / "input.stl"
    trimesh.creation.box().export(src)
    previous = tmp_path / "input_optimized.stl"
    previous.write_bytes(b"previous version")

    def interrupted(self, file_obj, file_type):
        file_obj.write(b"partial")
        raise OSError("disk full")

    monkeypatch.setattr(trimesh.Trimesh, "export", interrupted)
    result = MeshOptimizer(tmp_path).optimize(src)
    assert not result.success and "disk full" in result.error
    assert previous.read_bytes() == b"previous version"
    assert not list(tmp_path.glob("*.tmp"))


def test_ascii_export_requested(tmp_path):
    src = tmp_path / "source.stl"
    trimesh.creation.box().export(src)
    result = MeshOptimizer(tmp_path).optimize(src, OptConfig(export_binary_stl=False))
    assert result.success, result.error
    assert Path(result.output_path).read_bytes().startswith(b"solid")
