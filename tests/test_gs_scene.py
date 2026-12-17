"""Scene-mode 3DGS: COLMAP parser, validation, and wiring."""
from __future__ import annotations

import io
from pathlib import Path

import cv2
import numpy as np
import pytest

from backend import gs_scene, gs_tools
from backend.gs_jobs import GaussianJobs


def _make_model(root: Path, n=10):
    (root / "model_txt").mkdir(parents=True)
    (root / "samples").mkdir()
    (root / "model_txt" / "cameras.txt").write_text(
        "# Camera list\n1 SIMPLE_RADIAL 64 48 60 32 24 0.0\n", encoding="utf-8")
    rows = []
    for i in range(n):
        name = f"f_{i+1:03d}.jpg"
        img = np.full((48, 64, 3), 80 + i * 5, np.uint8)
        cv2.imwrite(str(root / "samples" / name), img)
        # identity rotation, camera back 2m; points at z=2 → scale 0.5
        rows.append(f"{i+1} 1 0 0 0 0 0 2 1 {name}")
        rows.append("1.0 2.0 1")
    (root / "model_txt" / "images.txt").write_text(
        "# Image list\n" + "\n".join(rows) + "\n", encoding="utf-8")
    pts = []
    for j in range(60):
        pts.append(f"{j+1} {j % 5 - 2}.0 {j // 5 - 2}.0 2.0 128 128 128 0.5 1 0")
    (root / "model_txt" / "points3D.txt").write_text(
        "# 3D points\n" + "\n".join(pts) + "\n", encoding="utf-8")
    return root / "samples"


def test_parse_colmap_model(tmp_path):
    images = _make_model(tmp_path)
    K, P, frames, X, ref, error, npoints = gs_scene.parse_model(tmp_path, images)
    assert len(P) == 10 and len(frames) == 10 and ref == 5
    assert npoints == 60 and abs(error - 0.5) < 1e-6
    assert K[0, 0] == 60 and K[0, 2] == 32 and K[1, 2] == 24
    # Camera translation and points are scaled by 1/median reference depth → depth ≈ 1.
    assert abs(P[0, 2, 3] - 0.5) < 1e-6
    z = X @ P[ref, :, :3].T + P[ref, :, 3]
    assert abs(float(np.median(z[:, 2])) - 1.0) < 0.05
    assert frames.shape == (10, 48, 64, 3)
    assert P[0, :3, :3].shape == (3, 3)


def test_ensure_colmap_honours_env(tmp_path, monkeypatch):
    exe = tmp_path / "colmap.exe"
    exe.write_bytes(b"stub")
    monkeypatch.setenv("FF_COLMAP", str(exe))
    assert gs_scene.ensure_colmap() == exe


def test_scene_mode_wiring():
    root = Path(__file__).resolve().parents[1]
    html = (root / "ui/perform/gaussian.html").read_text(encoding="utf-8")
    js = (root / "ui/perform/gaussian.js").read_text(encoding="utf-8")
    jobs = (root / "backend/gs_jobs.py").read_text(encoding="utf-8")
    studio = (root / "backend/studio.py").read_text(encoding="utf-8")
    agent = (root / "backend/agent.py").read_text(encoding="utf-8")
    assert 'id="mode"' in html and 'value="scene"' in html
    assert "X-Mode" in js and "applyMode" in js
    assert "backend.gs_scene" in jobs and "mode" in jobs
    assert "X-Mode" in studio
    assert "场景" in agent and '"mode": mode' in agent
    assert (root / "docs/SCENE-3DGS-RESEARCH.md").is_file()


def test_scene_tool_forwards_mode(tmp_path, monkeypatch):
    clip = tmp_path / "room.mp4"
    clip.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"0" * 100)
    monkeypatch.setattr(gs_tools, "ROOT", tmp_path)
    captured = {}

    class FakeJobs:
        def start(self, stream, count, start, duration, quality, mode="object"):
            captured.update(duration=duration, quality=quality, mode=mode)
            return {"id": "20261217180000-abcdef1234", "state": "running"}

    monkeypatch.setattr(gs_tools, "_jobs", lambda: FakeJobs())
    from backend import local_tools
    monkeypatch.setattr(local_tools, "READ_ROOTS", [tmp_path])
    r = gs_tools.dispatch("gaussian_rebuild", {"path": str(clip), "mode": "scene", "quality": "fine"})
    assert r["ok"] and "场景" in r["summary"]
    assert captured == {"duration": 20, "quality": "fine", "mode": "scene"}
    assert not gs_tools.dispatch("gaussian_rebuild", {"path": str(clip), "mode": "scene", "duration": 4})["ok"]


def test_scene_job_validation(tmp_path):
    jobs = GaussianJobs(tmp_path)
    with pytest.raises(ValueError, match="8 到 60"):
        jobs.start(io.BytesIO(b"x"), 1, 0, 4, "fast", "scene")
    with pytest.raises(ValueError, match="模式"):
        jobs.start(io.BytesIO(b"x"), 1, 0, 20, "fast", "bogus")
    with pytest.raises(ValueError, match="1 到 12"):
        jobs.start(io.BytesIO(b"x"), 1, 0, 20, "fast", "object")
