"""Blender worker: animate a ForgeForm template humanoid skin in-place.

This is a small procedural preset, not motion capture or general retargeting.
Runs in an isolated Blender process and writes a new GLB.
"""
import json
import math
import os
import sys

import bpy
import numpy as np

sys.path.insert(0, os.path.dirname(__file__))
from motion_quality import edge_stretch


def main():
    args = sys.argv[sys.argv.index('--') + 1:]
    if len(args) != 3:
        raise ValueError('expected input.glb output.glb action')
    src, dst, action = args
    if action not in {'walk', 'run', 'wave', 'bow', 'idle'}:
        raise ValueError('unsupported action')
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=src)
    arms = [o for o in bpy.context.scene.objects if o.type == 'ARMATURE']
    if len(arms) != 1:
        raise ValueError('需要恰好一个模板人形骨架')
    arm = arms[0]
    bones = arm.pose.bones
    required = {'root', 'chest', 'upper_arm.L', 'upper_arm.R', 'thigh.L', 'thigh.R'}
    missing = sorted(required - set(bones.keys()))
    if missing:
        raise ValueError('仅支持铸想人形模板骨架；缺少关节: ' + ', '.join(missing))
    meshes = [o for o in bpy.context.scene.objects if o.type == 'MESH' and
              any(m.type == 'ARMATURE' and m.object == arm for m in o.modifiers)]
    if not meshes:
        raise ValueError('模型未绑定蒙皮网格')
    for pb in bones:
        pb.rotation_mode = 'XYZ'
        pb.rotation_euler = (0, 0, 0)
    arm.animation_data_clear()
    scene = bpy.context.scene
    def vertices(frame):
        scene.frame_set(frame)
        depsgraph = bpy.context.evaluated_depsgraph_get()
        coords = []
        for obj in meshes:
            evaluated = obj.evaluated_get(depsgraph)
            mesh = evaluated.to_mesh()
            try:
                coords.append(np.asarray([tuple(evaluated.matrix_world @ v.co)
                                          for v in mesh.vertices], dtype=np.float64))
            finally:
                evaluated.to_mesh_clear()
        return coords

    rest = vertices(1)
    edges = []
    for obj in meshes:
        indices = np.empty(len(obj.data.edges) * 2, dtype=np.int32)
        obj.data.edges.foreach_get('vertices', indices)
        edges.append(indices.reshape(-1, 2))
    count = 24
    for frame in range(1, count + 2):
        phase = 2 * math.pi * (frame - 1) / count
        swing = math.sin(phase)
        rotations = {}
        if action in ('walk', 'run'):
            amplitude = 0.28 if action == 'walk' else 0.48
            rotations = {'thigh.L': (amplitude*swing, 0, 0), 'thigh.R': (-amplitude*swing, 0, 0),
                         'upper_arm.L': (-0.7*amplitude*swing, 0, 0),
                         'upper_arm.R': (0.7*amplitude*swing, 0, 0)}
        elif action == 'wave':
            rotations = {'upper_arm.R': (0, 0, 0.7 + 0.18*swing)}
            if 'forearm.R' in bones:
                rotations['forearm.R'] = (0, 0, 0.6 + 0.22*swing)
        elif action == 'bow':
            rotations = {'chest': (0.25 * (1 - math.cos(phase)), 0, 0)}
        else:
            rotations = {'chest': (0.025*swing, 0, 0)}
        for name, rotation in rotations.items():
            pb = bones[name]
            pb.rotation_euler = rotation
            pb.keyframe_insert(data_path='rotation_euler', frame=frame)
    bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, count + 1
    bpy.context.scene.render.fps = 24
    # An animation track alone does not prove that it affects this mesh. Reject
    # an incompatible or unweighted rig rather than returning a static model.
    baseline = vertices(1)
    if not baseline or not any(len(points) for points in baseline):
        raise ValueError('蒙皮网格没有顶点')
    max_distance_sq = 0.0
    checked = 0
    unchecked = set()
    worst_fraction = 0.0
    for frame in (1, 7, 13, 19):
        posed = baseline if frame == 1 else vertices(frame)
        for obj, before, initial, current, indices in zip(meshes, rest, baseline, posed, edges):
            if initial.shape != current.shape:
                raise ValueError('动画评估时网格顶点数发生变化')
            if len(current):
                max_distance_sq = max(max_distance_sq, float(np.max(np.sum((initial-current)**2, axis=1))))
            result = edge_stretch(before, current, indices)
            if not result['checked']:
                unchecked.add(obj.name)
                print(f"[motion-quality] {obj.name} 第 {frame} 帧：{result['reason']}", flush=True)
                continue
            checked += 1
            worst_fraction = max(worst_fraction, result['fraction'])
            print(f"[motion-quality] {obj.name} 第 {frame} 帧："
                  f"{result['fraction']:.2%} 的边超过原长 {result['stretch_limit']:.1f} 倍；"
                  f"阈值 {result['fraction_limit']:.2%}（{result['edges']} 条边）", flush=True)
            if not result['pass']:
                raise ValueError(f"动作变形过大：{obj.name} 第 {frame} 帧有 "
                                 f"{result['fraction']:.2%} 的边超过原长 {result['stretch_limit']:.1f} 倍"
                                 f"（阈值 {result['fraction_limit']:.2%}）；建议修正骨架权重")
    if max_distance_sq < 1e-14:
        raise ValueError('动作未使网格发生可检测形变；请检查骨骼权重和模型类型')
    if not checked:
        print('[motion-quality] 网格过小，未进行拉伸质量判定；需人工检查。', flush=True)
    print('MOTION_QUALITY ' + json.dumps({'checked': bool(checked),
          'unchecked_meshes': sorted(unchecked), 'max_fraction': worst_fraction,
          'stretch_limit': 2.0, 'fraction_limit': 0.01}), flush=True)
    scene.frame_set(1)
    bpy.ops.export_scene.gltf(filepath=dst, export_format='GLB', export_animations=True,
                              export_animation_mode='ACTIVE_ACTIONS', export_skins=True,
                              export_frame_range=True)


if __name__ == '__main__':
    main()
