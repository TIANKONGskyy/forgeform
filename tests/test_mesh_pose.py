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


def _duck_like():
    """扁平椭圆体 + 极薄圆盘底座：截面面积**单调变宽**，最底层反而最小。

    这正是笔记本 #50 报的真实 hy3dgen 产物形态（底盘被 30 层采样平均掉，
    "底部 > 中上部 × 1.8" 判据不成立）。
    """
    body = trimesh.creation.icosphere(subdivisions=3, radius=1.0)
    body.apply_scale((1.0, 0.9, 0.33))
    body.apply_translation((0, 0, 0.34))
    plate = trimesh.creation.cylinder(radius=1.02, height=0.012, sections=64)
    plate.apply_translation((0, 0, 0.006))
    return trimesh.util.concatenate([plate, body])


def test_cut_base_handles_thin_plate_with_monotonic_profile():
    mesh = _duck_like()
    log: list[str] = []
    out, cut_z = mesh_pose.cut_base(mesh, log=log)
    assert cut_z is not None, log
    # 切掉薄盘后高度应少一点，且底面回到 z≈0 附近
    assert len(out.faces) > 0
    assert any("[base]" in line for line in log)


def test_flat_bottom_rule_does_not_touch_tall_object():
    """竖直件（杯子/支架）底面本来就平，不许按"平底"切掉真实几何。"""
    mesh = _box((3, 3, 10), (0, 0, 5))
    out, cut_z = mesh_pose.cut_base(mesh)
    assert cut_z is None
    assert len(out.faces) == len(mesh.faces)


def test_normalize_file_is_idempotent_and_keeps_backup(tmp_path):
    """P0（#53）：同一个文件跑两次不能切两刀；第一次要留 .orig 备份。"""
    src = tmp_path / "duck.glb"
    _duck_like().export(src)
    first = mesh_pose.normalize_file(str(src))
    assert first["skipped"] is False
    assert first["faces_out"] <= first["faces_in"]
    backup = tmp_path / "duck.orig.glb"
    assert backup.is_file(), "第一次处理前必须留备份"
    assert (tmp_path / "duck.pose.json").is_file(), "要打归一化标记"

    second = mesh_pose.normalize_file(str(src))
    assert second["skipped"] is True
    assert second["faces_in"] == 0            # 没读模型
    assert any("跳过" in line for line in second["log"])

    # force=True 才允许再处理
    third = mesh_pose.normalize_file(str(src), force=True)
    assert third["skipped"] is False
    assert third["faces_in"] > 0


def test_cut_base_cuts_deep_enough_to_change_height():
    """#53：只切 0.4% 面时平板其实还在，自检要往下多切一档。"""
    mesh = _duck_like()
    out, cut_z = mesh_pose.cut_base(mesh)
    assert cut_z is not None
    h_before = float(mesh.bounds[1][2] - mesh.bounds[0][2])
    h_after = float(out.bounds[1][2] - out.bounds[0][2])
    assert h_after < h_before * 0.99


def test_normalize_reports_reason_in_log(tmp_path):
    """#50 P1：没切/没回正时也要把原因带回去，否则 pipeline 打印是空的。"""
    mesh = trimesh.creation.icosphere(subdivisions=2, radius=2.0)
    src = tmp_path / "sphere.glb"
    mesh.export(src)
    info = mesh_pose.normalize_file(str(src))
    assert info["log"], "log 不能为空"
    assert info["leveled_state"] in ("already", "no_base", "none")



def test_failed_backup_preserves_original(tmp_path, monkeypatch):
    src = tmp_path / 'model.glb'
    _box((1, 1, 1), (0, 0, 0)).export(src)
    original = src.read_bytes()
    def fail(*args, **kwargs):
        raise OSError('disk blocked')
    monkeypatch.setattr(mesh_pose.shutil, 'copy2', fail)
    import pytest
    with pytest.raises(RuntimeError, match='无法备份'):
        mesh_pose.normalize_file(str(src))
    assert src.read_bytes() == original
