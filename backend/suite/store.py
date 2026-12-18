# -*- coding: utf-8 -*-
"""P0-A 可编辑资产核心：Project / AssetVersion / Op 存储。

设计原则（见 docs/VISION / P0A 契约）：
  · 生成只是 op 的一种；每个 op 产出追加式版本（append-only），旧版本永不覆盖；
  · 旧项目（projects/*、outputs/gallery-*）只读导入，不改原文件；
  · 数据落在 outputs/suite/<project>/suite/ 下，可整体迁移/打包。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
GEOM_EXTS = {".stl", ".glb", ".gltf"}
SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,80}$")


def now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def slugify(name: str, limit: int = 24) -> str:
    s = re.sub(r"[^A-Za-z0-9\u4e00-\u9fff]+", "-", str(name or "item")).strip("-")
    s = s or "item"
    return s[:limit]


class SuiteError(RuntimeError):
    """业务错误（返回给前端，不打印堆栈）。"""


class SuiteStore:
    def __init__(self, root: str | Path | None = None):
        self.root = Path(root or REPO_ROOT).resolve()
        self.suite_root = self.root / "outputs" / "suite"
        self.projects_dir = self.root / "projects"
        self.lock = threading.RLock()

    # ── 路径与安全 ────────────────────────────────────────────────
    def _check_id(self, project_id: str) -> str:
        pid = str(project_id or "")
        if not SAFE_ID.match(pid):
            raise SuiteError("作品 id 不合法")
        return pid

    def project_dir(self, project_id: str) -> Path:
        pid = self._check_id(project_id)
        p = (self.suite_root / pid).resolve()
        if not p.is_relative_to(self.suite_root.resolve()):
            raise SuiteError("作品路径越界")
        return p

    def suite_dir(self, project_id: str) -> Path:
        return self.project_dir(project_id) / "suite"

    def _doc_path(self, project_id: str) -> Path:
        return self.suite_dir(project_id) / "project.json"

    def _read_json(self, path: Path, default: Any = None) -> Any:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return default

    def _write_json(self, path: Path, data: Any) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + f".tmp-{os.getpid()}-{threading.get_ident()}")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)

    # ── 列表 / 读取 ───────────────────────────────────────────────
    def list_projects(self) -> list[dict]:
        out: list[dict] = []
        if not self.suite_root.is_dir():
            return out
        for d in sorted(self.suite_root.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
            if not d.is_dir():
                continue
            doc = self._read_json(d / "suite" / "project.json")
            if not isinstance(doc, dict):
                continue
            active = self._active_version(doc)
            out.append({
                "id": doc["id"],
                "title": doc.get("title") or doc["id"],
                "active_version": active.get("id") if active else "",
                "version_count": len(doc.get("versions") or []),
                "updated": doc.get("updated") or "",
                "metrics": self._summary_metrics(active),
            })
        return out

    @staticmethod
    def _summary_metrics(v: dict | None) -> dict:
        m = (v or {}).get("metrics") or {}
        return {"faces": m.get("faces"), "extents_mm": m.get("extents_mm"),
                "watertight": m.get("watertight"), "material": m.get("material"),
                "texture": m.get("texture")}

    @staticmethod
    def _active_version(doc: dict) -> dict | None:
        active = doc.get("active_version") or ""
        for v in doc.get("versions") or []:
            if v.get("id") == active:
                return v
        vs = doc.get("versions") or []
        return vs[-1] if vs else None

    def load_doc(self, project_id: str) -> dict:
        pid = self._check_id(project_id)
        doc = self._read_json(self._doc_path(pid))
        if not isinstance(doc, dict) or not doc.get("versions"):
            raise SuiteError(f"作品不存在：{pid}")
        return doc

    def detail(self, project_id: str, base_url: str = "") -> dict:
        """返回前端 detail：版本、URL、参考图、当前 active 等。"""
        pid = self._check_id(project_id)
        doc = self.load_doc(pid)
        versions = []
        for v in doc.get("versions") or []:
            vv = dict(v)
            vid = v.get("id", "")
            vv["urls"] = {
                "glb": f"/api/projects/{pid}/file/{vid}/model.glb",
                "stl": f"/api/projects/{pid}/file/{vid}/model.stl",
            }
            versions.append(vv)
        refs = []
        for r in doc.get("refs") or []:
            refs.append({"name": r.get("name"), "url": f"/api/projects/{pid}/ref/{r.get('name')}"})
        return {
            "id": doc["id"], "title": doc.get("title") or doc["id"],
            "created": doc.get("created"), "updated": doc.get("updated"),
            "active_version": doc.get("active_version"),
            "versions": versions, "refs": refs,
            "source": doc.get("source") or {},
            "events": (doc.get("events") or [])[-20:],
        }

    def active_version(self, project_id: str) -> dict:
        doc = self.load_doc(project_id)
        v = self._active_version(doc)
        if not v:
            raise SuiteError("作品没有版本")
        return v

    # ── 可导入来源 ───────────────────────────────────────────────
    def _dir_geometry(self, d: Path) -> tuple[Path | None, Path | None]:
        stl = None
        glb = None
        for f in sorted(d.iterdir()):
            if not f.is_file():
                continue
            try:
                # 2026-12-18：projects/t 里有 4B/7B 残件，曾被列为可导入来源 → 导入报 400。
                # 过小的几何不当作来源（有效 STL 最小 ~84B 头 + 数据，GLB 至少 12B 头 + JSON）。
                if f.stat().st_size < 128:
                    continue
            except OSError:
                continue
            low = f.name.lower()
            if low.endswith(".stl") and stl is None:
                stl = f
            elif low.endswith((".glb", ".gltf")) and glb is None:
                glb = f
        return stl, glb

    def _dir_refs(self, d: Path) -> list[Path]:
        imgs = [f for f in sorted(d.iterdir()) if f.is_file() and f.suffix.lower() in IMAGE_EXTS]
        # 参考图优先 front/selected/preview/face/side/back
        order = ["front.png", "front.jpg", "selected.jpg", "selected.png", "preview.png",
                 "face.png", "view.png", "side.png", "back.png"]
        rank = {n: i for i, n in enumerate(order)}
        imgs.sort(key=lambda f: (rank.get(f.name.lower(), 99), f.name.lower()))
        return imgs[:8]

    def _preview_for(self, d: Path) -> str:
        for n in ("front.png", "front.jpg", "selected.jpg", "preview.png", "face.png"):
            if (d / n).is_file():
                return n
        return ""

    def list_sources(self) -> list[dict]:
        """只读扫描可导入的旧项目 / gallery 作品。"""
        out: list[dict] = []
        if self.projects_dir.is_dir():
            for d in sorted(self.projects_dir.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
                if not d.is_dir() or not re.match(r"^[A-Za-z0-9_.-]+$", d.name):
                    continue
                stl, glb = self._dir_geometry(d)
                if not stl and not glb:
                    continue
                out.append({
                    "id": f"project:{d.name}", "kind": "project", "name": d.name,
                    "label": f"旧项目 · {d.name}", "path": str(d),
                    "stl_ok": bool(stl), "glb_ok": bool(glb),
                    "stl": stl.name if stl else "", "glb": glb.name if glb else "",
                    "preview": self._preview_for(d),
                    "refs": [f.name for f in self._dir_refs(d)],
                })
        gdir = self.root / "outputs"
        if gdir.is_dir():
            for d in sorted(gdir.glob("gallery-*")):
                if not d.is_dir():
                    continue
                for sub in sorted(d.iterdir()):
                    if not sub.is_dir():
                        continue
                    stl, glb = self._dir_geometry(sub)
                    if not stl and not glb:
                        continue
                    out.append({
                        "id": f"gallery:{d.name}/{sub.name}", "kind": "gallery",
                        "name": f"{d.name}/{sub.name}",
                        "label": f"作品集 · {sub.name}", "path": str(sub),
                        "stl_ok": bool(stl), "glb_ok": bool(glb),
                        "stl": stl.name if stl else "", "glb": glb.name if glb else "",
                        "preview": self._preview_for(sub),
                        "refs": [f.name for f in self._dir_refs(sub)],
                    })
        return out

    def resolve_source(self, source_id: str) -> dict:
        for s in self.list_sources():
            if s["id"] == source_id:
                return s
        raise SuiteError(f"来源不存在：{source_id}")

    # ── 导入 ─────────────────────────────────────────────────────
    def import_source(self, source_id: str, title: str = "") -> tuple[str, dict]:
        from . import ops  # 延迟导入，避免循环

        src = self.resolve_source(source_id)
        src_dir = Path(src["path"]).resolve()
        if not src_dir.is_relative_to(self.root):
            raise SuiteError("来源路径不在仓库内")
        stl = src_dir / src["stl"] if src.get("stl") else None
        glb = src_dir / src["glb"] if src.get("glb") else None
        geom = stl if (stl and stl.is_file()) else glb
        if not geom or not geom.is_file():
            raise SuiteError("来源没有可用的 STL/GLB")

        with self.lock:
            base = time.strftime("%Y%m%d-%H%M%S") + "-" + slugify(src["name"].split("/")[-1])
            pid = base
            n = 1
            while (self.suite_root / pid).exists():
                n += 1
                pid = f"{base}-{n}"
            sdir = self.suite_root / pid / "suite"
            sdir.mkdir(parents=True, exist_ok=True)
            refs_out = []
            for f in self._dir_refs(src_dir):
                try:
                    dest = sdir / "refs" / f.name
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(f, dest)
                    refs_out.append({"name": f.name, "source": str(f)})
                except Exception:
                    continue
            mesh, load_info = ops.load_geometry(geom)
            material = ops.read_initial_material(glb if glb and glb.is_file() else None) or dict(ops.DEFAULT_MATERIAL)
            vdir = sdir / "versions" / "v001"
            vdir.mkdir(parents=True, exist_ok=True)
            stl_path = vdir / "model.stl"
            glb_path = vdir / "model.glb"
            mesh.export(stl_path)
            ops.export_glb(mesh, glb_path, material, texture_source=None, suite_dir=sdir)
            metrics = ops.compute_metrics(mesh, material, None, glb_path, stl_path)
            v_meta = {"metrics": metrics}
            self._write_json(vdir / "meta.json", v_meta)
            created = now_iso()
            version = {
                "id": "v001", "parent": None, "created": created, "author": "human",
                "op": "import", "params": {"source": source_id}, "note": "导入初始版本",
                "metrics": metrics, "files": {"glb": "versions/v001/model.glb", "stl": "versions/v001/model.stl"},
            }
            doc = {
                "schema": 1, "id": pid, "title": (title or src["name"].split("/")[-1]).strip()[:60],
                "created": created, "updated": created,
                "active_version": "v001",
                "versions": [version],
                "refs": refs_out,
                "source": {"kind": src["kind"], "name": src["name"], "path": str(src_dir),
                           "geometry": geom.name, "units": load_info.get("units", "mm"),
                           "scaled_from_glb": load_info.get("scaled_from_glb", False)},
                "events": [{"time": created, "kind": "import", "note": f"导入 {source_id}"}],
            }
            self._write_json(self._doc_path(pid), doc)
        return pid, doc

    # ── 版本写入 ─────────────────────────────────────────────────
    def begin_version(self, project_id: str) -> tuple[dict, dict, str, Path]:
        """分配下一个版本号并从 active 复制基线文件。返回 (doc, active, vid, vdir)。"""
        with self.lock:
            doc = self.load_doc(project_id)
            active = self._active_version(doc)
            if not active:
                raise SuiteError("作品没有 active 版本")
            nums = []
            for v in doc.get("versions") or []:
                m = re.match(r"^v(\d+)$", str(v.get("id") or ""))
                if m:
                    nums.append(int(m.group(1)))
            vid = f"v{max(nums or [0]) + 1:03d}"
            vdir = self.suite_dir(project_id) / "versions" / vid
            if vdir.exists():
                shutil.rmtree(vdir)
            vdir.mkdir(parents=True, exist_ok=True)
            avdir = self.suite_dir(project_id) / "versions" / active["id"]
            for name in ("model.stl", "model.glb", "meta.json"):
                src = avdir / name
                if src.is_file():
                    shutil.copy2(src, vdir / name)
            return doc, active, vid, vdir

    def finalize_version(self, project_id: str, active: dict, vid: str, *, author: str,
                         op: str, params: dict, note: str, metrics: dict, title: str = "") -> tuple[dict, dict]:
        with self.lock:
            doc = self.load_doc(project_id)
            created = now_iso()
            version = {
                "id": vid, "parent": active.get("id"), "created": created,
                "author": author, "op": op, "params": params, "note": note or op,
                "metrics": metrics,
                "files": {"glb": f"versions/{vid}/model.glb", "stl": f"versions/{vid}/model.stl"},
            }
            doc["versions"] = [v for v in doc.get("versions") or [] if v.get("id") != vid] + [version]
            doc["versions"].sort(key=lambda v: v.get("id", ""))
            doc["active_version"] = vid
            doc["updated"] = created
            if title:
                doc["title"] = str(title)[:60]
            doc.setdefault("events", []).append({
                "time": created, "kind": "op", "op": op, "version": vid,
                "author": author, "note": note or op,
            })
            doc["events"] = doc["events"][-100:]
            self._write_json(self._doc_path(project_id), doc)
            return version, doc

    def abort_version(self, project_id: str, vid: str) -> None:
        try:
            vdir = self.suite_dir(project_id) / "versions" / vid
            if vdir.exists():
                shutil.rmtree(vdir)
        except Exception:
            pass

    def restore(self, project_id: str, version_id: str) -> dict:
        with self.lock:
            doc = self.load_doc(project_id)
            ids = {v.get("id") for v in doc.get("versions") or []}
            if version_id not in ids:
                raise SuiteError(f"版本不存在：{version_id}")
            if doc.get("active_version") == version_id:
                return doc
            doc["active_version"] = version_id
            ts = now_iso()
            doc["updated"] = ts
            doc.setdefault("events", []).append({"time": ts, "kind": "restore", "version": version_id})
            doc["events"] = doc["events"][-100:]
            self._write_json(self._doc_path(project_id), doc)
            return doc

    # ── 文件 / 上传 ───────────────────────────────────────────────
    def version_file(self, project_id: str, version_id: str, name: str) -> Path:
        if name not in ("model.glb", "model.stl"):
            raise SuiteError("只允许读取模型文件")
        if not re.match(r"^v\d{3,}$", version_id or ""):
            raise SuiteError("版本号不合法")
        p = self.suite_dir(project_id) / "versions" / version_id / name
        if not p.is_file():
            raise SuiteError("文件不存在")
        return p

    def ref_file(self, project_id: str, name: str) -> Path:
        if not re.match(r"^[A-Za-z0-9_.\-\u4e00-\u9fff]+$", name or "") or ".." in name:
            raise SuiteError("参考图名不合法")
        p = self.suite_dir(project_id) / "refs" / name
        if not p.is_file():
            raise SuiteError("参考图不存在")
        return p

    def save_upload(self, project_id: str, image_base64: str, filename: str = "upload.png") -> str:
        """把前端上传图片写入 suite/uploads，返回 suite 相对路径。"""
        import base64
        import io
        try:
            from PIL import Image
        except Exception as exc:  # pragma: no cover
            raise SuiteError(f"缺少 Pillow：{exc}")
        raw = str(image_base64 or "")
        if "," in raw and raw.strip().lower().startswith("data:"):
            raw = raw.split(",", 1)[1]
        try:
            data = base64.b64decode(raw, validate=True)
        except Exception:
            raise SuiteError("图片 base64 不合法")
        if len(data) > 16 * 1024 * 1024:
            raise SuiteError("图片太大（上限 16MB）")
        try:
            im = Image.open(io.BytesIO(data))
            im.verify()
            im = Image.open(io.BytesIO(data))
            fmt = (im.format or "PNG").lower()
        except Exception:
            raise SuiteError("不是有效图片")
        ext = {"jpeg": "jpg", "png": "png", "webp": "webp", "bmp": "bmp"}.get(fmt, "png")
        stem = slugify(Path(filename or "upload").stem, 24) or "upload"
        updir = self.suite_dir(project_id) / "uploads"
        updir.mkdir(parents=True, exist_ok=True)
        name = f"{time.strftime('%Y%m%d-%H%M%S')}-{stem}.{ext}"
        dest = updir / name
        dest.write_bytes(data)
        return f"uploads/{name}"

    def save_upload_to(self, dest: Path, image_base64: str, filename: str = "upload.png") -> Path:
        """无项目上下文时保存上传（测试/工具）。"""
        import base64
        import io
        raw = str(image_base64 or "")
        if "," in raw and raw.strip().lower().startswith("data:"):
            raw = raw.split(",", 1)[1]
        data = base64.b64decode(raw, validate=True)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        return dest


__all__ = ["SuiteStore", "SuiteError", "slugify", "now_iso", "REPO_ROOT"]
