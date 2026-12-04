# -*- coding: utf-8 -*-
"""摆放归一化：切底座 / 回正 / 落地（2026-12-04，宇凯要求）。"""
from __future__ import annotations

import numpy as np
import trimesh

from backend import mesh_pose


def _box(size, center=(0, 0, 0)):
    m = trimesh.creation.box(extents=size)
    m.apply_translation(center)
    return m


def _plate_with_object():
    """10×10×0.3 的底座 + 上面一个 3×3×4 的方块（模拟 2mini 把地面一起重建）。"""
    plate = _box((10, 10, 0.3), (0, 0, 0.15))
    obj = _box((3, 3, 4), (0, 0, 0.3 + 2.0))
    return trimesh.util.concatenate([plate, obj])


def test_cut_base_removes_wide_plate():
    mesh = _plate_with_object()
    log: list[str] = []
    out, cut_z = mesh_pose.cut_base(mesh, log=log)
    assert cut_z is not None
    assert len(out.faces) > 0
    # 底座去掉后 XY 范围应收窄到物体尺寸（3mm 附近），而不是 10mm
    extent_x = float(out.bounds[1][0] - out.bounds[0][0])
    assert extent_x < 6.0, extent_x
    assert any("切掉底座" in line for line in log)


def test_cut_base_leaves_plain_object_alone():
    mesh = _box((3, 3, 4), (0, 0, 2))
    out, cut_z = mesh_pose.cut_base(mesh)
    assert cut_z is None
    assert len(out.faces) == len(mesh.faces)


def test_level_straightens_tilted_box():
    mesh = trimesh.creation.box(extents=(3, 3, 4))
    # 绕 X 转 25°：底面不再水平
    tilt = trimesh.transformations.rotation_matrix(np.deg2rad(25), [1, 0, 0])
    mesh.apply_transform(tilt)
    log: list[str] = []
    out, leveled = mesh_pose.level(mesh, log=log)
    assert leveled is True
    # 回正后应有明确朝下的平面
    assert float(out.face_normals[:, 2].min()) < -0.98
    assert any("回正" in line for line in log)


def test_level_leaves_sphere_alone():
    """球没有明确底面：不许硬转。"""
    mesh = trimesh.creation.icosphere(subdivisions=2, radius=2.0)
    out, leveled = mesh_pose.level(mesh)
    assert leveled is False
    assert len(out.faces) == len(mesh.faces)


def test_center_ground_puts_bottom_on_zero():
    mesh = _box((3, 3, 4), (7, -5, 9))
    out = mesh_pose.center_ground(mesh)
    lo, hi = out.bounds
    assert abs(lo[2]) < 1e-6
    assert abs((lo[0] + hi[0]) / 2) < 1e-6 and abs((lo[1] + hi[1]) / 2) < 1e-6


def test_normalize_pipeline_end_to_end(tmp_path):
    mesh = _plate_with_object()
    tilt = trimesh.transformations.rotation_matrix(np.deg2rad(15), [1, 0, 0])
    mesh.apply_transform(tilt)
    src = tmp_path / "in.glb"
    mesh.export(src)
    info = mesh_pose.normalize_file(str(src))
    assert info["faces_out"] > 0
    reloaded = trimesh.load(src, force="mesh")
    assert abs(float(reloaded.bounds[0][2])) < 1e-4      # 落地
    assert float(reloaded.bounds[1][0] - reloaded.bounds[0][0]) < 6.0   # 底座已切
