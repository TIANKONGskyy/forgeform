# -*- coding: utf-8 -*-
"""可复现生成 + 离线批量的测试（2026-12-02）。"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend import reproducible as R  # noqa: E402


@pytest.fixture()
def cfg(monkeypatch, tmp_path):
    def _set(obj):
        (tmp_path / "config.json").write_text(json.dumps(obj), encoding="utf-8")
        monkeypatch.setattr(R, "ROOT", tmp_path)
    return _set


def test_disabled_by_default(cfg):
    cfg({})
    assert R.enabled() is False
    assert R.apply(-1) == -1          # 关掉时保持随机
    assert R.apply(7) == 7            # 显式 seed 不受影响


def test_enabled_uses_fixed_seed(cfg):
    cfg({"reproducible": {"enabled": True, "seed": 42}})
    assert R.enabled() is True
    assert R.seed() == 42
    assert R.apply(-1) == 42
    assert R.apply(0) == 42
    assert R.apply(99) == 99


def test_bad_seed_value_falls_back(cfg):
    cfg({"reproducible": {"enabled": True, "seed": "abc"}})
    assert R.seed() == 42


def test_batch_load_items(tmp_path):
    sys.path.insert(0, str(ROOT / "tools"))
    import batch_generate as BG

    p = tmp_path / "items.json"
    p.write_text(json.dumps(["做一个杯子", {"prompt": "笔筒", "id": "pen"}]), encoding="utf-8")
    items = BG._load_items(p)
    assert [i["id"] for i in items] == ["item01", "pen"]
    assert items[0]["prompt"] == "做一个杯子"

    p2 = tmp_path / "items2.json"
    p2.write_text(json.dumps({"items": [{"prompt": "支架"}]}), encoding="utf-8")
    items2 = BG._load_items(p2)
    assert items2[0]["id"] == "item01"


def test_batch_mesh_info_missing_file():
    sys.path.insert(0, str(ROOT / "tools"))
    import batch_generate as BG

    info = BG._mesh_info(Path("no_such_file.glb"))
    assert "error" in info
