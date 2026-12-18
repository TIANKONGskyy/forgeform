# -*- coding: utf-8 -*-
"""P0-4 余下：改模 / 抠图 / 换背景进对话与一键入口。"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
import trimesh
from PIL import Image, ImageDraw

from backend import capability_router as router
from backend import image_workshop as iw
from ui import handlers_capability as hc


def _project(tmp_path: Path) -> tuple[dict, str]:
    p = tmp_path / "proj"
    p.mkdir(parents=True, exist_ok=True)
    m = trimesh.creation.icosphere(subdivisions=3, radius=10.0)
    m.apply_translation([0, 0, 10.0])
    glb = p / "model.glb"
    stl = p / "model.stl"
    m.export(glb)
    m.export(stl)
    ref = p / "ref.png"
    Image.new("RGB", (160, 160), (120, 140, 160)).save(ref)
    return ({"path": str(p), "folder": "proj", "glb_path": str(glb), "stl_path": str(stl),
             "ref_upload": str(ref), "selected": str(ref), "conversation": [], "phase": "stl"}, str(ref))


def test_route_model_edit_ops(tmp_path):
    st, _ref = _project(tmp_path)
    r = router.route("把高度改成 60 毫米", st)
    assert r and r["action"] == "model_edit"
    assert r["params"]["ops"][0]["op"] == "mesh.resize"
    assert r["params"]["ops"][0]["params"]["height_mm"] == 60
    assert "高度" in r["note"] and "；" not in r["note"]  # 描述别被逐字 join
    r = router.route("切掉底座", st)
    assert r and r["action"] == "model_edit" and r["params"]["ops"][0]["op"] == "mesh.trim_base"
    r = router.route("减面到 2 万", st)
    assert r and r["params"]["ops"][0]["op"] == "mesh.decimate"
    assert r["params"]["ops"][0]["params"]["target_faces"] == 20000
    r = router.route("改成红色，哑光", st)
    assert r and r["params"]["ops"][0]["op"] == "mesh.set_material"
    r = router.route("改名为夜灯", st)
    assert r and r["params"]["ops"][0]["op"] == "mesh.rename"
    # 没有模型 → 不路由
    assert router.route("把高度改成 60 毫米", {}) is None


def test_route_image_edit(tmp_path):
    st, _ref = _project(tmp_path)
    r = router.route("把当前参考图抠图", st)
    assert r and r["action"] == "image_edit" and r["params"]["mode"] == "cutout"
    r = router.route("给当前参考图换蓝色背景", st)
    assert r and r["action"] == "image_edit" and r["params"]["mode"] == "bg"
    assert r["params"]["bg_color"] == "#2f6fd9"
    r = router.route("换个背景 #1f6f78", st)
    assert r and r["params"]["bg_color"] == "#1f6f78"
    r = router.route("把当前参考图高清放大", st)
    assert r and r["action"] == "image_edit" and r["params"]["mode"] == "upscale"
    assert r["params"]["max_side"] == 2048
    r = router.route("把当前参考图放大到 2K", st)
    assert r and r["params"]["mode"] == "upscale" and r["params"]["max_side"] == 2048
    r = router.route("把当前参考图放大到 4K", st)
    assert r and r["params"]["max_side"] == 4096
    r = router.route("把当前参考图做成一套表情包", st)
    assert r and r["action"] == "sticker_pack" and r["input"] == _ref
    # 几何放大仍是改模
    r = router.route("把模型放大 1.2 倍", st)
    assert r and r["action"] == "model_edit" and r["params"]["ops"][0]["op"] == "mesh.resize"
    assert router.route("把当前参考图抠图", {}) is None
    # 旧路由不被抢
    assert router.route("给当前模型生成贴图", st)["action"] == "paint"
    assert router.route("上个色", st)["action"] == "paint"


def test_router_does_not_hijack_existing(tmp_path):
    st, _ = _project(tmp_path)
    assert router.route("给它绑骨骼", st)["action"] == "rig"
    assert router.route("做一个会走路的机器人", st) is None
    assert router.route("设计一个杯子", st) is None
    assert router.route("今天天气不错", st) is None


def test_handler_model_edit_run(tmp_path, monkeypatch):
    st, _ = _project(tmp_path)
    captured = []

    class _Conv:
        @staticmethod
        def _append_conversation(state, role, content, ai_reply="", **kw):
            captured.append((role, content, ai_reply))

    class _D:
        conv = _Conv

        @staticmethod
        def _update_ui(state, ring=None):
            return tuple("" for _ in range(14))

    monkeypatch.setattr(hc.asset_store, "register", lambda *a, **k: {"id": "a1"})
    ops = [{"op": "mesh.resize", "params": {"height_mm": 60}},
           {"op": "mesh.set_material", "params": {"color": "#d93a2f"}}]
    rows = list(hc.run({"action": "model_edit", "input": st["glb_path"], "params": {"ops": ops},
                        "note": "改尺寸 + 材质"}, st, _D))
    assert rows and len(rows[-1]) == 16
    reply = "\n".join(x[2] for x in captured if x[0] == "assistant")
    assert "改模完成" in reply and "2 个操作" in reply and "v003" in reply
    final_state = rows[-1][1]
    assert final_state.get("glb_path") and "revisions" in final_state["glb_path"]
    root = Path(st["path"]) / "revisions"
    assert (root / "versions" / "v002").is_dir() and (root / "versions" / "v003").is_dir()


def test_image_edit_chat_cutout_and_bg(tmp_path, monkeypatch):
    import app as app_mod
    from backend import asset_ops
    st, ref = _project(tmp_path)
    src = tmp_path / "src.png"
    Image.new("RGB", (64, 64), "white").save(src)
    state = {"path": st["path"], "folder": "proj", "conversation": [], "ref_upload": str(src),
             "selected": str(src), "phase": "selecting"}
    preview_dir = tmp_path / "previews"
    preview_dir.mkdir()

    def fake_cutout(image, out_path, **kw):
        im = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        ImageDraw.Draw(im).ellipse((12, 12, 52, 52), fill=(220, 80, 80, 255))
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        im.save(out_path)
        return {"elapsed": 0.02}

    made = {}

    def fake_prepare(state, prep):
        pp = preview_dir / (Path(prep).stem + "_prep.png")
        Image.open(prep).convert("RGB").save(pp)
        state["selected"] = str(pp)
        state["ref_upload"] = str(pp)
        state["candidates"] = [str(pp)]
        return str(pp)

    monkeypatch.setattr(iw, "cutout", fake_cutout)
    monkeypatch.setattr(app_mod, "_select_prepared_reference", fake_prepare)
    monkeypatch.setattr(asset_ops, "register_image", lambda *a, **k: {})
    monkeypatch.setattr(app_mod.pm, "save_project", lambda s: None)
    monkeypatch.setattr(app_mod, "_update_ui_with_note", lambda s, note, **kw: tuple("" for _ in range(14)))

    rows = list(app_mod._run_image_edit_chat({"action": "image_edit", "input": str(src),
                                             "params": {"mode": "cutout"}}, state))
    assert rows and len(rows[-1]) == 16
    assert rows[-1][1]["selected"]
    assert list((Path(st["path"]) / "candidates").glob("chat_cut_*.png"))

    rows2 = list(app_mod._run_image_edit_chat({"action": "image_edit", "input": str(src),
                                              "params": {"mode": "bg", "bg_color": "#2f6fd9"}}, rows[-1][1]))
    assert rows2 and len(rows2[-1]) == 16
    assert list((Path(st["path"]) / "candidates").glob("chat_bg_*.png"))

    def fake_upscale(image, out_path, **kw):
        im = Image.new("RGB", (2048, 2048), (90, 120, 150))
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        im.save(out_path)
        return {"elapsed": 4.2, "source_width": 512, "source_height": 512,
                "width": 2048, "height": 2048, "scale": 4.0}

    monkeypatch.setattr(iw, "upscale", fake_upscale)
    rows_up = list(app_mod._run_image_edit_chat({"action": "image_edit", "input": str(src),
                                               "params": {"mode": "upscale", "max_side": 2048}}, rows2[-1][1]))
    assert rows_up and len(rows_up[-1]) == 16
    assert list((Path(st["path"]) / "candidates").glob("chat_up_*.png"))
    # 无参考图 → 明确失败提示（仍 16 输出）
    rows3 = list(app_mod._run_image_edit_chat({"action": "image_edit", "input": "/nope.png",
                                              "params": {"mode": "cutout"}}, {"path": st["path"], "folder": "proj"}))
    assert rows3 and len(rows3[-1]) == 16
