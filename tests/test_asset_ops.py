# -*- coding: utf-8 -*-
import json
import pathlib

import pytest


def _mk(tmp_path, monkeypatch):
    from backend import assets as A
    from backend import asset_ops as O

    root = tmp_path
    (root / "config.json").write_text(json.dumps({"paths": {}, "models": {}}), encoding="utf-8")
    monkeypatch.setattr(A, "ASSETS", root / "assets")
    monkeypatch.setattr(A, "INDEX", root / "assets" / "index.json")
    (root / "assets").mkdir(parents=True)
    monkeypatch.setattr(O, "ROOT", root)
    return A, O, root


def test_describe_and_delete(tmp_path, monkeypatch):
    A, O, root = _mk(tmp_path, monkeypatch)
    f = root / "m.glb"
    f.write_bytes(b"x" * 2048)
    row = A.register(f, "mesh", title="杯子", metrics={"faces": 1000, "watertight": True})
    d = O.describe(row["id"])
    assert d["ok"] and "面" in d["summary"] and d["title"] == "杯子"
    stored = A.absolute(row)          # 资产库里那份副本
    assert stored.exists()
    ok, msg = O.delete(row["id"])
    assert ok
    assert A.get(row["id"]) is None
    assert not stored.exists()        # 库里的副本被删
    assert f.exists()                 # 用户原始文件不动（只删库）


def test_delete_missing_is_friendly(tmp_path, monkeypatch):
    A, O, root = _mk(tmp_path, monkeypatch)
    ok, msg = O.delete("不存在")
    assert not ok and "不存在" in msg


def test_reference_rejects_non_mesh(tmp_path, monkeypatch):
    A, O, root = _mk(tmp_path, monkeypatch)
    ok, msg = O.reference("x")
    assert not ok


def test_revise_requires_instruction(tmp_path, monkeypatch):
    A, O, root = _mk(tmp_path, monkeypatch)
    f = root / "m.glb"
    f.write_bytes(b"x")
    row = A.register(f, "mesh", title="杯子")
    ok, msg = O.revise(row["id"], "   ")
    assert not ok and "改什么" in msg


def test_register_does_not_evict_existing_work_at_quota(tmp_path, monkeypatch):
    A, _, root = _mk(tmp_path, monkeypatch)
    monkeypatch.setattr(A, "MAX_BYTES", 1)
    first = root / "first.glb"
    second = root / "second.glb"
    first.write_bytes(b"first")
    second.write_bytes(b"second")
    row = A.register(first, "mesh")
    A.register(second, "mesh")
    assert A.get(row["id"]) is not None
    assert A.absolute(row).is_file()


def test_remove_refuses_path_outside_asset_library(tmp_path, monkeypatch):
    A, _, root = _mk(tmp_path, monkeypatch)
    outside = root / "original.glb"
    outside.write_bytes(b"original")
    A._write_index([{"id": "bad", "file": str(outside)}])
    with pytest.raises(ValueError, match="资产库"):
        A.remove("bad")
    assert outside.is_file() and A.get("bad") is not None


def test_lock_timeout_does_not_allow_unlocked_write(tmp_path, monkeypatch):
    A, _, root = _mk(tmp_path, monkeypatch)
    lock = root / "assets" / "held.lock"
    lock.write_text("held", encoding="utf-8")
    with pytest.raises(TimeoutError):
        with A._Lock(lock, timeout=0.01):
            pytest.fail("must not enter without acquiring lock")


def test_motion_glb_can_be_referenced_but_blend_cannot(tmp_path, monkeypatch):
    A, O, root = _mk(tmp_path, monkeypatch)
    glb, blend = root / "motion.glb", root / "motion.blend"
    glb.write_bytes(b"animated glb")
    blend.write_bytes(b"blender project")
    glb_row = A.register(glb, "motion")
    blend_row = A.register(blend, "motion")
    assert O.reference(glb_row["id"])[0]
    assert not O.reference(blend_row["id"])[0]
