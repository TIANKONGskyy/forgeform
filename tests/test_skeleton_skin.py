# -*- coding: utf-8 -*-
import trimesh
from pygltflib import GLTF2

from tools.skeleton_skin import build


def test_skin_glb_has_joints_weights_and_wave(tmp_path):
    mesh = trimesh.creation.box(extents=[1, 1, 2])
    src = tmp_path / "box.obj"
    mesh.export(src)
    out = tmp_path / "skin.glb"
    r = build(str(src), str(out), template="humanoid", max_faces=0, wave=True)
    assert r["ok"] and out.is_file()
    g = GLTF2().load(str(out))
    assert g.skins and len(g.skins[0].joints) == r["joints"]
    attrs = g.meshes[0].primitives[0].attributes
    assert attrs.JOINTS_0 is not None and attrs.WEIGHTS_0 is not None
    assert attrs.COLOR_0 is None
    assert g.animations and g.animations[0].name == "wave"
