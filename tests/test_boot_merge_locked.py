"""Upgrade merge tolerates a locked, unchanged file (v5.21.2)."""
from __future__ import annotations

import shutil

from boot import ff_boot


def test_merge_skips_locked_same_size_file(tmp_path, monkeypatch):
    root = tmp_path / "pkg"
    dest = tmp_path / "dest"
    root.mkdir()
    dest.mkdir()
    (root / "app.py").write_text("new", encoding="utf-8")
    (root / "motion_pack.py").write_text("same", encoding="utf-8")
    (dest / "motion_pack.py").write_text("old!", encoding="utf-8")  # 同样 4 字节

    original = shutil.copy2

    def copy2(src, dst, *a, **k):
        if str(dst).endswith("motion_pack.py"):
            raise PermissionError(13, "locked")
        return original(src, dst, *a, **k)

    monkeypatch.setattr(shutil, "copy2", copy2)
    assert ff_boot._merge_into(root, dest) == dest
    assert (dest / "app.py").read_text(encoding="utf-8") == "new"
    assert (dest / "motion_pack.py").read_text(encoding="utf-8") == "old!"  # 保留被锁旧文件
    assert not root.exists()
