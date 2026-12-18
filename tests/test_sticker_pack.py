# -*- coding: utf-8 -*-
"""P1 表情包套图：文字解析、PNG/GIF/ZIP 生成、对话入口。"""
from __future__ import annotations

import zipfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from backend import image_workshop as iw
from backend import sticker_pack as sp


def _fake_sticker(image, out_path, **kw):
    im = Image.new("RGBA", (160, 160), (0, 0, 0, 0))
    ImageDraw.Draw(im).ellipse((18, 18, 142, 142), fill=(230, 80, 70, 255))
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    im.save(out_path)
    return {"elapsed": 0.02, "cutout_elapsed": 0.02, "alpha_coverage": 0.6}


def test_parse_captions():
    assert sp.parse_captions("") == sp.DEFAULT_CAPTIONS
    assert sp.parse_captions(None) == sp.DEFAULT_CAPTIONS
    assert sp.parse_captions("收到，好的、谢谢") == ["收到", "好的", "谢谢"]
    assert sp.parse_captions("收到,好的,收到") == ["收到", "好的"]
    assert len(sp.parse_captions("a,b,c,d,e,f,g,h,i,j")) == 8
    assert sp.parse_captions("，") == sp.DEFAULT_CAPTIONS


def test_make_pack_png_gif_zip(tmp_path, monkeypatch):
    monkeypatch.setattr(iw, "make_sticker", _fake_sticker)
    out = tmp_path / "pack"
    r = sp.make_pack(tmp_path / "src.png", out, captions="收到，好的，震惊", title="测试")
    assert r["count"] == 3 and r["captions"] == ["收到", "好的", "震惊"]
    assert len(r["pngs"]) == 3 and len(r["gifs"]) == 3
    assert Path(r["sheet"]).is_file() and Path(r["white_preview"]).is_file()
    assert Path(r["zip"]).is_file()
    with zipfile.ZipFile(r["zip"]) as zf:
        names = zf.namelist()
        assert "sheet.png" in names and "README.txt" in names
        assert sum(1 for n in names if n.endswith(".png")) >= 4
        assert sum(1 for n in names if n.endswith(".gif")) == 3
    # PNG 512×512 透明底 + 文字
    p = Image.open(r["pngs"][0]).convert("RGBA")
    assert p.size == (512, 512)
    arr = np.asarray(p)
    assert arr[0, 0, 3] == 0 and arr[-1, -1, 3] == 0
    assert (arr[..., 3] > 200).sum() > 5000
    # GIF 多帧
    g = Image.open(r["gifs"][0])
    assert getattr(g, "n_frames", 1) > 1
    assert g.size == (512, 512)


def test_make_pack_default_and_no_gif(tmp_path, monkeypatch):
    monkeypatch.setattr(iw, "make_sticker", _fake_sticker)
    r = sp.make_pack(tmp_path / "src.png", tmp_path / "p2", captions=None, make_gif=False)
    assert r["count"] == 6 and r["gifs"] == []
    assert len(r["pngs"]) == 6


def test_sticker_pack_chat_handler(tmp_path, monkeypatch):
    import app as app_mod
    from backend import asset_ops
    from backend import assets as asset_store
    proj = tmp_path / "proj"
    proj.mkdir()
    state = {"path": str(proj), "folder": "proj", "conversation": [], "phase": "selecting"}
    src = tmp_path / "src.png"
    Image.new("RGB", (32, 32), "red").save(src)
    made = {}

    def fake_pack(image, outdir, captions=None, **kw):
        d = Path(outdir)
        d.mkdir(parents=True, exist_ok=True)
        sheet = d / "sheet.png"
        Image.new("RGB", (64, 64), "white").save(sheet)
        white = d / "preview_white.png"
        Image.new("RGB", (64, 64), "white").save(white)
        z = d / "stickers.zip"
        z.write_bytes(b"PK")
        made["zip"] = str(z)
        return {"dir": str(d), "zip": str(z), "sheet": str(sheet), "white_preview": str(white),
                "pngs": [], "gifs": [], "captions": ["收到", "好的"], "count": 2,
                "elapsed": 1.2, "cutout_elapsed": 0.1}

    monkeypatch.setattr(sp, "make_pack", fake_pack)
    def fake_prepare(st, src_path):
        st["selected"] = str(src_path)
        st["ref_upload"] = str(src_path)
        return str(src_path)

    monkeypatch.setattr(app_mod, "_select_prepared_reference", fake_prepare)
    monkeypatch.setattr(asset_ops, "register_image", lambda *a, **k: {})
    monkeypatch.setattr(asset_store, "register", lambda *a, **k: {"id": "stk1"})
    monkeypatch.setattr(app_mod.pm, "save_project", lambda s: None)
    monkeypatch.setattr(app_mod, "_update_ui_with_note", lambda s, note, **kw: tuple("" for _ in range(14)))
    msgs = []
    monkeypatch.setattr(app_mod.conv, "_append_conversation",
                        lambda state, role, content, ai_reply="", images=None, **kw: msgs.append((role, ai_reply)))
    rows = list(app_mod._run_sticker_pack_chat({"action": "sticker_pack", "input": str(src), "params": {}}, state))
    assert rows and len(rows[-1]) == 16
    assert rows[-1][1]["selected"] and "preview_white" in rows[-1][1]["selected"]
    assert any("表情包套图完成" in (x[1] or "") and "ZIP" in (x[1] or "") for x in msgs)
    assert Path(made["zip"]).is_file()
