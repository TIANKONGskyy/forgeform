# -*- coding: utf-8 -*-
"""改模与版本（P0-6）：把 P0-A 的 ops（尺寸/切底/减面/材质/贴图/改名）与版本回退接进旧创作空间。

设计（2026-12-18）：
  · 只复用 `backend.suite.ops`（同一套 P0-A 操作与指标），不启 7870 套件服务；
  · 每个旧项目在 `projects/<folder>/revisions/` 下维护版本：v001 基线（当前模型）+ 每次改模一版；
  · 版本目录与 P0-A 一致（model.stl/model.glb/meta.json），可直接被 suite ops 处理；
  · 当前模型被外部重新生成（GLB/STL 变化）→ 自动以新模型重置 v001（旧版目录保留为 revisions_prev_*）；
  · 改模后把 active 版本写回 state.glb_path/stl_path，调用方再 pm.save_project；模型/下载/查看器随即可用。
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import time
from pathlib import Path

from backend.suite import ops as sops
from backend.suite.store import SuiteError

OPS = [
    ("改尺寸（高度 mm）", "mesh.resize"),
    ("切底（auto / 毫米）", "mesh.trim_base"),
    ("减面（目标面数 / 比例）", "mesh.decimate"),
    ("颜色 / 材质", "mesh.set_material"),
    ("贴图（参考图投影）", "mesh.set_texture"),
    ("改名", "mesh.rename"),
]


class ModelEditError(RuntimeError):
    """改模/版本业务错误（UI 可读）。"""


def _folder(state: dict) -> Path:
    p = (state or {}).get("path")
    if not p:
        raise ModelEditError("当前没有作品；先生成或打开一个作品")
    return Path(p)


def _root(state: dict) -> Path:
    return _folder(state) / "revisions"


def _index_path(root: Path) -> Path:
    return root / "index.json"


def _hash(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _source(state: dict) -> str:
    for key in ("glb_path", "stl_path"):
        v = (state or {}).get(key)
        if isinstance(v, str) and v and Path(v).is_file():
            return v
    return ""


def _active_version(index: dict, root: Path) -> dict | None:
    vid = index.get("active_version")
    for v in index.get("versions") or []:
        if v.get("id") == vid:
            vdir = root / "versions" / vid
            if (vdir / "model.glb").is_file() or (vdir / "model.stl").is_file():
                return v
    return None


def _title(state: dict) -> str:
    return str((state or {}).get("user_prompt") or (state or {}).get("folder") or "作品").strip()[:40]


def _me_metrics(mesh, material, glb: Path, stl: Path, texture_source=None) -> dict:
    try:
        return sops.compute_metrics(mesh, material, texture_source, glb, stl)
    except Exception as exc:
        return {"faces": int(len(mesh.faces)), "watertight": bool(mesh.is_watertight),
                "extents_mm": [round(float(x), 2) for x in mesh.extents],
                "error": f"{type(exc).__name__}: {exc}"}


def _make_baseline(state: dict) -> tuple[Path, dict]:
    """以当前模型创建 v001 基线（GLB 优先，保留材质；STL 兜底）。"""
    root = _root(state)
    src = _source(state)
    if not src:
        raise ModelEditError("当前作品还没有 STL/GLB 模型；先生成 3D 再改模")
    # 旧 revisions 保留一份，避免误覆盖
    if root.exists():
        prev = root.with_name("revisions_prev")
        try:
            if prev.exists():
                shutil.rmtree(prev)
            root.rename(prev)
        except Exception:
            shutil.rmtree(root, ignore_errors=True)
    vdir = root / "versions" / "v001"
    vdir.mkdir(parents=True, exist_ok=True)
    glb = vdir / "model.glb"
    stl = vdir / "model.stl"
    material = dict(sops.DEFAULT_MATERIAL)
    src_p = Path(src)
    if src_p.suffix.lower() == ".glb":
        try:
            material = sops.read_initial_material(src_p) or material
        except Exception:
            pass
        mesh, _info = sops.load_geometry(src_p)
        shutil.copy2(src_p, glb)
        mesh.export(stl)
    else:
        mesh, _info = sops.load_geometry(src_p)
        shutil.copy2(src_p, stl)
        sops.export_glb(mesh, glb, material, texture_source=None, suite_dir=root)
    metrics = _me_metrics(mesh, material, glb, stl, None)
    meta = {"metrics": metrics, "material": metrics.get("material") or material,
            "texture": metrics.get("texture") or {"applied": False}}
    _write_json(vdir / "meta.json", meta)
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    index = {
        "schema": 1, "created": now, "updated": now, "active_version": "v001",
        "source_hash": _hash(src_p), "title": _title(state),
        "versions": [{
            "id": "v001", "parent": None, "created": now, "op": "baseline",
            "note": "当前模型（基线）", "metrics": metrics,
            "files": {"glb": "versions/v001/model.glb", "stl": "versions/v001/model.stl"},
        }],
    }
    _write_json(_index_path(root), index)
    return root, index


def ensure_baseline(state: dict) -> tuple[Path, dict]:
    """取当前版本索引；模型未变则复用，变了则以新模型重建 v001。"""
    root = _root(state)
    idx = _read_json(_index_path(root), None)
    src = _source(state)
    if isinstance(idx, dict) and _active_version(idx, root) is not None:
        inside = False
        if src:
            try:
                inside = Path(src).resolve().is_relative_to(root.resolve())
            except Exception:
                inside = False
        if inside or (src and idx.get("source_hash") == _hash(src)):
            return root, idx
    return _make_baseline(state)


def version_choices(state: dict, *, ensure: bool = False) -> tuple[list[tuple[str, str]], str | None]:
    """给下拉的 (标签, 版本号) 与 active；ensure=False 时只读不建基线。"""
    try:
        root = _root(state)
        idx = _read_json(_index_path(root), None)
        if ensure:
            root, idx = ensure_baseline(state)
        elif not isinstance(idx, dict):
            return [], None
    except Exception:
        return [], None
    choices = []
    for v in idx.get("versions") or []:
        m = v.get("metrics") or {}
        faces = f"{int(m.get('faces') or 0):,}面" if m.get("faces") else ""
        label = f"{v.get('id')} · {v.get('note') or v.get('op')} · {faces}".strip(" ·")
        choices.append((label, v.get("id")))
    return choices, idx.get("active_version")


def status_text(state: dict, *, ensure: bool = False) -> str:
    try:
        root, idx = ensure_baseline(state) if ensure else (_root(state), _read_json(_index_path(_root(state)), None))
        if not isinstance(idx, dict):
            return "改模会自动以当前模型建 v001 基线；改完可回退/切换版本。"
    except Exception as exc:
        return f"改模暂不可用：{exc}"
    versions = idx.get("versions") or []
    active = _active_version(idx, root) or {}
    m = active.get("metrics") or {}
    lines = [f"**版本**：{len(versions)} 个 · 当前 `{idx.get('active_version')}` · "
             f"{int(m.get('faces') or 0):,} 面 · {m.get('extents_mm')} mm · "
             f"水密 {'✓' if m.get('watertight') else '✗'}"]
    for v in versions[-6:]:
        vm = v.get("metrics") or {}
        mark = "●" if v.get("id") == idx.get("active_version") else "○"
        lines.append(f"{mark} `{v.get('id')}` {v.get('note') or v.get('op')} · {int(vm.get('faces') or 0):,} 面")
    return "  \n".join(lines)


def _next_vid(index: dict) -> str:
    nums = []
    for v in index.get("versions") or []:
        m = re.match(r"^v(\d+)$", str(v.get("id") or ""))
        if m:
            nums.append(int(m.group(1)))
    return f"v{max(nums or [0]) + 1:03d}"


def _activate(state: dict, vdir: Path) -> dict:
    glb, stl = vdir / "model.glb", vdir / "model.stl"
    state = dict(state or {})
    state["glb_path"] = str(glb) if glb.is_file() else ""
    state["stl_path"] = str(stl) if stl.is_file() else ""
    state["phase"] = "3d" if glb.is_file() else "stl"
    return state


def _num(text: str) -> float:
    m = re.search(r"(-?\d+(?:\.\d+)?)", str(text or ""))
    if not m:
        raise ModelEditError("请输入数字")
    val = float(m.group(1))
    s = str(text).lower()
    if "cm" in s or "厘米" in s:
        val *= 10.0
    elif re.search(r"\bm\b|米", s) and "mm" not in s and "毫米" not in s:
        val *= 1000.0
    return val


def _parse_params(op: str, param: str, tex_path: str | None, root: Path) -> dict:
    raw = str(param or "").strip()
    s = raw.lower()
    if op == "mesh.resize":
        if not raw:
            raise ModelEditError("改尺寸请填高度（例如 120 或 8cm）")
        h = _num(raw)
        if h <= 0:
            raise ModelEditError("高度必须大于 0")
        return {"height_mm": round(h, 3)}
    if op == "mesh.trim_base":
        if not raw or s in ("auto", "自动"):
            return {"auto": True, "fallback_mm": 6}
        mm = _num(raw)
        if mm <= 0:
            raise ModelEditError("切底高度必须大于 0")
        return {"bottom_mm": round(mm, 3)}
    if op == "mesh.decimate":
        if not raw:
            return {"target_faces": 20000}
        if "%" in s or "半" in s:
            pct = 50.0 if "半" in s else _num(raw)
            ratio = max(0.01, min(0.99, pct / 100.0))
            return {"ratio": round(ratio, 4)}
        if "万" in s:
            return {"target_faces": max(100, int(round(_num(raw) * 10000)))}
        v = _num(raw)
        if 0 < v <= 1:
            return {"ratio": round(max(0.01, min(0.99, v)), 4)}
        return {"target_faces": max(100, int(round(v)))}
    if op == "mesh.set_material":
        tokens = [t for t in re.split(r"[\s,，;；]+", raw) if t]
        if not tokens:
            raise ModelEditError("材质请填颜色（如 #e0523f / 红色），可选金属度、粗糙度（0–1）")
        color = tokens[0]
        nums = []
        for t in tokens[1:]:
            try:
                nums.append(float(t))
            except ValueError:
                pass
        p = {"color": color}
        if len(nums) >= 1:
            p["metallic"] = max(0.0, min(1.0, nums[0]))
        if len(nums) >= 2:
            p["roughness"] = max(0.0, min(1.0, nums[1]))
        if len(nums) < 2:
            p.setdefault("roughness", 0.62)
        return p
    if op == "mesh.rename":
        if not raw:
            raise ModelEditError("改名请填写新名字")
        return {"title": raw[:40]}
    if op == "mesh.set_texture":
        if not tex_path or not Path(tex_path).is_file():
            raise ModelEditError("贴图请先上传一张参考图")
        refs = root / "refs"
        refs.mkdir(parents=True, exist_ok=True)
        dest = refs / f"{int(time.time())}_{Path(tex_path).name}"
        shutil.copy2(tex_path, dest)
        return {"image_path": f"refs/{dest.name}"}
    raise ModelEditError(f"未知改模操作：{op}")


def apply(state: dict, op: str, param: str = "", tex_path: str | None = None,
          *, params: dict | None = None) -> dict:
    """应用一次改模：产生新版本并返回 state（已指向 active 文件）。"""
    op = str(op or "").strip()
    if op not in sops.op_names():
        raise ModelEditError(f"不支持的改模操作：{op}（可选 {', '.join(sops.op_names())}）")
    state = dict(state or {})
    root, index = ensure_baseline(state)
    active = _active_version(index, root)
    if not active:
        raise ModelEditError("没有可用基线版本")
    if params is None:
        params = _parse_params(op, param, tex_path, root)
    else:
        params = dict(params)
        if op == "mesh.set_texture" and not params.get("image_path"):
            raise ModelEditError("贴图需要先在「改模 · 版本」上传参考图")
    vid = _next_vid(index)
    vdir = root / "versions" / vid
    avdir = root / "versions" / active["id"]
    if vdir.exists():
        shutil.rmtree(vdir)
    vdir.mkdir(parents=True, exist_ok=True)
    for name in ("model.stl", "model.glb", "meta.json"):
        if (avdir / name).is_file():
            shutil.copy2(avdir / name, vdir / name)
    try:
        res = sops.apply_op(vdir, op, params, root)
    except SuiteError as exc:
        shutil.rmtree(vdir, ignore_errors=True)
        raise ModelEditError(str(exc))
    except Exception as exc:
        shutil.rmtree(vdir, ignore_errors=True)
        raise ModelEditError(f"{type(exc).__name__}: {exc}")
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    version = {
        "id": vid, "parent": active["id"], "created": now, "op": op,
        "params": {k: v for k, v in params.items() if k != "image_path"},
        "note": res.get("message") or op, "metrics": res["metrics"],
        "files": {"glb": f"versions/{vid}/model.glb", "stl": f"versions/{vid}/model.stl"},
    }
    index.setdefault("versions", []).append(version)
    index["versions"].sort(key=lambda v: v.get("id", ""))
    index["active_version"] = vid
    index["updated"] = now
    if res.get("title"):
        index["title"] = res["title"]
    state = _activate(state, vdir)
    try:
        index["source_hash"] = _hash(vdir / "model.glb") if (vdir / "model.glb").is_file() else _hash(vdir / "model.stl")
    except Exception:
        pass
    _write_json(_index_path(root), index)
    return {"ok": True, "message": res.get("message") or op, "op": op, "params": params,
            "version": version, "active": vid, "state": state, "root": str(root),
            "index": index, "glb": str(vdir / "model.glb"), "stl": str(vdir / "model.stl")}


def restore(state: dict, version_id: str | None = None, *, previous: bool = False) -> dict:
    """回退到指定版本（previous=True 时回退到当前版本的上一版）。"""
    state = dict(state or {})
    root, index = ensure_baseline(state)
    versions = index.get("versions") or []
    active_id = index.get("active_version")
    if previous:
        cur = next((v for v in versions if v.get("id") == active_id), None)
        parent = (cur or {}).get("parent")
        if parent and any(v.get("id") == parent for v in versions):
            version_id = parent
        else:
            idx = next((i for i, v in enumerate(versions) if v.get("id") == active_id), None)
            if idx is None or idx <= 0:
                raise ModelEditError("已经是第一版，没有上一版可回退")
            version_id = versions[idx - 1].get("id")
    vid = str(version_id or "").strip()
    if not vid:
        raise ModelEditError("请选择要回退的版本")
    version = next((v for v in versions if v.get("id") == vid), None)
    if not version:
        raise ModelEditError(f"版本不存在：{vid}")
    vdir = root / "versions" / vid
    if not ((vdir / "model.glb").is_file() or (vdir / "model.stl").is_file()):
        raise ModelEditError(f"版本文件缺失：{vid}")
    index["active_version"] = vid
    index["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
    state = _activate(state, vdir)
    try:
        index["source_hash"] = _hash(vdir / "model.glb") if (vdir / "model.glb").is_file() else _hash(vdir / "model.stl")
    except Exception:
        pass
    _write_json(_index_path(root), index)
    return {"ok": True, "message": f"已回退到 {vid}（{version.get('note') or version.get('op')}）",
            "version": version, "active": vid, "state": state, "root": str(root), "index": index,
            "glb": str(vdir / "model.glb"), "stl": str(vdir / "model.stl")}


def compare(state: dict, version_id: str) -> dict:
    """并排对比：所选版本 vs 当前 active 版本（返回两个 GLB + 指标差异文字）。"""
    state = dict(state or {})
    root, index = ensure_baseline(state)
    versions = index.get("versions") or []
    active_id = index.get("active_version")
    vid = str(version_id or "").strip()
    if not vid:
        raise ModelEditError("请选择要对比的版本")
    a = next((v for v in versions if v.get("id") == vid), None)
    b = next((v for v in versions if v.get("id") == active_id), None)
    if not a:
        raise ModelEditError(f"版本不存在：{vid}")
    if not b:
        raise ModelEditError("没有当前版本")
    if a.get("id") == b.get("id"):
        raise ModelEditError(f"所选就是当前版本（{vid}）；请选另一个版本再对比")
    va, vb = root / "versions" / a["id"], root / "versions" / b["id"]
    ga, gb = va / "model.glb", vb / "model.glb"
    if not ga.is_file() or not gb.is_file():
        raise ModelEditError("版本缺少 model.glb，无法并排预览")
    ma, mb = a.get("metrics") or {}, b.get("metrics") or {}
    fa, fb = int(ma.get("faces") or 0), int(mb.get("faces") or 0)
    ea, eb = ma.get("extents_mm") or [], mb.get("extents_mm") or []
    ca = (ma.get("material") or {}).get("color") or "-"
    cb = (mb.get("material") or {}).get("color") or "-"

    def _delta(x, y, unit=""):
        try:
            d = float(y) - float(x)
            return f"{float(x):.2f} → {float(y):.2f}{unit}（{d:+.2f}）"
        except Exception:
            return f"{x} → {y}"

    lines = [
        f"**并排对比**：`{a['id']}` {a.get('note') or a.get('op')}  vs  当前 `{b['id']}` {b.get('note') or b.get('op')}",
        f"- 面数：{fa:,} → {fb:,}（{fb - fa:+,}）",
        f"- 尺寸：{ea} → {eb} mm",
        f"- 水密：{'✓' if ma.get('watertight') else '✗'} → {'✓' if mb.get('watertight') else '✗'}",
        f"- 材质：{ca} → {cb}",
        "（左=所选版本，右=当前版本；可拖动旋转对比。要恢复所选版本点「回退到所选版本」。）",
    ]
    return {"ok": True, "a": {"id": a["id"], "note": a.get("note"), "metrics": ma},
            "b": {"id": b["id"], "note": b.get("note"), "metrics": mb},
            "glb_a": str(ga), "glb_b": str(gb), "text": "\n".join(lines)}


__all__ = ["OPS", "ModelEditError", "apply", "restore", "ensure_baseline",
           "version_choices", "status_text", "compare"]
