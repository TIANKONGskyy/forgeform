# -*- coding: utf-8 -*-
"""骨骼线 + 投影贴图（纯 Python，不调用 Blender/ComfyUI）。

- 骨骼线：按模板在模型包围盒里生成骨段，导出为独立的高亮管状几何；
- 贴图：把参考图按顶点法线做三平面投影，写成顶点色（无 UV 依赖）；
- 输出 GLB 可直接在铸想/Three.js 里看，骨骼线是单独节点，方便开关。

用法：
    python tools/skeleton_texture.py --mesh model.glb --image ref.png \
        --out model_skinned.glb --template auto
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _tube(a, b, radius):
    import numpy as np
    import trimesh
    a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    vec = b - a
    h = float(np.linalg.norm(vec))
    if h < 1e-9:
        return None
    cyl = trimesh.creation.cylinder(radius=radius, height=h, sections=8)
    T = trimesh.geometry.align_vectors([0, 0, 1], vec / h)
    T[:3, 3] = (a + b) / 2
    cyl.apply_transform(T)
    return cyl


def _joints(kind: str, bounds):
    """返回 [(name, parent, xyz), ...]，坐标是包围盒归一化后的 0–1。"""
    if kind == "humanoid":
        return [
            ("hips", None, (0.50, 0.50, 0.42)),
            ("spine", "hips", (0.50, 0.50, 0.56)),
            ("chest", "spine", (0.50, 0.50, 0.70)),
            ("neck", "chest", (0.50, 0.50, 0.82)),
            ("head", "neck", (0.50, 0.50, 0.93)),
            ("shoulder.L", "chest", (0.35, 0.50, 0.74)),
            ("elbow.L", "shoulder.L", (0.25, 0.50, 0.60)),
            ("hand.L", "elbow.L", (0.20, 0.50, 0.48)),
            ("shoulder.R", "chest", (0.65, 0.50, 0.74)),
            ("elbow.R", "shoulder.R", (0.75, 0.50, 0.60)),
            ("hand.R", "elbow.R", (0.80, 0.50, 0.48)),
            ("hip.L", "hips", (0.42, 0.50, 0.40)),
            ("knee.L", "hip.L", (0.42, 0.50, 0.22)),
            ("foot.L", "knee.L", (0.42, 0.50, 0.04)),
            ("hip.R", "hips", (0.58, 0.50, 0.40)),
            ("knee.R", "hip.R", (0.58, 0.50, 0.22)),
            ("foot.R", "knee.R", (0.58, 0.50, 0.04)),
        ]
    if kind == "quadruped":
        return [
            ("hips", None, (0.30, 0.50, 0.55)),
            ("spine", "hips", (0.50, 0.50, 0.60)),
            ("neck", "spine", (0.70, 0.50, 0.68)),
            ("head", "neck", (0.85, 0.50, 0.72)),
            ("legFL", "spine", (0.68, 0.30, 0.45)),
            ("footFL", "legFL", (0.68, 0.30, 0.05)),
            ("legFR", "spine", (0.68, 0.70, 0.45)),
            ("footFR", "legFR", (0.68, 0.70, 0.05)),
            ("legBL", "hips", (0.32, 0.30, 0.45)),
            ("footBL", "legBL", (0.32, 0.30, 0.05)),
            ("legBR", "hips", (0.32, 0.70, 0.45)),
            ("footBR", "legBR", (0.32, 0.70, 0.05)),
        ]
    # 硬表面/通用：一条主轴 + 两端节点
    return [("axis.a", None, (0.5, 0.5, 0.08)),
            ("axis.b", "axis.a", (0.5, 0.5, 0.50)),
            ("axis.c", "axis.b", (0.5, 0.5, 0.92))]


def _scale_joints(joints, bounds):
    lo, hi = bounds
    size = hi - lo
    out = []
    for name, parent, p in joints:
        xyz = lo + size * __import__("numpy").asarray(p, dtype=float)
        out.append((name, parent, xyz))
    return out


def _bone_mesh(joints, radius):
    import trimesh
    segs = []
    by_name = {n: p for n, _, p in joints}
    for name, parent, p in joints:
        if parent and parent in by_name:
            m = _tube(by_name[parent], p, radius)
            if m is not None:
                segs.append(m)
    if not segs:
        return None
    return trimesh.util.concatenate(segs)


def _project_colors(mesh, image_path):
    """三平面投影：按顶点主法线方向从参考图取色。"""
    import numpy as np
    from PIL import Image

    img = np.asarray(Image.open(image_path).convert("RGB"), dtype=np.float32) / 255.0
    h, w = img.shape[:2]
    v = np.asarray(mesh.vertices, dtype=float)
    n = np.asarray(mesh.vertex_normals, dtype=float)
    lo, hi = v.min(0), v.max(0)
    size = np.maximum(hi - lo, 1e-9)
    u = (v[:, 0] - lo[0]) / size[0]
    t = 1.0 - (v[:, 2] - lo[2]) / size[2]
    s = (v[:, 1] - lo[1]) / size[1]
    ax = np.abs(n)
    dom = ax.argmax(1)
    px = np.where(dom == 0, s, u)
    py = np.where(dom == 2, s, t)
    xi = np.clip((px * (w - 1)).astype(int), 0, w - 1)
    yi = np.clip((py * (h - 1)).astype(int), 0, h - 1)
    rgb = img[yi, xi]
    # 背向面稍微压暗，避免正反面同色
    shade = np.where(dom == 2, 0.85, 1.0)[:, None]
    return np.clip(rgb * shade * 255, 0, 255).astype(np.uint8)


def _uv_bake(mesh, colors, size=1024):
    """xatlas 展开 UV，把顶点色按面烘成真正的贴图（不依赖 ComfyUI/Blender）。"""
    import numpy as np
    import xatlas
    import trimesh
    from PIL import Image, ImageDraw

    vmapping, indices, uvs = xatlas.parametrize(
        np.asarray(mesh.vertices, dtype=np.float32),
        np.asarray(mesh.faces, dtype=np.uint32))
    verts = np.asarray(mesh.vertices, dtype=np.float64)[vmapping]
    cols = np.asarray(colors, dtype=np.uint8)[vmapping]
    tex = Image.new("RGB", (size, size), (220, 220, 220))
    draw = ImageDraw.Draw(tex)
    uv = np.asarray(uvs, dtype=float)
    for tri in np.asarray(indices):
        c = cols[tri].mean(0).astype(int)
        pts = [(float(uv[i, 0]) * (size - 1), (1.0 - float(uv[i, 1])) * (size - 1))
               for i in tri]
        draw.polygon(pts, fill=tuple(int(x) for x in c))
    out = trimesh.Trimesh(vertices=verts, faces=np.asarray(indices),
                          process=False)
    out.visual = trimesh.visual.TextureVisuals(uv=np.asarray(uvs), image=tex)
    return out


def build(mesh_path, image_path, out_path, template="auto", max_faces=80000,
          bone_radius=0.006, uv_texture=True):
    import numpy as np
    import trimesh

    mesh = trimesh.load(mesh_path, force="mesh", process=False)
    if isinstance(mesh, trimesh.Scene):
        mesh = trimesh.util.concatenate(tuple(mesh.geometry.values()))
    if not isinstance(mesh, trimesh.Trimesh) or len(mesh.faces) == 0:
        raise RuntimeError("没有可用的三角网格")
    if max_faces and len(mesh.faces) > max_faces:
        mesh = mesh.simplify_quadric_decimation(face_count=max_faces)
    lo, hi = np.asarray(mesh.bounds[0]), np.asarray(mesh.bounds[1])

    kind = template
    if kind == "auto":
        ext = hi - lo
        kind = "humanoid" if ext[2] > 1.25 * max(ext[0], ext[1]) else "axis"
    joints = _scale_joints(_joints(kind, (lo, hi)), (lo, hi))
    radius = max(float(np.max(hi - lo)) * bone_radius, 1e-4)
    bones = _bone_mesh(joints, radius)
    if bones is not None:
        bones.visual = trimesh.visual.ColorVisuals(
            face_colors=np.tile(np.array([40, 230, 170, 255], dtype=np.uint8),
                                (len(bones.faces), 1)))

    if image_path:
        cols = _project_colors(mesh, image_path)
    else:
        cols = np.tile(np.array([180, 180, 180], dtype=np.uint8), (len(mesh.vertices), 1))
    if uv_texture:
        mesh = _uv_bake(mesh, cols)
    else:
        mesh.visual = trimesh.visual.ColorVisuals(mesh, vertex_colors=cols)

    scene = trimesh.Scene()
    scene.add_geometry(mesh, node_name="mesh", geom_name="mesh")
    if bones is not None:
        scene.add_geometry(bones, node_name="skeleton_lines", geom_name="skeleton_lines")
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    scene.export(out)
    return {"ok": True, "out": str(out), "template": kind,
            "faces": int(len(mesh.faces)), "vertices": int(len(mesh.vertices)),
            "bones": len(joints) - 1, "textured": bool(image_path)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="骨骼线 + 投影贴图（纯 Python）")
    ap.add_argument("--mesh", required=True)
    ap.add_argument("--image", default="")
    ap.add_argument("--out", required=True)
    ap.add_argument("--template", default="auto",
                    choices=["auto", "humanoid", "quadruped", "axis"])
    ap.add_argument("--max-faces", type=int, default=80000)
    ap.add_argument("--bone-radius", type=float, default=0.006)
    ns = ap.parse_args(argv)
    try:
        print(build(ns.mesh, ns.image, ns.out, ns.template, ns.max_faces, ns.bone_radius))
    except Exception as e:                                  # noqa: BLE001
        print(f"失败：{type(e).__name__}: {e}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
