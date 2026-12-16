# -*- coding: utf-8 -*-
"""纯 Python 蒙皮：模板骨骼 + 骨段权重 + GLB skin（不依赖 Blender）。

输入 mesh（GLB/OBJ/STL）→ 生成骨架、计算每顶点到骨段的权重 →
写 JOINTS_0 / WEIGHTS_0 / inverseBindMatrices / skin，导出可动画 GLB。

用法：
    python tools/skeleton_skin.py --mesh model.glb --out skinned.glb \
        --template auto [--image ref.png] [--wave]

可选 --wave 给右手加一段简单挥手动画，用来验证 skin 真的能驱动。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _seg_dist(p, a, b):
    """点 p 到线段 ab 的距离（向量化）。"""
    import numpy as np
    ab = b - a
    denom = float(np.dot(ab, ab))
    if denom < 1e-12:
        return np.linalg.norm(p - a, axis=1)
    t = np.clip(((p - a) @ ab) / denom, 0.0, 1.0)
    proj = a + t[:, None] * ab
    return np.linalg.norm(p - proj, axis=1)


def _weights(vertices, joints, max_faces):
    import numpy as np

    by_name = {n: (i, p) for i, (n, parent, p) in enumerate(joints)}
    segs = []
    for i, (name, parent, p) in enumerate(joints):
        if parent and parent in by_name:
            segs.append((i, by_name[parent][1], p))
    if not segs:
        raise RuntimeError("模板没有骨段")
    D = np.empty((len(segs), len(vertices)), dtype=np.float32)
    for k, (_i, a, b) in enumerate(segs):
        D[k] = _seg_dist(vertices, np.asarray(a), np.asarray(b))
    order = np.argsort(D, axis=0)[:2]
    d = np.take_along_axis(D, order, axis=0)
    w = 1.0 / np.maximum(d, 1e-5)
    w /= w.sum(axis=0, keepdims=True)
    joints4 = np.zeros((len(vertices), 4), dtype=np.uint16)
    weights4 = np.zeros((len(vertices), 4), dtype=np.float32)
    for k in range(2):
        joints4[:, k] = np.asarray([segs[j][0] for j in order[k]], dtype=np.uint16)
        weights4[:, k] = w[k]
    return joints4, weights4


def build(mesh_path, out_path, template="auto", max_faces=120000,
          image_path="", wave=False):
    import numpy as np
    import trimesh
    from pygltflib import (
        GLTF2, Scene, Node, Mesh, Primitive, Attributes, Accessor,
        BufferView, Buffer, Skin, Material, PbrMetallicRoughness,
        Animation, AnimationSampler, AnimationChannel, AnimationChannelTarget,
    )
    from tools.skeleton_texture import _joints, _scale_joints, _project_colors

    mesh = trimesh.load(mesh_path, force="mesh", process=False)
    if isinstance(mesh, trimesh.Scene):
        mesh = trimesh.util.concatenate(tuple(mesh.geometry.values()))
    if not isinstance(mesh, trimesh.Trimesh) or not len(mesh.faces):
        raise RuntimeError("没有可用的三角网格")
    if max_faces and len(mesh.faces) > max_faces:
        mesh = mesh.simplify_quadric_decimation(face_count=max_faces)

    V = np.asarray(mesh.vertices, dtype=np.float32)
    N = np.asarray(mesh.vertex_normals, dtype=np.float32)
    F = np.asarray(mesh.faces, dtype=np.uint32)
    lo, hi = np.asarray(mesh.bounds[0]), np.asarray(mesh.bounds[1])
    kind = template
    if kind == "auto":
        ext = hi - lo
        kind = "humanoid" if ext[2] > 1.25 * max(ext[0], ext[1]) else "axis"
    joints = _scale_joints(_joints(kind, (lo, hi)), (lo, hi))
    J = len(joints)
    j4, w4 = _weights(V, joints, max_faces)

    blob = bytearray()

    def add(arr, comp, typ, target=None, normalized=False, minmax=False):
        nonlocal blob
        raw = np.ascontiguousarray(arr).tobytes()
        while len(blob) % 4:
            blob.append(0)
        off = len(blob)
        blob.extend(raw)
        bv = BufferView(buffer=0, byteOffset=off, byteLength=len(raw))
        if target:
            bv.target = target
        idx = len(accessors)
        acc = Accessor(bufferView=len(bufferViews), componentType=comp, count=int(len(arr)),
                       type=typ, normalized=normalized)
        if minmax:
            acc.min = [float(x) for x in np.min(arr, axis=0)]
            acc.max = [float(x) for x in np.max(arr, axis=0)]
        accessors.append(acc)
        bufferViews.append(bv)
        return idx

    accessors, bufferViews = [], []
    a_pos = add(V, 5126, "VEC3", 34962, minmax=True)
    a_nrm = add(N, 5126, "VEC3", 34962)
    a_idx = add(F.reshape(-1), 5125, "SCALAR", 34963)
    a_j = add(j4, 5123, "VEC4", 34962)
    a_w = add(w4, 5126, "VEC4", 34962)

    attrs = Attributes(POSITION=a_pos, NORMAL=a_nrm, JOINTS_0=a_j, WEIGHTS_0=a_w)
    texture_data = None
    if not image_path and isinstance(mesh.visual, trimesh.visual.TextureVisuals):
        material = mesh.visual.material
        image = getattr(material, 'image', None)
        if image is None:
            image = getattr(material, 'baseColorTexture', None)
        if image is not None and mesh.visual.uv is not None:
            import io
            image_bytes = io.BytesIO()
            image.save(image_bytes, format='PNG')
            texture_data = image_bytes.getvalue()
            attrs.TEXCOORD_0 = add(np.asarray(mesh.visual.uv, dtype=np.float32),5126,'VEC2',34962)
    if image_path:
        cols = _project_colors(mesh, image_path)
        rgba = np.concatenate([cols, np.full((len(cols), 1), 255, np.uint8)], axis=1)
        a_col = add(rgba, 5121, "VEC4", 34962, normalized=True)
        attrs.COLOR_0 = a_col

    # 骨架节点：mesh 节点 0，关节节点 1..J
    nodes = [Node(name="skinned_mesh", mesh=0, skin=0)]
    name_to_idx = {}
    for i, (name, parent, p) in enumerate(joints):
        name_to_idx[name] = 1 + i
    for i, (name, parent, p) in enumerate(joints):
        parent_pos = np.zeros(3) if not parent else np.asarray(
            next(q for n, _, q in joints if n == parent), dtype=float)
        t = (np.asarray(p, dtype=float) - parent_pos).tolist()
        children = [1 + k for k, (n, par, _q) in enumerate(joints) if par == name]
        nodes.append(Node(name=name, translation=t, children=children or None))
    root_idx = name_to_idx[joints[0][0]]

    ibms = []
    for _n, _p, pos in joints:
        m = np.eye(4, dtype=np.float32)
        m[:3, 3] = -np.asarray(pos, dtype=float)
        ibms.append(m.T.reshape(-1).tolist())
    a_ibm = add(np.asarray(ibms, dtype=np.float32), 5126, "MAT4")
    skin = Skin(name="xingshu_skin", joints=[1 + i for i in range(J)],
                inverseBindMatrices=a_ibm, skeleton=root_idx)

    mat = Material(name="xingshu_skin_mat", doubleSided=True,
                   pbrMetallicRoughness=PbrMetallicRoughness(
                       baseColorFactor=[0.8, 0.8, 0.8, 1.0],
                       metallicFactor=0.0, roughnessFactor=0.7))
    images, textures = [], []
    if texture_data:
        from pygltflib import Image, Texture, TextureInfo
        while len(blob) % 4:
            blob.append(0)
        view = len(bufferViews)
        bufferViews.append(BufferView(buffer=0, byteOffset=len(blob),byteLength=len(texture_data)))
        blob.extend(texture_data)
        images = [Image(bufferView=view,mimeType='image/png')]
        textures = [Texture(source=0)]
        mat.pbrMetallicRoughness.baseColorTexture = TextureInfo(index=0)
        mat.pbrMetallicRoughness.baseColorFactor = [1,1,1,1]
    prim = Primitive(attributes=attrs, indices=a_idx, material=0)
    meshes = [Mesh(name="mesh", primitives=[prim])]
    gltf = GLTF2(
        scene=0,
        scenes=[Scene(nodes=[0, root_idx])],
        nodes=nodes, meshes=meshes, skins=[skin], materials=[mat],images=images,textures=textures,
        accessors=accessors, bufferViews=bufferViews,
        buffers=[Buffer(byteLength=len(blob))],
    )
    if wave:
        hand = name_to_idx.get("hand.R") or name_to_idx.get("hand.L")
        if hand:
            a_t = add(np.asarray([0.0, 0.5, 1.0], np.float32), 5126, "SCALAR")
            accessors[a_t].min, accessors[a_t].max = [0.0], [1.0]
            ang = np.deg2rad(25.0)
            q = [0.0, float(np.sin(ang / 2)), 0.0, float(np.cos(ang / 2))]
            a_q = add(np.asarray([[0, 0, 0, 1], q, [0, 0, 0, 1]], np.float32),
                      5126, "VEC4")
            gltf.animations = [Animation(
                name="wave",
                samplers=[AnimationSampler(input=a_t, output=a_q, interpolation="LINEAR")],
                channels=[AnimationChannel(
                    sampler=0,
                    target=AnimationChannelTarget(node=hand, path="rotation"))])]

    gltf.buffers[0].byteLength = len(blob)
    gltf.set_binary_blob(bytes(blob))
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    gltf.save_binary(str(out))
    return {"ok": True, "out": str(out), "template": kind, "faces": int(len(F)),
            "vertices": int(len(V)), "joints": J, "wave": bool(wave),
            "textured": bool(image_path or texture_data)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="纯 Python 蒙皮（GLB skin）")
    ap.add_argument("--mesh", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--template", default="auto",
                    choices=["auto", "humanoid", "quadruped", "axis"])
    ap.add_argument("--max-faces", type=int, default=120000)
    ap.add_argument("--image", default="")
    ap.add_argument("--wave", action="store_true")
    ns = ap.parse_args(argv)
    try:
        print(build(ns.mesh, ns.out, ns.template, ns.max_faces, ns.image, ns.wave))
    except Exception as e:                                  # noqa: BLE001
        print(f"失败：{type(e).__name__}: {e}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
