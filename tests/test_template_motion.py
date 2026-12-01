import os
import shutil
import subprocess
from pathlib import Path

import pytest

from backend import template_motion


def test_unknown_motion_rejected():
    with pytest.raises(ValueError):
        template_motion.action_for('fly.bvh')
    assert template_motion.action_for('141_16_wave_hello.bvh') == 'wave'
    assert template_motion.action_for('111_37_wave.bvh') == 'wave'
    assert template_motion.action_for('113_02_bow.bvh') == 'bow'
    with pytest.raises(ValueError, match='冲突'):
        template_motion.action_for('111_wave_bow.bvh')


def test_missing_model_rejected(tmp_path):
    with pytest.raises(ValueError, match='GLB'):
        template_motion.animate(str(tmp_path / 'missing.glb'), str(tmp_path), 'walk')


def test_real_blender_animates_skin_and_rejects_static(tmp_path):
    blender = os.environ.get('FORGEFORM_BLENDER') or shutil.which('blender') or \
        r'D:\tools\blender\blender-4.2.23-windows-x64\blender.exe'
    if not Path(blender).is_file():
        pytest.skip('Blender not installed')
    script = tmp_path / 'fixture.py'
    script.write_text('''import bpy, sys
out, group = sys.argv[sys.argv.index("--")+1:]
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_cube_add()
mesh = bpy.context.object
bpy.ops.object.armature_add()
arm = bpy.context.object
bpy.ops.object.mode_set(mode="EDIT")
for name in ["root", "chest", "upper_arm.L", "upper_arm.R", "thigh.L", "thigh.R"]:
    b = arm.data.edit_bones.new(name)
    b.head = (0,0,0); b.tail = (0,0,1)
bpy.ops.object.mode_set(mode="OBJECT")
v = mesh.vertex_groups.new(name=group)
v.add(list(range(len(mesh.data.vertices))), 1, "REPLACE")
mod = mesh.modifiers.new("Armature", "ARMATURE"); mod.object = arm
mesh.parent = arm
bpy.ops.export_scene.gltf(filepath=out, export_format="GLB", export_skins=True)
''', encoding='utf-8')
    def fixture(name, group):
        path = tmp_path / name
        subprocess.run([str(blender), '-b', '--factory-startup', '--python-exit-code', '1',
                        '--python', str(script), '--', str(path), group], check=True,
                       capture_output=True, timeout=120)
        return path

    src = fixture('weighted.glb', 'thigh.L')
    original = src.read_bytes()
    result = template_motion.animate(str(src), str(tmp_path / 'results'), 'walk')
    assert src.read_bytes() == original
    assert template_motion._check_animation(Path(result['path'])) > 0
    assert result['quality']['checked'] is False
    assert result['quality']['unchecked_meshes']

    static = fixture('unweighted_for_walk.glb', 'root')
    with pytest.raises(RuntimeError, match='未使网格发生可检测形变'):
        template_motion.animate(str(static), str(tmp_path / 'results'), 'walk')
