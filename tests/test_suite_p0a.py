# -*- coding: utf-8 -*-
"""P0-A 可编辑资产：Store / Ops / Agent / HTTP 回归。"""
from __future__ import annotations

import base64
import io
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np
import pytest
import trimesh
from PIL import Image


def _make_sample(root: Path):
    """造一个水密球 + 参考图 + PNG 上传图。"""
    src = root / "outputs" / "gallery-1216" / "sample"
    src.mkdir(parents=True, exist_ok=True)
    mesh = trimesh.creation.icosphere(subdivisions=3, radius=10.0)
    mesh.apply_translation([0, 0, 10.0])  # z 0..20
    mesh.export(src / "sample.stl")
    img = Image.new("RGB", (256, 256), (200, 40, 40))
    img.save(src / "front.png")
    img.save(root / "upload.png")
    return src


def _png_b64(color=(40, 120, 220)) -> str:
    buf = io.BytesIO()
    Image.new("RGB", (128, 128), color).save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


@pytest.fixture()
def svc(tmp_path):
    _make_sample(tmp_path)
    from backend.suite.service import SuiteService
    return SuiteService(root=tmp_path)


def _import(svc, title="测试球"):
    pid, _ = svc.store.import_source("gallery:gallery-1216/sample", title)
    return pid


# ── Agent 解析（纯函数）──────────────────────────────────────────
def test_parse_resize_units():
    from backend.suite.agent import parse_instruction
    p = parse_instruction("把高度改成 60 毫米")
    assert p["ok"] and p["ops"] == [{"op": "mesh.resize", "params": {"height_mm": 60.0}}]
    p = parse_instruction("高度改成 6 厘米")
    assert p["ops"][0]["params"]["height_mm"] == 60.0
    p = parse_instruction("放大 1.2 倍")
    assert p["ops"][0]["params"] == {"scale": 1.2}
    p = parse_instruction("缩小 20%")
    assert p["ops"][0]["params"]["scale"] == pytest.approx(0.8)
    p = parse_instruction("缩小到 20%")
    assert p["ops"][0]["params"]["scale"] == pytest.approx(0.2)
    p = parse_instruction("把高度改成 60 毫米，然后减面到 2 万")
    assert [o["op"] for o in p["ops"]] == ["mesh.resize", "mesh.decimate"]
    assert p["ops"][1]["params"]["target_faces"] == 20000


def test_parse_trim_decimate_material_texture_rename():
    from backend.suite.agent import parse_instruction
    p = parse_instruction("切掉底座")
    assert p["ops"] == [{"op": "mesh.trim_base", "params": {"auto": True, "fallback_mm": 6}}]
    p = parse_instruction("切掉底部 8 毫米")
    assert p["ops"][0]["params"]["bottom_mm"] == 8.0
    p = parse_instruction("减面到 2 万")
    assert p["ops"][0]["params"] == {"target_faces": 20000}
    p = parse_instruction("面数减半")
    assert p["ops"][0]["params"] == {"ratio": 0.5}
    p = parse_instruction("改成红色，哑光")
    assert len(p["ops"]) == 1  # 合并成一个材质版本
    assert p["ops"][0]["op"] == "mesh.set_material"
    assert p["ops"][0]["params"]["color"] == "#d93a2f"
    assert p["ops"][0]["params"]["roughness"] == 0.86
    p = parse_instruction("用参考图贴图", refs=["front.png"])
    assert p["ops"] == [{"op": "mesh.set_texture", "params": {"image_ref": "front.png"}}]
    p = parse_instruction("用这张图贴图", has_upload=True)
    assert p["ops"] == [{"op": "mesh.set_texture", "params": {"_use_upload": True}}]
    p = parse_instruction("改名为夜灯")
    assert p["ops"] == [{"op": "mesh.rename", "params": {"title": "夜灯"}}]


def test_parse_unknown_and_empty():
    from backend.suite.agent import parse_instruction
    assert parse_instruction("")["ok"] is False
    p = parse_instruction("帮我做一个赛博朋克城市")
    assert p["ok"] is False and p["ops"] == []


# ── Store / Ops / Service ───────────────────────────────────────
def test_import_and_versions(svc):
    pid = _import(svc)
    doc = svc.store.load_doc(pid)
    assert [v["id"] for v in doc["versions"]] == ["v001"]
    m = doc["versions"][0]["metrics"]
    assert m["faces"] > 1000 and m["watertight"] is True
    assert m["extents_mm"][2] == pytest.approx(20.0, abs=0.2)
    assert (svc.store.suite_dir(pid) / "versions" / "v001" / "model.stl").is_file()
    assert (svc.store.suite_dir(pid) / "versions" / "v001" / "model.glb").is_file()
    assert svc.store.ref_file(pid, "front.png").is_file()


def test_ops_resize_trim_decimate_material_texture(svc):
    pid = _import(svc)
    r = svc.apply_op(pid, "mesh.resize", {"height_mm": 60})
    assert r["version"]["id"] == "v002"
    m = r["version"]["metrics"]
    assert m["extents_mm"][2] == pytest.approx(60.0, abs=0.3)
    assert m["faces"] == 1280  # 20 面球的细分 3 级
    r = svc.apply_op(pid, "mesh.set_material", {"color": "红色", "roughness": 0.86, "metallic": 0})
    assert r["version"]["metrics"]["material"]["color"] == "#d93a2f"
    assert r["version"]["metrics"]["texture"]["applied"] is False
    r = svc.apply_op(pid, "mesh.trim_base", {"bottom_mm": 6})
    m = r["version"]["metrics"]
    assert m["watertight"] is True
    assert m["extents_mm"][2] == pytest.approx(54.0, abs=0.6)
    r = svc.apply_op(pid, "mesh.decimate", {"target_faces": 400})
    m = r["version"]["metrics"]
    assert 200 <= m["faces"] <= 500
    r = svc.apply_op(pid, "mesh.set_texture", {"image_ref": "front.png"})
    m = r["version"]["metrics"]
    assert m["texture"]["applied"] is True
    assert m["texture"]["source"].endswith("refs/front.png")
    glb = svc.store.version_file(pid, r["version"]["id"], "model.glb")
    loaded = trimesh.load(str(glb), force="scene")
    assert loaded.geometry
    # 贴图后改颜色 → 恢复平涂（贴图清除）
    r = svc.apply_op(pid, "mesh.set_material", {"color": "#3b82f6"})
    assert r["version"]["metrics"]["texture"]["applied"] is False
    assert r["version"]["metrics"]["material"]["color"] == "#3b82f6"


def test_agent_edit_upload_and_restore(svc):
    pid = _import(svc)
    r = svc.agent_edit(pid, "把高度改成 60 毫米，然后减面到 500")
    assert r["ok"] is True
    assert len(r["versions"]) == 2
    assert r["project"]["active_version"] == r["versions"][-1]["id"]
    r = svc.agent_edit(pid, "用这张图贴图", image_base64=_png_b64(), filename="blue.png")
    assert r["ok"] is True
    assert r["project"]["versions"][-1]["metrics"]["texture"]["applied"] is True
    assert r["project"]["versions"][-1]["metrics"]["texture"]["source"].startswith("uploads/")
    r = svc.agent_edit(pid, "改名为夜灯")
    assert r["ok"] and r["project"]["title"] == "夜灯"
    r = svc.agent_edit(pid, "帮我做一个赛博朋克城市")
    assert r["ok"] is False and r["project"]["active_version"] == "v005"
    # 回退到 v001；文件不动，active 指回旧版本
    r = svc.restore(pid, "v001")
    assert r["project"]["active_version"] == "v001"
    assert len(r["project"]["versions"]) == 5
    assert r["project"]["versions"][0]["urls"]["glb"].endswith("/v001/model.glb")


def test_sources_import_does_not_touch_source(svc):
    src = Path(svc.store.root) / "outputs" / "gallery-1216" / "sample" / "sample.stl"
    before = src.read_bytes()
    pid = _import(svc)
    assert src.read_bytes() == before
    assert svc.store.suite_dir(pid).is_relative_to(svc.store.root)


def test_export_glb_is_y_up_and_pbr(tmp_path):
    """STL 规范 Z-up；导出 GLB 必须转 Y-up（高到 Y），且颜色/金属/粗糙度写入 PBR。"""
    from backend.suite import ops
    mesh = trimesh.creation.box(extents=[10.0, 20.0, 30.0])
    mesh.apply_translation([0, 0, 15.0])
    out = tmp_path / "box.glb"
    ops.export_glb(mesh, out, {"color": "#d93a2f", "metallic": 0.8, "roughness": 0.2})
    scene = trimesh.load(str(out), force="scene")
    g = list(scene.geometry.values())[0]
    ext = [round(float(x), 1) for x in g.extents]
    assert ext == [10.0, 30.0, 20.0]  # 高 30 在 Y
    mat = g.visual.material
    assert list(mat.baseColorFactor)[:3] == [217, 58, 47]
    assert mat.metallicFactor == pytest.approx(0.8)
    assert mat.roughnessFactor == pytest.approx(0.2)


def test_tiny_geometry_is_not_listed_as_source(tmp_path):
    """projects/t 的 4B/7B 残件不能被当作可导入来源（否则导入 400）。"""
    from backend.suite.store import SuiteStore
    bad = tmp_path / "projects" / "t"
    bad.mkdir(parents=True)
    (bad / "model.glb").write_bytes(b"glTF")
    (bad / "model.stl").write_bytes(b"solid x")
    _make_sample(tmp_path)
    srcs = SuiteStore(tmp_path).list_sources()
    ids = [s["id"] for s in srcs]
    assert "project:t" not in ids
    assert "gallery:gallery-1216/sample" in ids


# ── HTTP ────────────────────────────────────────────────────────
@pytest.fixture()
def server(tmp_path):
    _make_sample(tmp_path)
    ui = tmp_path / "ui"
    ui.mkdir()
    (ui / "index.html").write_text("<h1>suite</h1>", encoding="utf-8")
    from backend.suite.server import make_server
    srv = make_server("127.0.0.1", 0, root=tmp_path, ui_dir=ui)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_port}", tmp_path
    srv.shutdown()
    srv.server_close()
    t.join(timeout=5)


def _req(base, path, data=None, timeout=30):
    req = urllib.request.Request(base + path, data=None if data is None else json.dumps(data).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            ctype = r.headers.get("Content-Type", "")
            return r.status, (json.loads(raw) if "json" in ctype else raw)
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            return exc.code, json.loads(raw)
        except Exception:
            return exc.code, raw


def test_http_flow(server):
    base, _root = server
    st, h = _req(base, "/api/health")
    assert st == 200 and h["ok"] is True
    st, s = _req(base, "/api/sources")
    assert any(x["id"] == "gallery:gallery-1216/sample" for x in s["sources"])
    st, imp = _req(base, "/api/import", {"source_id": "gallery:gallery-1216/sample", "title": "接口球"})
    assert st == 200 and imp["ok"] is True
    pid = imp["project"]["id"]
    st, r = _req(base, f"/api/projects/{pid}/op", {"op": "mesh.resize", "params": {"height_mm": 60}})
    assert st == 200 and r["version"]["id"] == "v002"
    st, a = _req(base, f"/api/projects/{pid}/agent", {"text": "改成红色，金属"})
    assert st == 200 and a["ok"] is True and a["project"]["active_version"] == "v003"
    assert a["project"]["versions"][-1]["metrics"]["material"]["metallic"] > 0.5
    st, r = _req(base, f"/api/projects/{pid}/restore", {"version": "v001"})
    assert st == 200 and r["project"]["active_version"] == "v001"
    # 下载 GLB/STL + 参考图；拒绝越界
    raw = urllib.request.urlopen(base + f"/api/projects/{pid}/file/v002/model.glb", timeout=20).read()
    assert raw[:4] == b"glTF"
    raw = urllib.request.urlopen(base + f"/api/projects/{pid}/file/v002/model.stl", timeout=20).read()
    assert len(raw) > 100
    img = urllib.request.urlopen(base + f"/api/projects/{pid}/ref/front.png", timeout=20).read()
    assert img[:8] == b"\x89PNG\r\n\x1a\n"
    st, bad = _req(base, f"/api/projects/{pid}/file/v002/../project.json")
    assert st in (400, 404)
    st, bad = _req(base, "/api/projects/nope")
    assert st == 400 and bad["ok"] is False
    st, page = _req(base, "/")
    assert st == 200 and b"suite" in page
