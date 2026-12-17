"""Motion pack lazy download (MediaPipe 素材按需)."""
from __future__ import annotations

import hashlib
import io
import json
import sys
import zipfile
from pathlib import Path

import pytest

from backend import motion_pack


def _pack() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for f in motion_pack.FILES:
            z.writestr(f, b"x" * 10)
    return buf.getvalue()


def test_status_and_ensure_downloads(tmp_path, monkeypatch):
    data = _pack()
    sha = hashlib.sha256(data).hexdigest()
    (tmp_path / "VERSION").write_text("5.19.0", encoding="utf-8")
    assert motion_pack.status(tmp_path)["present"] is False

    class FakeResp:
        status_code = 200

        def json(self):
            return {"motion_pack": {"url": "https://site.test/motion.zip", "sha256": sha, "bytes": len(data)}}

    fake = type("FB", (), {})()
    fake._req = lambda *a, **k: FakeResp()
    fake._head = lambda url: (len(data), True)
    fake._download = lambda url, dest, size, ranges, conns=1: Path(dest).write_bytes(data)
    fake._sha256 = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
    monkeypatch.setitem(sys.modules, "ff_boot", fake)
    r = motion_pack.ensure(tmp_path)
    assert r["ok"] and r["downloaded"]
    st = motion_pack.status(tmp_path)
    assert st["present"] and not st["missing"]
    assert (tmp_path / "ui/perform/mp/hand_landmarker.task").is_file()
    assert (tmp_path / "ui/perform/mp/wasm/vision_wasm_internal.wasm").is_file()
    # 第二次不再下载
    r2 = motion_pack.ensure(tmp_path)
    assert r2["ok"] and not r2["downloaded"]


def test_ensure_rejects_bad_sha(tmp_path, monkeypatch):
    data = _pack()
    (tmp_path / "VERSION").write_text("5.19.0", encoding="utf-8")

    class FakeResp:
        status_code = 200

        def json(self):
            return {"motion_pack": {"url": "https://site.test/motion.zip", "sha256": "0" * 64, "bytes": len(data)}}

    fake = type("FB", (), {})()
    fake._req = lambda *a, **k: FakeResp()
    fake._head = lambda url: (len(data), True)
    fake._download = lambda url, dest, size, ranges, conns=1: Path(dest).write_bytes(data)
    fake._sha256 = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
    monkeypatch.setitem(sys.modules, "ff_boot", fake)
    with pytest.raises(ValueError, match="下载失败"):
        motion_pack.ensure(tmp_path)
    assert not motion_pack.status(tmp_path)["present"]


def test_motion_lazy_wiring():
    root = Path(__file__).resolve().parents[1]
    studio = (root / "backend/studio.py").read_text(encoding="utf-8")
    stage = (root / "ui/perform/stage.js").read_text(encoding="utf-8")
    boot = (root / "boot/ff_boot.py").read_text(encoding="utf-8")
    assert "/api/motion/status" in studio and "/api/motion/ensure" in studio
    assert "/api/motion/status" in stage and "/api/motion/ensure" in stage and "STUDIO_TOKEN" in stage
    assert "_install_fast" in boot and "forgeform-{tag}.zip" in boot
