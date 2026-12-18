# -*- coding: utf-8 -*-
"""P0-6 改模 / 版本（P0-A ops 接旧 UI）单测。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
import trimesh

from backend import model_edit as me


def _project(tmp_path: Path) -> dict:
    p = tmp_path / "proj"
    p.mkdir(parents=True, exist_ok=True)
    m = trimesh.creation.icosphere(subdivisions=3, radius=10.0)
    m.apply_translation([0, 0, 10.0])  # z 0..20
    glb = p / "model.glb"
    m.export(glb)
    stl = p / "model.stl"
    m.export(stl)
    return {"path": str(p), "folder": "proj", "glb_path": str(glb), "stl_path": str(stl),
            "phase": "stl", "user_prompt": "测试球"}


def test_baseline_and_ops_versions(tmp_path):
    st = _project(tmp_path)
    root, idx = me.ensure_baseline(st)
    assert idx["active_version"] == "v001" and len(idx["versions"]) == 1
    assert (root / "versions" / "v001" / "model.glb").is_file()
    assert me.version_choices(st)[0][0][0].startswith("v001")
    # 改尺寸
    r = me.apply(st, "mesh.resize", "60")
    assert r["active"] == "v002" and r["version"]["parent"] == "v001"
    st = r["state"]
    ext = r["version"]["metrics"]["extents_mm"]
    assert abs(ext[2] - 60.0) < 1.0
    assert Path(st["glb_path"]).is_file() and Path(st["stl_path"]).is_file()
    # 材质
    r = me.apply(st, "mesh.set_material", "#d93a2f 0.2 0.8")
    st = r["state"]
    assert r["version"]["metrics"]["material"]["color"] == "#d93a2f"
    assert r["version"]["metrics"]["material"]["metallic"] == pytest.approx(0.2)
    # 减面
    r = me.apply(st, "mesh.decimate", "200")
    st = r["state"]
    assert r["version"]["metrics"]["faces"] <= 200
    # 改名（不改几何）
    r = me.apply(st, "mesh.rename", "夜灯")
    st = r["state"]
    assert r["index"]["title"] == "夜灯"
    assert r["version"]["metrics"]["faces"] <= 200
    # 版本列表
    choices, active = me.version_choices(st)
    assert active == "v005"
    assert [c[1] for c in choices] == ["v001", "v002", "v003", "v004", "v005"]
    assert "夜灯" in me.status_text(st)
    # 回退 v001
    r = me.restore(st, "v001")
    st = r["state"]
    assert r["active"] == "v001"
    assert abs(r["version"]["metrics"]["extents_mm"][2] - 20.0) < 1.0
    assert me.version_choices(st)[1] == "v001"
    # 从 v001 再改 → v006（历史保留）
    r = me.apply(st, "mesh.resize", "8cm")
    assert r["active"] == "v006"
    assert abs(r["version"]["metrics"]["extents_mm"][2] - 80.0) < 1.5
    # 回退上一版（v006 -> v001）
    r = me.restore(r["state"], previous=True)
    assert r["active"] == "v001"


def test_trim_and_parse_errors(tmp_path):
    st = _project(tmp_path)
    r = me.apply(st, "mesh.trim_base", "5")
    assert r["active"] == "v002"
    assert r["version"]["metrics"]["extents_mm"][2] <= 16.0
    # 自动切底（球没有明显平底 → fallback 6mm）
    r = me.apply(r["state"], "mesh.trim_base", "auto")
    assert r["active"] == "v003"
    with pytest.raises(me.ModelEditError):
        me.apply(r["state"], "mesh.resize", "abc")
    with pytest.raises(me.ModelEditError):
        me.apply(r["state"], "mesh.decimate", "")
    with pytest.raises(me.ModelEditError):
        me.apply(r["state"], "mesh.set_material", "")
    with pytest.raises(me.ModelEditError):
        me.apply(r["state"], "mesh.rename", "")
    with pytest.raises(me.ModelEditError):
        me.apply(r["state"], "mesh.unknown", "x")


def test_new_model_resets_baseline(tmp_path):
    st = _project(tmp_path)
    me.apply(st, "mesh.resize", "60")
    # 外部重新生成了模型
    p2 = tmp_path / "new.glb"
    m = trimesh.creation.icosphere(subdivisions=2, radius=5.0)
    m.apply_translation([0, 0, 5.0])
    m.export(p2)
    st2 = dict(st)
    st2["glb_path"] = str(p2)
    root, idx = me.ensure_baseline(st2)
    assert idx["active_version"] == "v001" and len(idx["versions"]) == 1
    assert (tmp_path / "proj" / "revisions_prev").is_dir()  # 旧版保留
    assert abs(idx["versions"][0]["metrics"]["extents_mm"][2] - 10.0) < 1.0


def test_texture_op(tmp_path):
    """贴图走 P0-A 的正面投影 + UV 烘焙（xatlas）。"""
    from PIL import Image
    st = _project(tmp_path)
    ref = tmp_path / "ref.png"
    Image.new("RGB", (256, 256), (220, 50, 50)).save(ref)
    r = me.apply(st, "mesh.set_texture", "", tex_path=str(ref))
    st = r["state"]
    t = r["version"]["metrics"]["texture"]
    assert t.get("applied") is True
    assert r["active"] == "v002"
    assert (Path(st["glb_path"])).stat().st_size > 1000
    with pytest.raises(me.ModelEditError):
        me.apply(st, "mesh.set_texture", "", tex_path=None)


def test_handler_apply_and_undo(tmp_path, monkeypatch):
    import app as app_mod
    st = _project(tmp_path)
    monkeypatch.setattr(app_mod, "_update_ui_with_note", lambda s, note, **kw: tuple("" for _ in range(14)))
    monkeypatch.setattr(app_mod.pm, "save_project", lambda s: None)
    monkeypatch.setattr(app_mod, "_me_register_asset", lambda *a, **k: None)
    rows = list(app_mod.on_model_edit_apply("mesh.resize", "60", None, st))
    assert rows and len(rows[-1]) == 18
    final = rows[-1]
    assert "尺寸" in final[-1] and "v002" in final[-1]
    assert final[0]["glb_path"] and "revisions" in final[0]["glb_path"]
    rows2 = list(app_mod.on_model_edit_undo(final[0]))
    assert rows2 and len(rows2[-1]) == 18
    assert "已回退到 v001" in rows2[-1][-1]
    rows3 = list(app_mod.on_model_edit_refresh(final[0]))
    assert len(rows3) == 3
    rows4 = list(app_mod.on_model_edit_rollback("v002", final[0]))
    assert rows4 and "已回退到 v002" in rows4[-1][-1]
    # 并排对比：v001 vs 当前 v002
    cmp = me.compare(final[0], "v001")
    assert Path(cmp["glb_a"]).is_file() and Path(cmp["glb_b"]).is_file()
    assert "并排对比" in cmp["text"] and "面数" in cmp["text"]
    assert str(final[0].get("glb_path", "")).endswith("model.glb")
    with pytest.raises(me.ModelEditError):
        me.compare(final[0], "v002")
    out = app_mod.on_model_edit_compare("v001", final[0])
    assert len(out) == 3 and Path(out[0]).is_file() and "并排对比" in out[2]
