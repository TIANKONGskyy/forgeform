# -*- coding: utf-8 -*-
"""3D 产物的摆放归一化：切掉底座、回正、落地（2026-12-04）。

为什么单独一层
-------------
2mini 从产品图重建时会把"地面/阴影/背景"一起当成几何：模型底下多一块平板
（用户叫"底座"）。原来的 `tools/trim_base.py` 只在**最底层三角形占比 >12%** 时才切，
实测只有一部分命中（花纹少的平板被漏掉）。

另外重建出来的模型常常是**歪的**（图片里物体本身有倾角，或重建坐标系偏），
导进查看器/切片软件要手动转半天。

所以这里三步，纯几何、不看颜色：
1. `cut_base`：按"水平截面面积随高度骤降"判底座 —— 比只数三角形更稳，
   平板哪怕三角形不多，只要截面宽得多就能识别。
2. `level`：找最大的一片朝下的平面，把它转到正下方（回正）；
   找不到明显的底面就只做居中落地，不强扭。
3. `center_ground`：XY 居中、底面贴 Z=0。
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
from pathlib import Path

import numpy as np
import trimesh


def _section_area(mesh: trimesh.Trimesh, z: float) -> float:
    try:
        sec = mesh.section(plane_origin=[0, 0, z], plane_normal=[0, 0, 1])
        if sec is None:
            return 0.0
        try:
            return float(sec.area)          # Path3D 自带面积，省一次投影
        except Exception:
            for name in ("to_2D", "to_planar"):     # trimesh 5.x 改过名字
                fn = getattr(sec, name, None)
                if fn is None:
                    continue
                try:
                    planar = fn()[0]
                    return float(planar.area)
                except Exception:
                    continue
            return 0.0
    except Exception:
        return 0.0


def cut_base(mesh: trimesh.Trimesh, *, ratio: float = 1.8, drop: float = 0.45,
             max_cut: float = 0.25, levels: int = 120,
             log: list | None = None) -> tuple[trimesh.Trimesh, float | None]:
    """切掉底部平板。三条判据依次试，任何一条命中就切。

    1. **平板突宽**：底部区段截面远大于中上部（人造"宽板 + 细主体"）。
    2. **局部鼓包**：底部 25% 内某一层比最底层宽 3 倍、再往上一层骤降 —— 薄板
       被细分为 30 层时会被平均掉，120 层才看得见（笔记本实测鸭子模型就中这一条）。
    3. **平底 + 扁整体**：最底层几乎是一整块水平面，且整体扁平（高 < 0.55×长边）
       → 说明是靠"地面"封底的扫描式重建，切掉最底下 2%。

    第 3 条只对**扁平**模型生效：竖着的物件（杯子、支架）底面本来就是平的，
    按这条切会削掉真实几何。
    """
    if not len(mesh.faces):
        return mesh, None
    lo, hi = float(mesh.bounds[0][2]), float(mesh.bounds[1][2])
    height = hi - lo
    if height <= 1e-6:
        return mesh, None
    extent_x = float(mesh.bounds[1][0] - mesh.bounds[0][0])
    extent_y = float(mesh.bounds[1][1] - mesh.bounds[0][1])
    flat_blob = height < 0.55 * max(extent_x, extent_y)

    zs = [lo + height * (i + 0.5) / levels for i in range(levels)]
    areas = np.array([_section_area(mesh, z) for z in zs], dtype=float)
    if not np.any(areas > 0):
        return mesh, None
    mid = areas[levels // 3: int(levels * 0.9)]
    mid_median = float(np.median(mid)) if mid.size else 0.0

    cut = None
    why = ""
    # 1) 平板突宽
    band = max(2, levels // 25)                       # 底部约 4%
    bottom = float(areas[:band].max())
    if mid_median > 1e-9 and bottom > mid_median * ratio:
        for i in range(1, max(3, levels // 8)):
            if areas[i] <= bottom * (1.0 - drop):
                cut, why = float(zs[i]), f"平板突宽 {bottom:.4f} / 中上部 {mid_median:.4f}"
                break
    # 2) 局部鼓包（薄板被分层平均掉的情况）
    if cut is None:
        for i in range(1, max(3, levels // 4) - 1):
            prev, cur, nxt = areas[i - 1], areas[i], areas[i + 1]
            if cur <= 1e-9:
                continue
            if cur > max(prev, 1e-9) * 3.0 and cur > nxt * 1.5 and areas[0] < cur * 0.5:
                cut, why = float(zs[i + 1]), f"底部局部鼓包 {cur:.4f}（最底层 {areas[0]:.4f}）"
                break
    # 3) 平底 + 扁整体
    if cut is None and flat_blob:
        floor_share = _flat_floor_share(mesh, lo, lo + height * 0.02)
        if floor_share >= 0.55:
            cut, why = lo + height * 0.02, f"平底占比 {floor_share:.2f} + 整体扁平"

    if cut is None:
        if log is not None:
            log.append(f"[base] 未检测到底座（底部/中上部 {bottom:.4f}/{mid_median:.4f}"
                       f" = {bottom / mid_median if mid_median else 0:.2f}）")
        return mesh, None
    cut = min(cut, lo + height * max_cut)
    if cut <= lo + 1e-6:
        return mesh, None

    # ★ 2026-12-04（笔记本 #53）：第 3 条判据命中了但只切 636 面（0.4%），
    #   平板还在。切完自检：高度没缩 4% 以上、或底面仍是大平地 → 往下多切一档。
    depths = [cut]
    for frac in (0.02, 0.04, 0.08):
        z = min(lo + height * frac, lo + height * max_cut)
        if z > cut + 1e-9:
            depths.append(z)
    out, used = None, None
    floor_before = _flat_floor_share(mesh, lo, lo + height * 0.02)
    for z in depths:
        piece, _ = _slice_keep_upper(mesh, z)
        if piece is None:
            continue
        out, used = piece, z
        shrink = (height - float(piece.bounds[1][2] - piece.bounds[0][2])) / height
        floor_after = _flat_floor_share(piece, piece.bounds[0][2],
                                        piece.bounds[0][2] + height * 0.02)
        if shrink >= 0.04 or (floor_before >= 0.55 and floor_after < 0.45):
            break
    if out is None:
        return mesh, None
    if log is not None:
        shrink_pct = (height - float(out.bounds[1][2] - out.bounds[0][2])) / height * 100
        log.append(f"[base] {why} → 在 z={used - lo:.3f} 切掉底座"
                   f"（{len(mesh.faces):,} → {len(out.faces):,} 面，高度 -{shrink_pct:.1f}%）")
    return out, used


def _slice_keep_upper(mesh: trimesh.Trimesh, z: float) -> tuple[trimesh.Trimesh | None, float]:
    """在 z 处切，保留上半；切完只留最大连通块。"""
    try:
        out = trimesh.intersections.slice_mesh_plane(
            mesh, plane_normal=[0, 0, 1], plane_origin=[0, 0, z], cap=True)
    except Exception:
        return None, z
    if out is None or len(out.faces) < max(8, int(len(mesh.faces) * 0.02)):
        return None, z
    try:
        out = _largest(out)
    except Exception:
        pass
    return out, z


def _flat_floor_share(mesh: trimesh.Trimesh, z_lo: float, z_hi: float) -> float:
    """最底层里"水平面"的面积 / 该高度处截面面积。接近 1 说明是平地封底。"""
    centers = np.asarray(mesh.triangles_center, dtype=float)
    normals = np.asarray(mesh.face_normals, dtype=float)
    areas = np.asarray(mesh.area_faces, dtype=float)
    band = (centers[:, 2] >= z_lo - 1e-6) & (centers[:, 2] <= z_hi)
    horiz = np.abs(normals[:, 2]) > 0.97
    floor = float(areas[band & horiz].sum())
    if floor <= 0:
        return 0.0
    section = _section_area(mesh, (z_lo + z_hi) / 2.0)
    if section <= 1e-9:
        return 0.0
    return min(1.0, floor / section)


def _largest(mesh: trimesh.Trimesh) -> trimesh.Trimesh:
    parts = mesh.split(only_watertight=False)
    if len(parts) <= 1:
        return mesh
    return max(parts, key=lambda m: len(m.faces))


def _rotation_between(a: np.ndarray, b: np.ndarray) -> np.ndarray | None:
    """把单位向量 a 转到 b 的 4×4 旋转。

    不用 `trimesh.geometry.align_vectors`：实测两向量接近平行时它给出的旋转
    会掺进别的轴（15° 的倾斜被转成 12.25 的包围盒），因为内部靠叉积归一化，
    叉积接近 0 时数值不稳。这里显式用 atan2 + 罗德里格斯，小于 0.5° 直接不动。
    """
    a = np.asarray(a, float)
    b = np.asarray(b, float)
    a = a / (np.linalg.norm(a) or 1.0)
    b = b / (np.linalg.norm(b) or 1.0)
    axis = np.cross(a, b)
    sin_t = float(np.linalg.norm(axis))
    cos_t = float(np.dot(a, b))
    angle = float(np.arctan2(sin_t, cos_t))
    if angle < np.deg2rad(0.5):
        return None
    if sin_t < 1e-9:                     # 完全反向：绕任意正交轴转 180°
        helper = np.array([1.0, 0.0, 0.0]) if abs(a[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
        axis = np.cross(a, helper)
        sin_t = float(np.linalg.norm(axis))
    axis = axis / (np.linalg.norm(axis) or 1.0)
    return trimesh.transformations.rotation_matrix(angle, axis)


def level(mesh: trimesh.Trimesh, *, min_share: float = 0.01, min_faces: int = 120,
          log: list | None = None) -> tuple[trimesh.Trimesh, bool]:
    """把最大的一片"朝下的平面"转到正下方。

    判据：法向 z < -0.85 的面按法向聚类，某一簇面积占比 ≥ min_share 才动
    （否则说明没有明确底面，硬转会扭转本来正常的模型）。
    """
    if not len(mesh.faces):
        return mesh, False
    normals = np.asarray(mesh.face_normals, dtype=float)
    areas = np.asarray(mesh.area_faces, dtype=float)
    down = normals[:, 2] < -0.85
    if not np.any(down):
        if log is not None:
            log.append("[level] 没有朝下的面，不做回正（不硬扭）")
        return mesh, False
    total = float(areas.sum()) or 1.0
    idx = np.where(down)[0]
    # 用最大面积那张面的法向当参考，收集与它近平行的面
    ref = normals[idx[int(np.argmax(areas[idx]))]]
    close = idx[normals[idx] @ ref > 0.98]
    share = float(areas[close].sum()) / total
    # 底面只有 1% 面积也可以，但必须**又平又薄**：
    zs = np.asarray(mesh.triangles_center, dtype=float)[:, 2]
    z_span = float(zs[close].max() - zs[close].min()) if len(close) else 1e9
    lo_z, hi_z = float(mesh.bounds[0][2]), float(mesh.bounds[1][2])
    thin = z_span <= max(1e-6, (hi_z - lo_z) * 0.02)
    # 2026-12-05 (#61): 实测薄底座只占 1.1% 面积，旧阈值 10% 永远判不出底面。
    # 现共降到 1%，但要求底面至少有 120 个面（真平板）。
    need_faces = max(6, min(min_faces, int(len(mesh.faces) * 0.002)))
    # 小网格（合成测试/简模型）不看面数，否则 12 面的盒子也过不了
    too_few = len(close) < need_faces and len(mesh.faces) > 2000
    if (share < 0.05 and not (thin and share >= min_share)) or too_few:
        if log is not None:
            log.append(f"[level] 底面只占 {share * 100:.1f}%，判不出主底面，只做居中落地")
        return mesh, False
    if float(np.dot(ref, [0, 0, -1])) > 0.9995:
        if log is not None:
            log.append("[level] 底面已水平，无需回正")
        return mesh, False
    rot = _rotation_between(ref, [0, 0, -1])
    if rot is None:
        return mesh, False
    out = mesh.copy()
    try:
        out.apply_transform(rot)
    except Exception:
        return mesh, False
    if log is not None:
        log.append(f"[level] 底面占 {share * 100:.1f}% 面积 → 已回正")
    return out, True


def center_ground(mesh: trimesh.Trimesh) -> trimesh.Trimesh:
    out = mesh.copy()
    lo, hi = out.bounds
    shift = np.array([-(lo[0] + hi[0]) / 2.0, -(lo[1] + hi[1]) / 2.0, -lo[2]])
    out.apply_translation(shift)
    return out


def normalize(mesh: trimesh.Trimesh, *, cut: bool = True, upright: bool = True,
              log: list | None = None) -> tuple[trimesh.Trimesh, dict]:
    """切底座 → 回正 → 居中落地。返回 (mesh, 说明)。"""
    info = {"cut_z": None, "leveled": False, "leveled_state": "none",
            "faces_in": int(len(mesh.faces)), "faces_out": int(len(mesh.faces))}
    work = mesh
    # 顺序：先回正再切 —— 倾斜的薄板水平截面是一窄条，按面积判会漏；
    # 回正之后底座才是"一眼宽平板"。
    if upright:
        log_len = len(log) if log is not None else 0
        work, leveled = level(work, log=log)
        info["leveled"] = leveled
        if leveled:
            info["leveled_state"] = "rotated"
        elif log is not None and len(log) > log_len:
            info["leveled_state"] = "already" if "已水平" in log[-1] else "no_base"
    if cut:
        work, cut_z = cut_base(work, log=log)
        info["cut_z"] = cut_z
        if cut_z is not None:
            work, leveled2 = level(work, log=log)     # 切完底面可能又歪，再校一次
            info["leveled"] = bool(info["leveled"] or leveled2)
    work = center_ground(work)
    info["faces_out"] = int(len(work.faces))
    return work, info


def normalize_file(path: str, out_path: str | None = None, *, cut: bool = True,
                   upright: bool = True, force: bool = False) -> dict:
    """对 GLB 做一次归一化。**默认幂等**：处理过就打标记，不会反复切。

    ★ 2026-12-04（笔记本 #53，P0）：原来是原地覆盖，同一个文件跑两次就切两刀
      （164832 → 164196 → 163370），用户作品被静默削掉，原始数据不可逆。
      现在：
      * 旁边写 `<名字>.pose.json` 标记；再次调用直接跳过（除非 force=True）
      * 第一次处理前留一份 `<名字>.orig.glb` 备份
    """
    src = Path(path)
    dest = Path(out_path) if out_path else src
    sidecar = dest.with_name(dest.stem + ".pose.json")
    info = {"cut_z": None, "leveled": False, "leveled_state": "none",
            "faces_in": 0, "faces_out": 0, "skipped": False, "log": []}
    if sidecar.exists() and not force:
        try:
            prev = json.loads(sidecar.read_text(encoding="utf-8"))
        except Exception:
            prev = {}
        info.update({"skipped": True, "cut_z": prev.get("cut_z"),
                     "leveled": bool(prev.get("leveled")),
                     "log": ["[pose] 已归一化过，跳过（防止重复切底座）"]})
        return info

    mesh = trimesh.load(str(src), force="mesh")
    info["faces_in"] = int(len(mesh.faces))
    backup = src.with_name(src.stem + ".orig" + src.suffix)
    if src.resolve() == dest.resolve() and not backup.exists():
        try:
            shutil.copy2(src, backup)
        except OSError as exc:
            raise RuntimeError("无法备份原模型，已停止归一化") from exc

    mesh, detail = normalize(mesh, cut=cut, upright=upright, log=info["log"])
    info.update({k: v for k, v in detail.items() if k != "log"})
    # Export to a same-directory staging file and publish only after success.
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=dest.parent, suffix=dest.suffix, delete=False) as staging:
        temp_path = Path(staging.name)
    try:
        mesh.export(str(temp_path))
        os.replace(temp_path, dest)
    finally:
        temp_path.unlink(missing_ok=True)
    if not info["log"]:
        info["log"].append("[pose] 未切底座、未回正（已居中落地）")
    try:
        sidecar.write_text(json.dumps({"cut_z": info.get("cut_z"),
                                       "leveled": info.get("leveled"),
                                       "leveled_state": info.get("leveled_state"),
                                       "faces_in": info["faces_in"],
                                       "faces_out": info["faces_out"],
                                       "at": time.strftime("%Y-%m-%d %H:%M:%S")},
                                      ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    return info
