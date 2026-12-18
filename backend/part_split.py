# -*- coding: utf-8 -*-
"""P0-2 拆件 / 连接件 / 打印检查 / 3MF 装配（参考 Meshy Auto Split、Tripo Print Check、Bambu/Prusa 工作流）。

能力（纯 CPU，trimesh/manifold3d，无 GPU、无云）：
  · 平面拆件：沿 Z/X/Y 自动择优切 2–3 件；每件取最大连通体（碎片记入报告），切面封口、尽量保持水密；
  · 连接件：相邻件之间加「双销 + 销孔」（防转；单边间隙可调，默认 0.4mm；销径按截面自适应）；
  · 打印检查：水密、单连通、尺寸 ≤ 打印机上限、壁厚抽样（向内射线）、落地（STL 已居中落床）、连接件间隙；
  · 导出：逐件 STL（mm、Z-up、落床居中）+ assembly.3mf（多对象、装配坐标）+ assembly.glb（预览，Y-up）
    + split_report.json + README.txt + ZIP 打包；
  · 入口：旧创作空间「更多工具」→ ⑦ 拆件 / 打印 3MF（能力工作台），也可 `python tools/part_split.py`。
"""
from __future__ import annotations

import json
import math
import re
import shutil
import time
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

import numpy as np
import trimesh

DEFAULT_CLEARANCE = 0.4
DEFAULT_PIN_HEIGHT = 8.0
DEFAULT_MIN_WALL = 1.0
DEFAULT_PRINTER_LIMIT = 220.0


class SplitError(RuntimeError):
    """拆件/打印检查业务错误（给 UI 可读提示）。"""


# ── 基础 ─────────────────────────────────────────────────────────
def load_mesh(path: str | Path) -> trimesh.Trimesh:
    p = Path(path)
    if not p.is_file():
        raise SplitError(f"文件不存在：{path}")
    try:
        m = trimesh.load(str(p), force="mesh", process=True)
    except Exception as exc:
        raise SplitError(f"读取网格失败：{type(exc).__name__}: {exc}")
    if isinstance(m, trimesh.Scene):
        geoms = [g for g in m.geometry.values() if isinstance(g, trimesh.Trimesh) and len(g.faces)]
        if not geoms:
            raise SplitError("没有可用的三角网格")
        m = trimesh.util.concatenate(tuple(geoms))
    if not isinstance(m, trimesh.Trimesh) or len(m.faces) == 0:
        raise SplitError("没有可用的三角网格")
    return m


def mesh_stats(m: trimesh.Trimesh) -> dict:
    parts = m.split(only_watertight=False) if len(m.faces) else []
    return {
        "faces": int(len(m.faces)), "verts": int(len(m.vertices)),
        "watertight": bool(m.is_watertight),
        "components": len(parts),
        "extents_mm": [round(float(x), 2) for x in np.asarray(m.extents).reshape(-1)[:3]],
        "volume_mm3": round(float(abs(m.volume)), 1) if m.is_watertight else None,
        "area_mm2": round(float(m.area), 1),
    }


def _largest_component(m: trimesh.Trimesh) -> tuple[trimesh.Trimesh, int, int]:
    parts = m.split(only_watertight=False)
    if not parts:
        return m, 0, 0
    parts = sorted(parts, key=lambda p: len(p.faces), reverse=True)
    dropped = parts[1:]
    return parts[0], len(dropped), int(sum(len(p.faces) for p in dropped))


def _axis_index(axis: str) -> int:
    return {"x": 0, "y": 1, "z": 2}.get(str(axis or "z").lower(), 2)


def _plane_basis(normal: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    n = np.asarray(normal, dtype=float)
    n = n / max(np.linalg.norm(n), 1e-9)
    tmp = np.array([0.0, 0.0, 1.0]) if abs(n[2]) < 0.9 else np.array([0.0, 1.0, 0.0])
    u = np.cross(tmp, n)
    u = u / max(np.linalg.norm(u), 1e-9)
    v = np.cross(n, u)
    return u, v


def _slice_halves(m: trimesh.Trimesh, axis: str, value: float) -> tuple[trimesh.Trimesh, trimesh.Trimesh]:
    ai = _axis_index(axis)
    normal = np.zeros(3)
    normal[ai] = 1.0
    origin = np.zeros(3)
    origin[ai] = value
    try:
        a = m.slice_plane(origin, normal, cap=True, engine="earcut")
        b = m.slice_plane(origin, -normal, cap=True, engine="earcut")
    except Exception as exc:
        raise SplitError(f"切面失败：{type(exc).__name__}: {exc}")
    if a is None or b is None or len(a.faces) == 0 or len(b.faces) == 0:
        raise SplitError("切面后有一侧为空")
    # 按切向坐标确定下/上（避免依赖 slice_plane 的法向约定）
    if float(a.centroid[ai]) <= float(b.centroid[ai]):
        return a, b
    return b, a


def _candidate_fractions(parts: int) -> list[tuple[float, ...]]:
    if parts == 2:
        return [(0.5,), (0.45,), (0.55,), (0.4,), (0.6,), (0.35,), (0.65,)]
    if parts == 3:
        return [(0.33, 0.67), (0.3, 0.65), (0.35, 0.7), (0.4, 0.75), (0.25, 0.6)]
    raise SplitError("目前只支持拆成 2 或 3 件")


def _split_at(m: trimesh.Trimesh, axis: str, fractions: tuple[float, ...]) -> tuple[list[trimesh.Trimesh], list[dict]]:
    """按 fractions（递增）切成 len(fractions)+1 段；每段取最大连通体。返回 (parts, dropped_info)。"""
    ai = _axis_index(axis)
    lo, hi = float(m.bounds[0][ai]), float(m.bounds[1][ai])
    heights = [lo + f * (hi - lo) for f in fractions]
    parts: list[trimesh.Trimesh] = []
    dropped: list[dict] = []
    rest = m
    for idx, h in enumerate(heights):
        lower, rest = _slice_halves(rest, axis, h)
        main, ndrop, df = _largest_component(lower)
        parts.append(main)
        if ndrop:
            dropped.append({"after_cut": idx + 1, "dropped_components": ndrop, "dropped_faces": df})
    main, ndrop, df = _largest_component(rest)
    parts.append(main)
    if ndrop:
        dropped.append({"after_cut": len(heights), "dropped_components": ndrop, "dropped_faces": df})
    return parts, dropped


def _score_parts(parts: list[trimesh.Trimesh], dropped: list[dict]) -> float:
    vols = []
    for p in parts:
        try:
            vols.append(max(0.0, float(p.volume)))
        except Exception:
            vols.append(0.0)
    total = sum(vols) or 1.0
    min_share = min(v / total for v in vols)
    comp_penalty = (len(dropped) * 0.08) + (sum(d.get("dropped_faces", 0) for d in dropped) / max(1, sum(len(p.faces) for p in parts)) * 0.5)
    wt_bonus = 0.05 if all(p.is_watertight for p in parts) else 0.0
    return float(min_share + wt_bonus - comp_penalty)


# ── 连接件（双销 + 销孔）────────────────────────────────────────
def _pin_positions(lower: trimesh.Trimesh, upper: trimesh.Trimesh, axis: str, cut_value: float,
                   pin_r: float, margin: float = 2.5) -> list[np.ndarray]:
    """在切面截面上找 1–2 个销位（双销防转，尽量沿截面长轴分布）。"""
    ai = _axis_index(axis)
    normal = np.zeros(3)
    normal[ai] = 1.0
    u, v = _plane_basis(normal)
    pts = []
    for m in (lower, upper):
        d = (m.vertices - np.array([0, 0, 0])) @ normal
        band = np.abs(d - cut_value) <= 1.5
        if band.sum():
            pts.append(m.vertices[band])
    if not pts:
        return []
    P = np.vstack(pts)
    uu = P @ u
    vv = P @ v
    # 用分位数截尾，避免离群点把销位推到边缘
    u0, u1 = np.percentile(uu, [2, 98])
    v0, v1 = np.percentile(vv, [2, 98])
    cu, cv = float(np.median(uu)), float(np.median(vv))
    span_u, span_v = float(u1 - u0), float(v1 - v0)
    if span_u >= span_v:
        ax_u, ax_v, span = u, v, span_u
        span_min = span_v
    else:
        ax_u, ax_v, span = v, u, span_v
        span_min = span_u
    safe_span = min(span, span_min * 1.4)  # 窄截面别把销放太开
    need = 2 * pin_r + 2 * margin
    if span_min < 2 * pin_r + 2 * margin or safe_span < need * 1.5:
        # 截面太窄：单销居中
        return [cu * u + cv * v + cut_value * normal]
    offset = min(0.28 * safe_span, max(0.0, (safe_span / 2.0 - pin_r - margin)))
    off_u = offset - 0.0
    # 沿长轴 ±offset；短轴保持中位
    c_uv = (cu, cv) if ax_u is u else (cv, cu)
    positions = []
    for s in (-1, 1):
        if ax_u is u:
            pu, pv = cu + s * off_u, cv
        else:
            pu, pv = cu, cv + s * off_u
        p = pu * u + pv * v + cut_value * normal
        # 离截面点云太近（会切穿外壁）则放弃
        d2 = np.linalg.norm((P - p) @ np.column_stack([u, v]), axis=1)
        if d2.min() < pin_r + margin * 0.7:
            continue
        positions.append(p)
    if not positions:
        return [cu * u + cv * v + cut_value * normal]
    return positions[:2]


def _add_pins(lower: trimesh.Trimesh, upper: trimesh.Trimesh, axis: str, cut_value: float,
              pin_r: float, pin_h: float, clearance: float) -> tuple[trimesh.Trimesh, trimesh.Trimesh, dict]:
    info = {"pins": 0, "pin_r": round(pin_r, 2), "pin_h": round(pin_h, 2),
            "clearance": round(clearance, 2), "errors": []}
    positions = _pin_positions(lower, upper, axis, cut_value, pin_r)
    ai = _axis_index(axis)
    n = np.zeros(3)
    n[ai] = 1.0
    align = trimesh.geometry.align_vectors([0, 0, 1], n)
    out_lower, out_upper = lower, upper
    ok_positions = []
    for k, c in enumerate(positions):
        try:
            peg = trimesh.creation.cylinder(radius=pin_r, height=pin_h, sections=40)
            pc = c + n * (pin_h / 2.0 - 0.5)
            peg.apply_transform(trimesh.transformations.translation_matrix(pc) @ align)
            out_lower = trimesh.boolean.union([out_lower, peg], engine="manifold")
            hole = trimesh.creation.cylinder(radius=pin_r + clearance, height=pin_h + 1.0, sections=40)
            hc = c + n * ((pin_h + 1.0) / 2.0 - 0.5)
            hole.apply_transform(trimesh.transformations.translation_matrix(hc) @ align)
            out_upper = trimesh.boolean.difference([out_upper, hole], engine="manifold")
            ok_positions.append([round(float(x), 2) for x in c])
        except Exception as exc:
            info["errors"].append(f"pin{k+1}: {type(exc).__name__}: {exc}")
    info["pins"] = len(ok_positions)
    info["positions_mm"] = ok_positions
    info["anti_rotation"] = len(ok_positions) >= 2
    return out_lower, out_upper, info


# ── 打印检查 ─────────────────────────────────────────────────────
def thickness_probe(m: trimesh.Trimesh, samples: int = 60, min_wall: float = DEFAULT_MIN_WALL) -> dict:
    """壁厚抽样：面心沿 -法向向内打射线，取首次命中距离；只作打印风险提示。"""
    out = {"samples": 0, "min_mm": None, "median_mm": None, "p5_mm": None,
           "below_min": 0, "min_wall_mm": min_wall, "ok": None, "note": ""}
    try:
        n = len(m.faces)
        if n == 0:
            return out
        rng = np.random.default_rng(7)
        idx = rng.choice(n, size=min(samples, n), replace=False)
        origins = np.asarray(m.triangles_center)[idx] - np.asarray(m.face_normals)[idx] * 0.02
        dirs = -np.asarray(m.face_normals)[idx]
        try:
            loc, ray_idx, _ = m.ray.intersects_location(origins, dirs, multiple_hits=False)
        except Exception as exc:
            out["note"] = f"射线失败：{type(exc).__name__}: {exc}"
            return out
        ds = []
        for i, o, d in zip(range(len(origins)), origins, dirs):
            hit = loc[ray_idx == i] if len(ray_idx) else np.empty((0, 3))
            if len(hit) == 0:
                continue
            t = np.linalg.norm(hit - o, axis=1)
            t = t[t > 0.05]
            if len(t):
                ds.append(float(t.min()) + 0.02)
        if not ds:
            out["note"] = "没有命中内壁（可能为薄片/非水密/射线引擎不可用）"
            return out
        arr = np.asarray(ds, dtype=float)
        out.update(samples=len(arr), min_mm=round(float(arr.min()), 2),
                   median_mm=round(float(np.median(arr)), 2),
                   p5_mm=round(float(np.percentile(arr, 5)), 2),
                   below_min=int((arr < min_wall).sum()), ok=bool(arr.min() >= min_wall))
    except Exception as exc:
        out["note"] = f"{type(exc).__name__}: {exc}"
    return out


def print_check(m: trimesh.Trimesh, *, min_wall: float = DEFAULT_MIN_WALL,
                printer_limit: float = DEFAULT_PRINTER_LIMIT) -> dict:
    st = mesh_stats(m)
    thick = thickness_probe(m, min_wall=min_wall)
    issues = []
    if not st["watertight"]:
        issues.append("非水密（切片前请修复）")
    if st["components"] > 1:
        issues.append(f"存在 {st['components']} 个连通体（可能是碎片/悬空）")
    if max(st["extents_mm"]) > printer_limit:
        issues.append(f"尺寸 {max(st['extents_mm']):.1f}mm 超过打印机上限 {printer_limit:.0f}mm")
    if thick.get("ok") is False:
        issues.append(f"壁厚抽样最小 {thick.get('min_mm')}mm < {min_wall}mm（{thick.get('below_min')} 处）")
    return {"stats": st, "thickness": thick, "issues": issues,
            "ok": not any(("非水密" in x or "超过打印机" in x) for x in issues)}


# ── 导出：STL / GLB / 3MF / ZIP ─────────────────────────────────
def _bed_centered(m: trimesh.Trimesh) -> trimesh.Trimesh:
    out = m.copy()
    b = np.asarray(out.bounds, dtype=float)
    out.apply_translation([-(b[0][0] + b[1][0]) / 2.0, -(b[0][1] + b[1][1]) / 2.0, -b[0][2]])
    return out


def _y_up(m: trimesh.Trimesh) -> trimesh.Trimesh:
    out = m.copy()
    out.apply_transform(trimesh.transformations.rotation_matrix(-math.pi / 2, [1, 0, 0]))
    return out


def write_3mf(parts: list[trimesh.Trimesh], path: str | Path, title: str = "ForgeForm assembly") -> str:
    """写最小可用 3MF（OPC zip + core 3dmodel）：多对象、装配坐标（mm, Z-up）、无变换。"""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    objects = []
    for i, m in enumerate(parts, 1):
        verts = np.asarray(m.vertices, dtype=float)
        tris = np.asarray(m.faces, dtype=int)
        vx = "".join(f'<vertex x="{v[0]:.4f}" y="{v[1]:.4f}" z="{v[2]:.4f}"/>' for v in verts)
        tx = "".join(f'<triangle v1="{t[0]}" v2="{t[1]}" v3="{t[2]}"/>' for t in tris)
        objects.append(
            f'<object id="{i}" type="model" name="{xml_escape(f"part_{i:02d}")}">'
            f'<mesh><vertices>{vx}</vertices><triangles>{tx}</triangles></mesh></object>'
        )
    build = "".join(f'<item objectid="{i}"/>' for i in range(1, len(parts) + 1))
    model = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<model unit="millimeter" xml:lang="en-US" '
        'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
        f'<metadata name="Title">{xml_escape(str(title))}</metadata>'
        f'<metadata name="Application">ForgeForm {xml_escape("P0-2 part_split")}</metadata>'
        f'<resources>{"".join(objects)}</resources><build>{build}</build></model>'
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
        '</Types>'
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Target="/3D/3dmodel.model" Id="rel0" '
        'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>'
    )
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("3D/3dmodel.model", model)
    return str(p)


def _safe_name(text: str) -> str:
    s = re.sub(r"[^A-Za-z0-9_.\-\u4e00-\u9fff]+", "_", str(text or "model")).strip("_")
    return s[:40] or "model"


def split_mesh(mesh_path: str | Path, *, out_root: str | Path | None = None, parts: int = 2,
               axis: str = "z", pins: bool = True, clearance: float = DEFAULT_CLEARANCE,
               pin_diameter: float | None = None, pin_height: float = DEFAULT_PIN_HEIGHT,
               min_wall: float = DEFAULT_MIN_WALL, printer_limit: float = DEFAULT_PRINTER_LIMIT,
               fractions: list[float] | tuple[float, ...] | None = None,
               title: str = "") -> dict:
    """拆件 + 双销连接 + 打印检查 + STL/3MF/GLB/ZIP 导出。返回报告 dict。"""
    t0 = time.time()
    axis = str(axis or "z").lower()
    if axis not in ("x", "y", "z"):
        raise SplitError("切分方向只能是 x / y / z")
    parts = int(parts)
    if parts not in (2, 3):
        raise SplitError("目前只支持拆成 2 或 3 件")
    m = load_mesh(mesh_path)
    b = np.asarray(m.bounds, dtype=float)
    ai = _axis_index(axis)
    length = float(b[1][ai] - b[0][ai])
    if length <= 1e-3:
        raise SplitError("模型在切分方向上厚度为 0")
    base_check = print_check(m, min_wall=min_wall, printer_limit=printer_limit)

    # 1) 选切面
    cands = [tuple(fractions)] if fractions else _candidate_fractions(parts)
    best = None
    for fr in cands:
        try:
            trial, dropped = _split_at(m, axis, tuple(fr))
            score = _score_parts(trial, dropped)
            if best is None or score > best[0]:
                best = (score, tuple(fr), trial, dropped)
        except Exception:
            continue
    if best is None:
        raise SplitError("无法在该模型上切出合格的两/三件（尝试换个方向或先修复网格）")
    score, fr, raw_parts, dropped = best
    cut_values = [float(b[0][ai] + f * length) for f in fr]

    # 2) 连接件（相邻件之间：下件加销、上件开孔）
    work = [p.copy() for p in raw_parts]
    connector_infos = []
    c_clear = max(0.0, min(2.0, float(clearance)))
    if pin_diameter:
        pin_r = max(1.5, min(12.0, float(pin_diameter) / 2.0))
    else:
        cross = [float(m.extents[i]) for i in range(3) if i != ai]
        pin_r = max(2.2, min(5.0, 0.10 * min(cross)))
    pin_h = max(2.0, min(20.0, float(pin_height)))
    for i in range(len(work) - 1):
        if not pins:
            connector_infos.append({"between": [i + 1, i + 2], "pins": 0, "enabled": False})
            continue
        try:
            low, up, info = _add_pins(work[i], work[i + 1], axis, cut_values[i], pin_r, pin_h, c_clear)
            work[i], work[i + 1] = low, up
            info.update({"between": [i + 1, i + 2], "enabled": True})
            connector_infos.append(info)
        except Exception as exc:
            connector_infos.append({"between": [i + 1, i + 2], "pins": 0, "enabled": True,
                                    "errors": [f"{type(exc).__name__}: {exc}"]})

    # 3) 导出
    stamp = time.strftime("%Y%m%d-%H%M%S")
    root = Path(out_root) if out_root else (Path(__file__).resolve().parents[1] / "outputs" / "split")
    stem = _safe_name(title or Path(mesh_path).stem)
    out_dir = root / f"{stamp}_{stem}_{parts}p"
    out_dir.mkdir(parents=True, exist_ok=True)

    part_reports = []
    stl_files = []
    for i, p in enumerate(work, 1):
        bed = _bed_centered(p)
        stl = out_dir / f"part_{i:02d}.stl"
        bed.export(stl)
        stl_files.append(stl)
        st = mesh_stats(p)
        chk = print_check(bed, min_wall=min_wall, printer_limit=printer_limit)
        part_reports.append({
            "index": i, "name": f"part_{i:02d}", "stl": str(stl),
            "faces": st["faces"], "watertight": st["watertight"], "components": st["components"],
            "extents_mm": st["extents_mm"], "bed_extents_mm": chk["stats"]["extents_mm"],
            "volume_mm3": st["volume_mm3"], "thickness": chk["thickness"],
            "issues": chk["issues"],
        })

    three_mf = out_dir / "assembly.3mf"
    write_3mf(work, three_mf, title=title or stem)
    glb = out_dir / "assembly.glb"
    try:
        scene = trimesh.Scene()
        for i, p in enumerate(work, 1):
            scene.add_geometry(_y_up(p), node_name=f"part_{i:02d}", geom_name=f"part_{i:02d}")
        scene.export(glb)
    except Exception as exc:
        glb = None  # type: ignore[assignment]
        glb_error = f"{type(exc).__name__}: {exc}"
    else:
        glb_error = ""

    # 4) 汇总检查
    checks: list[dict] = []
    def add_check(name: str, ok: bool, detail: str = "", critical: bool = False):
        checks.append({"name": name, "ok": bool(ok), "detail": detail, "critical": critical})

    add_check("输入水密", base_check["stats"]["watertight"],
              "可直接拆" if base_check["stats"]["watertight"] else "输入不水密；切面/布尔可能失败", critical=True)
    add_check("拆件数", len(work) == parts, f"{len(work)} 件", critical=True)
    add_check("各件水密", all(p["watertight"] for p in part_reports),
              "；".join(f"{p['name']}{'✓' if p['watertight'] else '✗'}" for p in part_reports), critical=True)
    add_check("各件单连通", all(p["components"] == 1 for p in part_reports),
              "；".join(f"{p['name']}={p['components']}" for p in part_reports))
    over = [p["name"] for p in part_reports if max(p["bed_extents_mm"]) > printer_limit]
    add_check("尺寸≤打印机上限", not over, f"上限 {printer_limit:.0f}mm" + (f"；超限 {over}" if over else ""), critical=True)
    thick_ok = all(p["thickness"].get("ok") is not False for p in part_reports)
    thick_vals = [f"{p['name']} min {p['thickness'].get('min_mm')}mm" for p in part_reports if p["thickness"].get("min_mm") is not None]
    add_check("壁厚抽样", thick_ok, "；".join(thick_vals) or "射线未命中（非阻塞）")
    if pins:
        total_pins = sum(int(c.get("pins", 0)) for c in connector_infos)
        expect = (len(work) - 1) * 2
        add_check("连接件已添加", total_pins > 0 and not any(c.get("errors") for c in connector_infos),
                  f"已加 {total_pins} 销（每处期望 {expect}；窄截面会自动单销）；单边间隙 {c_clear}mm", critical=False)
        add_check("防转（≥2 销/处）", all((c.get("pins", 0) >= 2) for c in connector_infos if c.get("enabled")),
                  "；".join(f"{c['between']}:{c.get('pins', 0)}销" for c in connector_infos))
    add_check("装配导出", three_mf.is_file() and (glb is not None), "3MF + GLB")
    add_check("碎片清理", not dropped, "；".join(f"切口{d['after_cut']}丢弃{d['dropped_components']}块/{d['dropped_faces']}面" for d in dropped) or "无碎片")
    printable = all(c["ok"] for c in checks if c["critical"])

    report = {
        "schema": 1, "created": time.strftime("%Y-%m-%d %H:%M:%S"), "input": str(mesh_path),
        "title": title or stem, "axis": axis, "parts_requested": parts,
        "cut_fractions": [round(float(f), 3) for f in fr],
        "cut_positions_mm": [round(float(v), 2) for v in cut_values],
        "input_stats": base_check["stats"], "input_issues": base_check["issues"],
        "dropped_fragments": dropped, "candidate_score": round(float(score), 4),
        "parts": part_reports, "connectors": connector_infos,
        "pin_radius_mm": round(float(pin_r), 2), "pin_height_mm": round(float(pin_h), 2),
        "clearance_mm": round(float(c_clear), 2),
        "checks": checks, "printable": bool(printable),
        "files": {"dir": str(out_dir), "assembly_3mf": str(three_mf),
                  "assembly_glb": str(glb) if glb else "",
                  "part_stls": [str(x) for x in stl_files]},
        "elapsed_s": round(time.time() - t0, 2),
    }
    if glb_error and glb is None:
        report["glb_error"] = glb_error

    # 5) README + ZIP
    lines = [
        f"铸想 ForgeForm · 拆件装配 {report['title']}",
        f"时间: {report['created']}  方向: {axis}  件数: {len(work)}  自动切面: {report['cut_positions_mm']} mm",
        "",
        "■ 零件（STL 已居中落床、mm、Z-up；可直接切片）",
    ]
    for p in part_reports:
        lines.append(f"  {p['name']}: {p['faces']:,} 面 · {p['bed_extents_mm']} mm · 水密 {p['watertight']} · 壁厚 min {p['thickness'].get('min_mm')} mm")
    lines += ["", "■ 连接件（相邻件之间）"]
    for c in connector_infos:
        if c.get("enabled") is False:
            lines.append(f"  {c['between']}: 未启用")
        else:
            lines.append(f"  {c['between']}: {c.get('pins', 0)} 销 · 销半径 {report['pin_radius_mm']}mm · 高 {report['pin_height_mm']}mm · 单边间隙 {report['clearance_mm']}mm · 防转 {c.get('anti_rotation')}")
            if c.get("errors"):
                lines.append(f"    错误: {c['errors']}")
    lines += [
        "", "■ 打印建议",
        "  · 材料 PLA/PETG；层高 0.2mm；壁数 ≥2；支撑按切片预览开启；"
        "销孔较紧时按间隙 +0.1–0.2mm 重拆。",
        "  · 装配：从下往上按 part_01 → part_02 … 对齐双销压入；如太紧可轻砂纸打磨销/孔。",
        "  · 3MF（assembly.3mf）为装配坐标多对象；STL 为逐件落床；GLB 仅供预览（Y-up）。",
        "", "■ 检查结果",
    ]
    for c in checks:
        lines.append(f"  [{'PASS' if c['ok'] else 'WARN'}] {c['name']}: {c['detail']}")
    lines += ["", f"可打印闸门: {'PASS' if printable else '有警告/未通过（见上）'}", ""]
    (out_dir / "README.txt").write_text("\n".join(lines), encoding="utf-8")
    (out_dir / "split_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    zip_path = out_dir / f"split_{stem}_{stamp}.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in list(stl_files) + [three_mf, out_dir / "README.txt", out_dir / "split_report.json"] + ([glb] if glb else []):
            if f and Path(f).is_file():
                zf.write(f, Path(f).name)
    report["files"]["zip"] = str(zip_path)
    report["files"]["report_json"] = str(out_dir / "split_report.json")
    report["files"]["readme"] = str(out_dir / "README.txt")
    (out_dir / "split_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


__all__ = ["SplitError", "load_mesh", "mesh_stats", "print_check", "thickness_probe",
           "split_mesh", "write_3mf", "DEFAULT_CLEARANCE", "DEFAULT_PIN_HEIGHT",
           "DEFAULT_MIN_WALL", "DEFAULT_PRINTER_LIMIT"]
