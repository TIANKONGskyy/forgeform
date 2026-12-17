"""One-click package speed: slim zip fast path, mirror choice, SHA/CRC checks."""
from __future__ import annotations

import hashlib
import io
import zipfile
from pathlib import Path

from boot import ff_boot


def _make_zip(root_name: str = "forgeform-v1") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"{root_name}/VERSION", "1")
        z.writestr(f"{root_name}/app.py", "print('ok')\n")
    return buf.getvalue()


def test_fast_install_uses_manifest_sha_group_and_zip(tmp_path, monkeypatch):
    data = _make_zip()
    sha = hashlib.sha256(data).hexdigest()
    site = "https://site.test/forgeform-v1.zip"
    gh = "https://github.test/forgeform-v1.zip"
    monkeypatch.setattr(ff_boot, "mirror_urls", lambda path: [site, gh])
    monkeypatch.setattr(ff_boot, "_head_many", lambda urls: [(site, len(data), True), (gh, len(data) - 5, True)])
    monkeypatch.setattr(ff_boot, "_manifest_asset", lambda name: {"bytes": len(data), "sha256": sha})
    monkeypatch.setattr(ff_boot, "_rank_sources", lambda cands: [(9.0, cands[0][0], cands[0][1], True)])
    calls = []

    def download(url, dest, size, ranges, conns=1):
        calls.append((url, conns))
        assert conns == 1  # multi-conn stalls on these mirrors; zip is small
        Path(dest).write_bytes(data)

    monkeypatch.setattr(ff_boot, "_download", download)
    root = ff_boot._install_fast("v1", tmp_path)
    assert root == tmp_path
    assert (tmp_path / "app.py").read_text() == "print('ok')\n"
    assert (tmp_path / "VERSION").read_text() == "1"
    assert calls == [(site, 1)]


def test_fast_install_falls_back_to_next_mirror(tmp_path, monkeypatch):
    data = _make_zip()
    site = "https://site.test/forgeform-v1.zip"
    gitee = "https://gitee.test/forgeform-v1.zip"
    monkeypatch.setattr(ff_boot, "mirror_urls", lambda path: [site, gitee])
    monkeypatch.setattr(ff_boot, "_head_many", lambda urls: [(site, len(data), True), (gitee, len(data), True)])
    monkeypatch.setattr(ff_boot, "_manifest_asset", lambda name: {})
    monkeypatch.setattr(ff_boot, "_rank_sources", lambda cands: [
        (9.0, cands[0][0], cands[0][1], True), (2.0, cands[1][0], cands[1][1], True)])
    calls = []

    def download(url, dest, size, ranges, conns=1):
        calls.append(url)
        if url == site:
            raise RuntimeError("stall")
        Path(dest).write_bytes(data)

    monkeypatch.setattr(ff_boot, "_download", download)
    root = ff_boot._install_fast("v1", tmp_path)
    assert root == tmp_path
    assert calls == [site, gitee]


def test_zip_crc_and_bad_package_rejected(tmp_path):
    good = tmp_path / "good.zip"
    good.write_bytes(_make_zip())
    assert ff_boot._zip_ok(good)
    bad = tmp_path / "bad.zip"
    raw = bytearray(good.read_bytes())
    raw[len(raw) // 2] ^= 0xFF
    bad.write_bytes(bytes(raw))
    assert not ff_boot._zip_ok(bad)
    assert not ff_boot._zip_ok(tmp_path / "missing.zip")


def test_install_prefers_fast_path_before_streaming(tmp_path, monkeypatch):
    dest = tmp_path / "ff"
    root = dest
    root.mkdir()
    (root / "app.py").write_text("ok", encoding="utf-8")
    monkeypatch.setattr(ff_boot, "normalize_dest", lambda p: p)
    monkeypatch.setattr(ff_boot, "_install_fast", lambda tag, d: root)
    monkeypatch.setattr(ff_boot, "_stream_tar", lambda *a: (_ for _ in ()).throw(AssertionError("stream should not run")))
    assert ff_boot.install("v1", dest) == 0
