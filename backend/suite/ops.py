# -*- coding: utf-8 -*-
"""P0-A 3D 直接编辑 ops（不重跑生成模型）。

约定：
  · 几何以 STL 为规范（mm、Z-up、底部落地）；GLB 只做展示/交付（导出时转 Y-up）。
  · 每个 op 写新版本目录：model.stl / model.glb / meta.json。
  · 材质：改颜色/金属/粗糙度会变成平涂 PBR（清除贴图）；贴图后颜色由贴图决定，
    再改颜色即恢复平涂——前端会提示。
  · 贴图复用 tools/skeleton_texture 的正面投影 + UV 烘焙（纯 CPU、离线）。
"""
from __future__ import annotations

import json
import math
import re
import time
from pathlib import Path
from typing import Any

import numpy as np
import trimesh

from .store import SuiteError

DEFAULT_MATERIAL = {"color": "#b9b2a4", "metallic": 0.0, "roughness": 0.68}

COLOR_NAMES = {
    "朱砂红": "#d93a2f", "中国红": "#c8102e", "大红": "#d62828", "红色": "#d93a2f", "红": "#d93a2f",
    "橙色": "#f97316", "橘色": "#f97316", "橙": "#f97316",
    "黄色": "#eab308", "黄": "#eab308", "金色": "#d4a017", "金": "#d4a017",
    "绿色": "#22a35a", "绿": "#22a35a", "青色": "#14b8a6", "青": "#14b8a6",
    "蓝色": "#3b82f6", "蓝": "#3b82f6", "天蓝": "#38bdf8",
    "紫色": "#8b5cf6", "紫": "#8b5cf6", "粉色": "#f472b6", "粉": "#f472b6",
    "黑色": "#1c1c1e", "黑": "#1c1c1e", "白色": "#f2ede2", "白": "#f2ede2",
    "灰色": "#8a8a8a", "灰": "#8a8a8a", "银色": "#c0c4cc", "银": "#c0c4cc",
    "棕色": "#8b5a2b", "棕": "#8b5a2b", "咖啡色": "#6f4e37", "卡其色": "#b8a680",
    "米色": "#e7d8bd", "奶白": "#f4ecd8", "原木色": "#c89b6a",
}

OP_SPECS = [
    {"name": "mesh.resize", "label": "尺寸", "desc": "按高度(mm)或比例等比缩放；可分别指定宽/深",
     "params": [{"name": "height_mm", "label": "高度 mm", "type": "number"},
                {"name": "scale", "label": "缩放倍数", "type": "number"},
                {"name": "width_mm", "label": "宽 mm", "type": "number"},
                {"name": "depth_mm", "label": "深 mm", "type": "number"}]},
    {"name": "mesh.trim_base", "label": "切底", "desc": "自动探测底座或切掉底部 N mm，切面封口",
     "params": [{"name": "auto", "label": "自动", "type": "bool"},
                {"name": "bottom_mm", "label": "切掉底部 mm", "type": "number"},
                {"name": "fallback_mm", "label": "探测失败兜底 mm", "type": "number"}]},
    {"name": "mesh.decimate", "label": "减面", "desc": "二次误差简化到目标面数或比例",
     "params": [{"name": "target_faces", "label": "目标面数", "type": "integer"},
                {"name": "ratio", "label": "保留比例 0-1", "type": "number"}]},
    {"name": "mesh.set_material", "label": "颜色/材质", "desc": "平涂 PBR：颜色/金属度/粗糙度（会替换贴图）",
     "params": [{"name": "color", "label": "颜色", "type": "color"},
                {"name": "metallic", "label": "金属度", "type": "number"},
                {"name": "roughness", "label": "粗糙度", "type": "number"}]},
    {"name": "mesh.set_texture", "label": "贴图", "desc": "参考图正面投影 + UV 烘焙（纯 CPU）",
     "params": [{"name": "image_ref", "label": "参考图", "type": "image_ref"},
                {"name": "image_base64", "label": "上传图", "type": "image"}]},
    {"name": "mesh.rename", "label": "改名", "desc": "只改作品名，不重算几何",
     "params": [{"name": "title", "label": "新名字", "type": "string"}]},
]


def op_names() -> list[str]:
    return [o["name"] for o in OP_SPECS]


# ── 颜色/材质 ────────────────────────────────────────────────────
def normalize_color(value: Any) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    if raw in COLOR_NAMES:
        return COLOR_NAMES[raw]
    m = re.fullmatch(r"#?([0-9a-fA-F]{6})", raw)
    if m:
        return "#" + m.group(1).lower()
    m = re.fullmatch(r"#?([0-9a-fA-F]{3})", raw)
    if m:
        return "#" + "".join(c * 2 for c in m.group(1).lower())
    for name in sorted(COLOR_NAMES, key=len, reverse=True):
        if name in raw:
            return COLOR_NAMES[name]
    raise SuiteError(f"不认识的颜色：{raw}")


def hex_to_rgb(value: str) -> tuple[int, int, int]:
    v = normalize_color(value)
    return int(v[1:3], 16), int(v[3:5], 16), int(v[5:7], 16)


def _clamp01(v: Any, default: float) -> float:
    try:
        return max(0.0, min(1.0, float(v)))
    except Exception:
        return float(default)


def _material_or_default(material: dict | None) -> dict:
    m = dict(DEFAULT_MATERIAL)
    if isinstance(material, dict):
        for k in ("color", "metallic", "roughness"):
            if k in material and material[k] is not None:
                m[k] = material[k]
    try:
        m["color"] = normalize_color(m["color"])
    except Exception:
        m["color"] = DEFAULT_MATERIAL["color"]
    m["metallic"] = _clamp01(m.get("metallic"), 0.0)
    m["roughness"] = _clamp01(m.get("roughness"), 0.68)
    return m


# ── 读写 ────────────────────────────────────────────────────────
def load_geometry(path: str | Path) -> tuple[trimesh.Trimesh, dict]:
    """读 STL/GLB；STL 为 mm/Z-up 规范；GLB-only 时若明显是米制则归一到 80mm。"""
    p = Path(path)
    info: dict[str, Any] = {"units": "mm", "scaled_from_glb": False}
    mesh = trimesh.load(str(p), force="mesh", process=True)
    if isinstance(mesh, trimesh.Scene):
        geoms = [g for g in mesh.geometry.values() if isinstance(g, trimesh.Trimesh) and len(g.faces)]
        if not geoms:
            raise SuiteError("没有可用的三角网格")
        mesh = trimesh.util.concatenate(tuple(geoms))
    if not isinstance(mesh, trimesh.Trimesh) or len(mesh.faces) == 0:
        raise SuiteError("没有可用的三角网格")
    if p.suffix.lower() in (".glb", ".gltf"):
        ext = np.asarray(mesh.extents, dtype=float)
        if ext.max() > 0 and ext.max() < 10:
            mesh.apply_scale(80.0 / float(ext.max()))
            info["scaled_from_glb"] = True
            info["units"] = "mm(normalized 80mm from GLB units)"
        elif ext.max() > 0:
            info["units"] = "mm"
    return mesh, info


def read_initial_material(glb_path: str | Path | None) -> dict | None:
    if not glb_path or not Path(glb_path).is_file():
        return None
    try:
        scene = trimesh.load(str(glb_path), force="scene", process=False)
        geoms = list(scene.geometry.values()) if isinstance(scene, trimesh.Scene) else [scene]
        for g in geoms:
            mat = getattr(getattr(g, "visual", None), "material", None)
            if mat is None:
                continue
            bcf = getattr(mat, "baseColorFactor", None)
            if bcf is not None:
                arr = np.asarray(bcf).reshape(-1)
                if len(arr) >= 3:
                    r, g_, b = [int(max(0, min(255, round(float(x))))) for x in arr[:3]]
                    return {"color": f"#{r:02x}{g_:02x}{b:02x}",
                            "metallic": float(getattr(mat, "metallicFactor", 0.0) or 0.0),
                            "roughness": float(getattr(mat, "roughnessFactor", 0.68) or 0.68)}
    except Exception:
        pass
    return None


def _apply_rotation(trimesh_obj: trimesh.Trimesh) -> trimesh.Trimesh:
    out = trimesh_obj.copy()
    out.apply_transform(trimesh.transformations.rotation_matrix(-math.pi / 2, [1, 0, 0]))
    return out


def export_glb(mesh: trimesh.Trimesh, path: str | Path, material: dict,
               texture_source: str | None = None, suite_dir: str | Path | None = None,
               texture_size: int = 1024) -> None:
    """从规范 mesh( Z-up, mm ) 导出 Y-up GLB；可选投影贴图。"""
    import trimesh.visual.material as tmat

    m = _material_or_default(material)
    rgb = hex_to_rgb(m["color"])
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    out = mesh.copy()
    tex_path = None
    if texture_source:
        cand = Path(texture_source)
        if not cand.is_absolute() and suite_dir is not None:
            cand = Path(suite_dir) / cand
        if cand.is_file():
            tex_path = cand
    if tex_path is not None:
        try:
            from tools.skeleton_texture import _project_colors, _uv_bake
            cols = _project_colors(out, str(tex_path))
            out = _uv_bake(out, cols, size=texture_size)
            # _uv_bake 返回 SimpleMaterial；要保留贴图 + 控制 PBR 参数，换成 PBRMaterial
            uv = getattr(out.visual, "uv", None)
            old_mat = getattr(out.visual, "material", None)
            tex_img = getattr(old_mat, "baseColorTexture", None) or getattr(old_mat, "image", None)
            out.visual = trimesh.visual.TextureVisuals(
                uv=uv,
                material=tmat.PBRMaterial(name="ForgeFormProjected",
                                          baseColorTexture=tex_img,
                                          baseColorFactor=[255, 255, 255, 255],
                                          metallicFactor=m["metallic"],
                                          roughnessFactor=m["roughness"]))
        except Exception as exc:
            raise SuiteError(f"贴图烘焙失败：{type(exc).__name__}: {exc}")
    else:
        out.visual = trimesh.visual.TextureVisuals(material=tmat.PBRMaterial(
            name="ForgeFormFlat", baseColorFactor=[rgb[0], rgb[1], rgb[2], 255],
            metallicFactor=m["metallic"], roughnessFactor=m["roughness"]))
    # STL 规范是 Z-up；GLB/glTF 约定 Y-up（高度到 Y 轴）
    out = _apply_rotation(out)
    try:
        out.export(p)
    except Exception as exc:
        raise SuiteError(f"GLB 导出失败：{type(exc).__name__}: {exc}")


def compute_metrics(mesh: trimesh.Trimesh, material: dict, texture_source: str | None,
                    glb_path: Path, stl_path: Path) -> dict:
    m = _material_or_default(material)
    try:
        comps = len(mesh.split(only_watertight=False))
    except Exception:
        comps = 1
    ext = [round(float(x), 2) for x in np.asarray(mesh.extents).reshape(-1)[:3]]
    return {
        "faces": int(len(mesh.faces)), "verts": int(len(mesh.vertices)),
        "watertight": bool(mesh.is_watertight),
        "extents_mm": ext,
        "volume_mm3": round(float(abs(mesh.volume)), 2) if mesh.is_watertight else None,
        "components": comps,
        "material": {"color": m["color"], "metallic": m["metallic"], "roughness": m["roughness"]},
        "texture": {"applied": bool(texture_source), "source": texture_source or None},
        "files": {"glb_bytes": glb_path.stat().st_size if glb_path.is_file() else 0,
                  "stl_bytes": stl_path.stat().st_size if stl_path.is_file() else 0},
    }


def _largest_component(mesh: trimesh.Trimesh) -> trimesh.Trimesh:
    parts = mesh.split(only_watertight=False)
    if not parts:
        return mesh
    return max(parts, key=lambda x: len(x.faces))


def _recenter(mesh: trimesh.Trimesh) -> trimesh.Trimesh:
    b = np.asarray(mesh.bounds, dtype=float)
    shift = np.array([-(b[0][0] + b[1][0]) / 2.0, -(b[0][1] + b[1][1]) / 2.0, -b[0][2]])
    mesh.apply_translation(shift)
    return mesh


def _op_resize(work: trimesh.Trimesh, params: dict) -> tuple[trimesh.Trimesh, str]:
    ext = np.asarray(work.extents, dtype=float)
    before = [round(float(x), 2) for x in ext]
    h = params.get("height_mm")
    w = params.get("width_mm")
    d = params.get("depth_mm")
    scale = params.get("scale")
    if h is None and w is None and d is None and scale is None:
        raise SuiteError("尺寸需要 height_mm / scale / width_mm / depth_mm 之一")
    if h is not None and float(h) <= 0:
        raise SuiteError("高度必须大于 0")
    fx = fy = fz = 1.0
    if h is not None:
        fz = float(h) / ext[2] if ext[2] > 1e-9 else 1.0
        fx = fy = fz
    if w is not None:
        fx = float(w) / ext[0] if ext[0] > 1e-9 else 1.0
    if d is not None:
        fy = float(d) / ext[1] if ext[1] > 1e-9 else 1.0
    if scale is not None:
        s = float(scale)
        if s <= 0 or s > 100:
            raise SuiteError("缩放倍数需在 0–100 之间")
        fx *= s
        fy *= s
        fz *= s
    if abs(fx - 1) < 1e-9 and abs(fy - 1) < 1e-9 and abs(fz - 1) < 1e-9:
        raise SuiteError("尺寸没有变化")
    work = work.copy()
    work.apply_scale([fx, fy, fz])
    work = _recenter(work)
    ext2 = [round(float(x), 2) for x in work.extents]
    return work, f"尺寸 {before} → {ext2} mm"


def _op_trim_base(work: trimesh.Trimesh, params: dict) -> tuple[trimesh.Trimesh, str]:
    from tools import trim_base as tb

    lo, hi = [float(x) for x in work.bounds[0]], [float(x) for x in work.bounds[1]]
    height = hi[2] - lo[2]
    if height <= 1e-6:
        raise SuiteError("模型高度为 0，无法切底")
    manual = params.get("bottom_mm")
    auto = bool(params.get("auto", False)) if manual is None else False
    fallback = params.get("fallback_mm", 6)
    method = ""
    cut_z = None
    if manual is not None:
        mm = float(manual)
        if mm <= 0:
            raise SuiteError("切底高度必须大于 0")
        if mm >= height * 0.95:
            raise SuiteError("切底高度不能超过模型高度的 95%")
        cut_z = lo[2] + mm
        method = "manual"
    elif auto:
        try:
            cut = tb.find_base_cut(work)
        except Exception:
            cut = None
        if cut is not None and lo[2] + height * 0.005 < float(cut) < lo[2] + height * 0.8:
            cut_z = float(cut)
            method = "auto"
        else:
            mm = float(fallback or 6)
            if mm <= 0:
                raise SuiteError("没有探测到底座；请指定要切掉的底部毫米数")
            if mm >= height * 0.95:
                raise SuiteError("兜底切底高度过大")
            cut_z = lo[2] + mm
            method = "fallback"
    else:
        raise SuiteError("切底需要 auto=true 或 bottom_mm")
    try:
        import trimesh.intersections as ti
        out = ti.slice_mesh_plane(work, plane_normal=[0, 0, 1], plane_origin=[0, 0, cut_z], cap=True)
    except Exception as exc:
        raise SuiteError(f"切底失败：{type(exc).__name__}: {exc}")
    if out is None or len(out.faces) == 0:
        raise SuiteError("切底后没有剩余几何")
    before = len(out.faces)
    out = _largest_component(out)
    out = _recenter(out)
    note = f"切掉底部 {cut_z - lo[2]:.1f} mm（{method}），保留 {len(out.faces):,} 面"
    if len(out.faces) < before:
        note += f"（清理碎块 {before:,}→{len(out.faces):,}）"
    return out, note


def _op_decimate(work: trimesh.Trimesh, params: dict) -> tuple[trimesh.Trimesh, str]:
    cur = len(work.faces)
    target = params.get("target_faces")
    ratio = params.get("ratio")
    if target is None and ratio is None:
        raise SuiteError("减面需要 target_faces 或 ratio")
    if target is not None:
        target_n = int(float(target))
    else:
        r = float(ratio)
        if not (0 < r < 1):
            raise SuiteError("ratio 需在 0–1 之间（不含 0 和 1）")
        target_n = max(200, int(round(cur * r)))
    if target_n < 200:
        raise SuiteError("目标面数至少 200")
    if target_n >= cur:
        raise SuiteError(f"目标面数 {target_n:,} 不小于当前 {cur:,}，无需减面")
    try:
        out = work.simplify_quadric_decimation(face_count=target_n)
    except Exception as exc:
        raise SuiteError(f"减面失败：{type(exc).__name__}: {exc}")
    if out is None or len(out.faces) == 0:
        raise SuiteError("减面结果为空")
    out = _recenter(out)
    return out, f"减面 {cur:,} → {len(out.faces):,} 面（目标 {target_n:,}）"


def _remove_texture(material: dict) -> dict:
    m = _material_or_default(material)
    return m


def apply_op(vdir: str | Path, op: str, params: dict, suite_dir: str | Path, *,
             current_meta: dict | None = None) -> dict:
    """在版本目录内执行一个 op（原地写 model.stl / model.glb / meta.json）。

    返回 {"message": str, "metrics": dict, "title": str|None}。
    """
    vdir = Path(vdir)
    suite_dir = Path(suite_dir)
    params = dict(params or {})
    op = str(op or "").strip()
    stl_path = vdir / "model.stl"
    glb_path = vdir / "model.glb"
    meta_path = vdir / "meta.json"
    meta = current_meta if isinstance(current_meta, dict) else {}
    if not meta:
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:
            meta = {}
    material = _material_or_default(meta.get("material") if isinstance(meta.get("material"), dict)
                                    else (meta.get("metrics") or {}).get("material"))
    tex = meta.get("texture") if isinstance(meta.get("texture"), dict) else {}
    if not tex:
        tex = (meta.get("metrics") or {}).get("texture") or {}
    texture_source = tex.get("source") if tex.get("applied") else None
    if not stl_path.is_file():
        raise SuiteError("当前版本缺少 model.stl")
    work, _ = load_geometry(stl_path)
    title = None

    if op == "mesh.resize":
        work, msg = _op_resize(work, params)
    elif op == "mesh.trim_base":
        work, msg = _op_trim_base(work, params)
    elif op == "mesh.decimate":
        work, msg = _op_decimate(work, params)
    elif op == "mesh.set_material":
        m = dict(material)
        if params.get("color") is not None:
            m["color"] = normalize_color(params.get("color"))
        if params.get("metallic") is not None:
            m["metallic"] = _clamp01(params.get("metallic"), m["metallic"])
        if params.get("roughness") is not None:
            m["roughness"] = _clamp01(params.get("roughness"), m["roughness"])
        material = _material_or_default(m)
        texture_source = None  # 平涂替换贴图
        msg = f"材质改为 {material['color']} · 金属 {material['metallic']:.2f} · 粗糙 {material['roughness']:.2f}"
    elif op == "mesh.set_texture":
        rel = params.get("image_path")
        if not rel:
            raise SuiteError("缺少贴图 image_path")
        src = Path(rel)
        if not src.is_absolute():
            src = suite_dir / rel
        if not src.is_file():
            raise SuiteError(f"贴图文件不存在：{rel}")
        # 统一存到 refs/uploads 已在外面处理；校验路径不越界
        if not src.resolve().is_relative_to(suite_dir.resolve()):
            raise SuiteError("贴图路径越界")
        texture_source = str(src.resolve().relative_to(suite_dir.resolve())).replace("\\", "/")
        msg = f"贴图：{Path(texture_source).name} → 正面投影 + UV 烘焙"
        work = work.copy()
    elif op == "mesh.rename":
        title = str(params.get("title") or "").strip()
        if not title:
            raise SuiteError("新名字不能为空")
        title = title[:40]
        work = work.copy()
        msg = f"改名为「{title}」"
    else:
        raise SuiteError(f"未知编辑操作：{op}")

    # 写 STL（规范 Z-up/mm），再从 STL 导出 GLB（Y-up）
    stl_path.parent.mkdir(parents=True, exist_ok=True)
    work.export(stl_path)
    export_glb(work, glb_path, material, texture_source=texture_source, suite_dir=suite_dir,
               texture_size=int(params.get("texture_size") or 1024))
    metrics = compute_metrics(work, material, texture_source, glb_path, stl_path)
    out_meta = {"metrics": metrics, "material": metrics["material"], "texture": metrics["texture"],
                "updated": time.strftime("%Y-%m-%d %H:%M:%S")}
    meta_path.write_text(json.dumps(out_meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"message": msg, "metrics": metrics, "title": title}


__all__ = ["OP_SPECS", "op_names", "load_geometry", "export_glb", "compute_metrics", "apply_op",
           "read_initial_material", "normalize_color", "DEFAULT_MATERIAL", "COLOR_NAMES"]
