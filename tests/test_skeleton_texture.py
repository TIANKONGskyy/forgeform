# -*- coding: utf-8 -*-
from pathlib import Path

from PIL import Image
import trimesh

from tools.skeleton_texture import build


def test_bone_lines_and_projected_texture(tmp_path):
    mesh = trimesh.creation.box(extents=[1, 1, 2])
    mesh_path = tmp_path / "box.obj"
    mesh.export(mesh_path)
    img = Image.new("RGB", (32, 32), (200, 30, 20))
    img_path = tmp_path / "ref.png"
    img.save(img_path)
    out = tmp_path / "out.glb"
    r = build(str(mesh_path), str(img_path), str(out), template="axis", max_faces=0)
    assert r["ok"] and out.is_file()
    scene = trimesh.load(out)
    assert "mesh" in scene.geometry and "skeleton_lines" in scene.geometry
    mesh_out = scene.geometry["mesh"]
    assert mesh_out.visual.uv is not None
    assert mesh_out.visual.material.baseColorTexture is not None
