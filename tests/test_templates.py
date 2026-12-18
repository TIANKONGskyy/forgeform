# -*- coding: utf-8 -*-
"""P0-3 模板 / 一键同款：注册表、默认提示词、透明贴纸（PIL 描边）单测。"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from backend import image_workshop as iw
from backend import templates as tpls


def test_five_templates_registry():
    items = tpls.list_templates()
    assert len(items) == 6
    ids = [t["id"] for t in items]
    assert ids == ["figure", "cutout_bg", "sticker", "sticker_pack", "product", "ornament"]
    assert len(tpls.choices()) == 6
    for tid in ids:
        t = tpls.get(tid)
        assert t["name"] and t["desc"] and t["engine"] and t["eta"]
        assert tpls.markdown(tid)
    # 允许传显示名
    assert tpls.get("🧍 手办化")["id"] == "figure"
    assert tpls.default_prompt("product").startswith("产品摄影")
    assert tpls.default_prompt("cutout_bg") == ""
    assert "收到" in tpls.default_prompt("sticker_pack") and "，好的" in tpls.default_prompt("sticker_pack")
    assert "表情包" in tpls.markdown("sticker_pack")
    assert tpls.default_params("cutout_bg")["bg_color"] == "#f2ede2"
    assert tpls.default_params("sticker_pack")["border"] == 14
    j = tpls.to_json("product")
    assert '"engine": "image"' in j and '"candidates": 3' in j
    try:
        tpls.get("不存在")
        raise AssertionError("应抛 KeyError")
    except KeyError:
        pass


def test_pick_returns_prompt_and_markdown():
    from app import on_template_pick
    prompt, md, js = on_template_pick("sticker")
    assert prompt == ""
    assert "透明贴纸" in md and "4–8" in md
    assert '"border": 14' in js
    prompt2, md2, js2 = on_template_pick("ornament")
    assert "摆件" in prompt2 and "2–5 分钟" in md2
    assert '"quality": "高质量"' in js2


def test_make_sticker_transparent_with_white_border(tmp_path, monkeypatch):
    """用假 cutout 生成一个红圆 RGBA，验证白描边 + 透明底 + 裁切。"""
    src = tmp_path / "src.png"
    Image.new("RGB", (80, 80), "white").save(src)

    def fake_cutout(image, out_path, **kw):
        im = Image.new("RGBA", (80, 80), (0, 0, 0, 0))
        ImageDraw.Draw(im).ellipse((20, 20, 60, 60), fill=(220, 30, 30, 255))
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        im.save(out_path)
        return {"elapsed": 0.01, "alpha_coverage": 0.2}

    monkeypatch.setattr(iw, "cutout", fake_cutout)
    out = tmp_path / "sticker.png"
    r = iw.make_sticker(src, out, border=6)
    assert out.is_file() and r["border_px"] == 6
    im = Image.open(out).convert("RGBA")
    arr = np.asarray(im)
    # 裁到 alpha 包围盒：原圆 40px + 两侧描边 6px + 2px 边距 ≈ 56px
    assert im.width >= 54 and im.height >= 54
    assert r["elapsed"] >= 0
    # 四角透明；中间红；描边带存在白色/近白像素
    assert arr[0, 0, 3] == 0 and arr[-1, -1, 3] == 0
    cy, cx = im.height // 2, im.width // 2
    assert arr[cy, cx, 3] > 200 and arr[cy, cx, 0] > 180  # 中心红
    alpha = arr[..., 3]
    white = (arr[..., 0] > 235) & (arr[..., 1] > 235) & (arr[..., 2] > 235) & (alpha > 100)
    assert white.sum() > 100
    # 描边比原 alpha 更宽（非透明像素数大于原圆）
    assert int((alpha > 8).sum()) > int(np.pi * 20 * 20)


def _fake_state(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir(parents=True, exist_ok=True)
    return {"path": str(proj), "folder": proj.name, "conversation": [], "phase": "confirm"}


def test_template_fast_handlers_cutout_and_sticker(tmp_path, monkeypatch):
    import app as app_mod
    from backend import asset_ops

    proj = _fake_state(tmp_path)
    src = tmp_path / "src.png"
    Image.new("RGB", (64, 64), "white").save(src)
    monkeypatch.setattr(app_mod, "_update_ui_with_note", lambda st, note, **kw: tuple("" for _ in range(14)))
    monkeypatch.setattr(app_mod, "_select_prepared_reference", lambda st, src_path: str(src_path))
    monkeypatch.setattr(asset_ops, "register_image", lambda *a, **k: {})

    def fake_cutout(image, out_path, **kw):
        im = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        ImageDraw.Draw(im).ellipse((12, 12, 52, 52), fill=(200, 40, 40, 255))
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        im.save(out_path)
        return {"elapsed": 0.01}

    monkeypatch.setattr(iw, "cutout", fake_cutout)
    rows = list(app_mod.on_template_run("cutout_bg", str(src), "", proj))
    assert rows and len(rows[-1]) == 16
    assert "抠图换背景完成" in rows[-1][-1]
    cdir = Path(proj["path"]) / "candidates"
    assert list(cdir.glob("tpl_cutout_bg_*.png"))
    rows2 = list(app_mod.on_template_run("sticker", str(src), "", proj))
    assert rows2 and len(rows2[-1]) == 16
    assert "透明贴纸" in rows2[-1][-1] and "白描边" in rows2[-1][-1]
    assert list(cdir.glob("tpl_sticker_*.png"))
    # 模板 JSON 参数：换背景色 #123456
    rows3 = list(app_mod.on_template_run("cutout_bg", str(src), "", proj,
                                         json_text='{"params": {"bg_color": "#123456"}}'))
    assert rows3 and "抠图换背景完成" in rows3[-1][-1]
    newest = sorted(cdir.glob("tpl_cutout_bg_*.png"), key=lambda p: p.stat().st_mtime)[-1]
    assert Image.open(newest).convert("RGB").getpixel((2, 2)) == (0x12, 0x34, 0x56)
    # 模板 JSON 参数：描边 20px
    rows4 = list(app_mod.on_template_run("sticker", str(src), "", proj,
                                         json_text='{"params": {"border": 20}}'))
    assert rows4 and "白描边 20px" in rows4[-1][-1]


def test_template_image3d_orchestration(tmp_path, monkeypatch):
    """出图 → 自动选第一张 → 3D；不跑真模型，验证编排与自动选中。"""
    import app as app_mod

    proj = _fake_state(tmp_path)
    c1 = tmp_path / "c1.png"
    c2 = tmp_path / "c2.png"
    Image.new("RGB", (32, 32), "red").save(c1)
    Image.new("RGB", (32, 32), "blue").save(c2)
    glb = tmp_path / "model.glb"
    glb.write_bytes(b"glTF-test")
    calls = {}
    monkeypatch.setattr(app_mod, "_update_ui_with_note", lambda st, note, **kw: tuple("" for _ in range(14)))

    def fake_image(st, progress=None):
        calls["image"] = True
        st["candidates"] = [str(c1), str(c2)]
        st["selected"] = ""
        st["phase"] = "selecting"
        yield (st, *("" for _ in range(14)))

    def fake_model(st, progress=None):
        calls["model"] = True
        calls["selected"] = st.get("selected")
        st["glb_path"] = str(glb)
        st["phase"] = "3d"
        yield (st, *("" for _ in range(14)))

    monkeypatch.setattr(app_mod, "on_btn_image_only", fake_image)
    monkeypatch.setattr(app_mod, "on_btn_model", fake_model)
    rows = list(app_mod.on_template_run("ornament", None, "", proj,
                                        json_text='{"params": {"candidates": 4, "quality": "标准"}}'))
    assert rows and len(rows[-1]) == 16
    assert calls.get("image") and calls.get("model")
    assert calls["selected"] == str(c1)  # 自动选第一张
    assert "3D 摆件完成" in rows[-1][-1]
    final_state = rows[-1][0]
    assert final_state["preview_candidates"] == 4
    assert (final_state.get("auto_params") or {}).get("quality_3d") == "标准"


def test_template_figure3d_orchestration(tmp_path, monkeypatch):
    import app as app_mod

    proj = _fake_state(tmp_path)
    src = tmp_path / "ref.png"
    Image.new("RGB", (32, 32), "green").save(src)
    glb = tmp_path / "fig.glb"
    glb.write_bytes(b"glTF-test")
    called = {}
    monkeypatch.setattr(app_mod, "_update_ui_with_note", lambda st, note, **kw: tuple("" for _ in range(14)))
    monkeypatch.setattr(app_mod, "_select_prepared_reference", lambda st, s: str(s))

    def fake_model(st, progress=None):
        called["model"] = True
        st["glb_path"] = str(glb)
        yield (st, *("" for _ in range(14)))

    monkeypatch.setattr(app_mod, "on_btn_model", fake_model)
    rows = list(app_mod.on_template_run("figure", str(src), "", proj))
    assert rows and len(rows[-1]) == 16
    assert called.get("model") and "手办化完成" in rows[-1][-1]
