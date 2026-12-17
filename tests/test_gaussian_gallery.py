"""作品库 includes video→3D Gaussian results."""
from __future__ import annotations

import json

from backend import gallery


def test_gallery_shows_gaussian_cards(tmp_path, monkeypatch):
    out = tmp_path / "outputs" / "gaussian" / "20261217173229-0bcf4be83d"
    out.mkdir(parents=True)
    (out / "preview.jpg").write_bytes(b"jpg")
    (out / "reference.jpg").write_bytes(b"ref")
    (out / "scene.ply").write_bytes(b"ply")
    (out / "scene.splat").write_bytes(b"splat")
    (out / "report.json").write_text(json.dumps({
        "points": 221536, "psnr": 29.73, "quality": "fine", "frames": 13,
    }), encoding="utf-8")
    monkeypatch.setattr(gallery, "GAUSSIAN_OUT", tmp_path / "outputs" / "gaussian")
    rows = gallery._gaussian_cards(6)
    assert len(rows) == 1
    card = rows[0]
    assert "视频转 3D 高斯" in card and "221,536" in card and "29.73" in card
    assert "preview.jpg" in card and "scene.ply" in card and "reference.jpg" in card
    assert "http://127.0.0.1:7861/#gaussian?id=20261217173229-0bcf4be83d" in card
    html = gallery.gallery_html()
    assert "ff-g-gaussian" in html and "3D 高斯" in html


def test_assets_view_auto_refreshes_gallery():
    """New Gaussian cards appear without a manual 刷新 click in Studio assets."""
    from pathlib import Path
    app = (Path(__file__).resolve().parents[1] / "app.py").read_text(encoding="utf-8")
    assert "assetView" in app and "refresh.click()" in app and "textContent.trim() === '刷新'" in app
