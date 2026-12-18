# -*- coding: utf-8 -*-
"""P0-2 拆件 / 连接件 / 打印检查 / 3MF 单测。"""
from __future__ import annotations

import json
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
import trimesh

from backend import part_split as ps


def _box(path: Path, ext=(60.0, 40.0, 80.0)):
    m = trimesh.creation.box(extents=list(ext))
    m.apply_translation([0, 0, ext[2] / 2.0])
    m.export(path)
    return path


def test_split_two_parts_with_double_pins(tmp_path):
    src = _box(tmp_path / "box.stl", (60, 40, 80))
    r = ps.split_mesh(src, out_root=tmp_path / "out", parts=2, axis="z", pins=True, title="测试盒")
    assert len(r["parts"]) == 2
    assert all(p["watertight"] for p in r["parts"])
    assert all(p["components"] == 1 for p in r["parts"])
    con = r["connectors"][0]
    assert con["pins"] == 2 and con["anti_rotation"] is True
    assert con["clearance"] == 0.4
    assert len(con["positions_mm"]) == 2
    # 切面在高度中间附近，两件都落在床面
    assert 30 <= r["cut_positions_mm"][0] <= 50
    assert all(abs(x["bed_extents_mm"][2] - x["extents_mm"][2]) < 1.0 for x in r["parts"])
    # 导出文件齐全
    files = r["files"]
    for k in ("zip", "assembly_3mf", "assembly_glb", "report_json", "readme"):
        assert Path(files[k]).is_file(), k
    with zipfile.ZipFile(files["zip"]) as zf:
        names = set(zf.namelist())
        assert {"part_01.stl", "part_02.stl", "assembly.3mf", "assembly.glb",
                "split_report.json", "README.txt"} <= names
    # 3MF 结构
    with zipfile.ZipFile(files["assembly_3mf"]) as zf:
        assert "[Content_Types].xml" in zf.namelist() and "_rels/.rels" in zf.namelist()
        root = ET.fromstring(zf.read("3D/3dmodel.model"))
    ns = {"m": "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"}
    objs = root.findall(".//m:object", ns)
    items = root.findall(".//m:item", ns)
    assert len(objs) == 2 and len(items) == 2
    assert [o.get("name") for o in objs] == ["part_01", "part_02"]
    assert len(root.findall(".//m:vertex", ns)) > 100
    assert len(root.findall(".//m:triangle", ns)) > 100
    # GLB 可读
    scene = trimesh.load(files["assembly_glb"], force="scene")
    assert len(scene.geometry) == 2
    # 报告
    rep = json.loads(Path(files["report_json"]).read_text(encoding="utf-8"))
    assert rep["schema"] == 1 and rep["title"] == "测试盒"
    assert rep["printable"] is True
    assert any(c["name"] == "防转（≥2 销/处）" and c["ok"] for c in rep["checks"])


def test_split_three_parts_connectors(tmp_path):
    src = _box(tmp_path / "tall.stl", (70, 50, 90))
    r = ps.split_mesh(src, out_root=tmp_path / "out", parts=3, axis="z", pins=True)
    assert len(r["parts"]) == 3
    assert all(p["watertight"] for p in r["parts"])
    assert [c["between"] for c in r["connectors"]] == [[1, 2], [2, 3]]
    assert sum(c["pins"] for c in r["connectors"]) >= 2
    assert len(r["cut_positions_mm"]) == 2
    # 切面递增
    assert r["cut_positions_mm"][0] < r["cut_positions_mm"][1]
    with zipfile.ZipFile(r["files"]["assembly_3mf"]) as zf:
        root = ET.fromstring(zf.read("3D/3dmodel.model"))
    ns = {"m": "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"}
    assert len(root.findall(".//m:object", ns)) == 3
    assert len(root.findall(".//m:item", ns)) == 3


def test_split_x_axis_and_no_pins(tmp_path):
    src = _box(tmp_path / "wide.stl", (100, 40, 30))
    r = ps.split_mesh(src, out_root=tmp_path / "out", parts=2, axis="x", pins=False)
    assert len(r["parts"]) == 2
    assert r["connectors"][0]["pins"] == 0
    assert r["connectors"][0]["enabled"] is False
    assert abs(r["cut_positions_mm"][0]) <= 10  # 居中盒子切在 x≈0
    assert all(p["watertight"] for p in r["parts"])


def test_print_check_detects_bad_mesh(tmp_path):
    # 开放网格（缺一个面）→ 非水密告警
    m = trimesh.creation.box(extents=[20, 20, 20])
    m.faces = m.faces[:-1]
    bad = tmp_path / "open.stl"
    m.export(bad)
    chk = ps.print_check(ps.load_mesh(bad))
    assert chk["stats"]["watertight"] is False
    assert any("非水密" in x for x in chk["issues"])
    assert chk["ok"] is False


def test_split_rejects_unknown_parts(tmp_path):
    src = _box(tmp_path / "b.stl")
    with pytest.raises(ps.SplitError):
        ps.split_mesh(src, out_root=tmp_path / "out", parts=4)
    with pytest.raises(ps.SplitError):
        ps.split_mesh(tmp_path / "missing.stl", out_root=tmp_path / "out")
