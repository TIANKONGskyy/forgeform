# -*- coding: utf-8 -*-
import json
from pathlib import Path

from backend.xingshu import catalog, vram


def test_tiers_match_laptop_matrix():
    assert catalog.tier_for(6)["llm"] == "2B Q4"
    assert catalog.tier_for(6)["image"] == "SD1.5 512–768"
    assert catalog.tier_for(6)["mesh"] == "2mini 192–256"
    assert catalog.tier_for(10)["image"] == "SD1.5 / Z-Image 768"
    assert catalog.tier_for(14)["image"] == "Z-Image 1024"
    assert "FLUX.2" in catalog.tier_for(24)["image"]


def test_each_tier_budget_holds_its_largest_single_stage():
    for vram in (6, 8, 10, 12, 14, 16, 24):
        t = catalog.tier_for(vram)
        assert t["llm_gb"] <= vram, (vram, t)
        assert max(t["image_gb"], t["mesh_gb"]) <= vram, (vram, t)


def test_each_tier_plan_contains_xingshu_and_all_three_stages():
    from backend.backends.recommend import Hardware, build_profiles
    for vram in (6, 8, 12, 16, 24):
        hw = Hardware(vram_gb=vram, vram_free_gb=vram, ram_gb=32,
                      disk_free_gb=500, gpu_name="sim")
        plans = build_profiles(hw, {"chat": False}, model_root="models")
        dl = [d for p in plans for d in p.downloads]
        assert any(d.plugin_id == "xingshu" for d in dl), vram
        assert any(d.kind == "image" for d in dl), vram
        assert any(d.kind == "mesh" for d in dl), vram
        assert not any(d.plugin_id == "ollama" for d in dl), vram


def test_vram_ledger_is_shared_file(tmp_path, monkeypatch):
    state = tmp_path / "vram.json"
    monkeypatch.setattr(vram, "STATE", state)
    monkeypatch.setattr(vram, "budget_gb", lambda: 10.0)
    vram.release("chat")
    vram.lease("chat", 2.0, "2b")
    vram.lease("image", 3.0, "sd15")
    s = vram.snapshot()
    assert s["used_gb"] == 5.0 and s["free_gb"] == 5.0
    assert json.loads(state.read_text(encoding="utf-8"))["leases"]["image"]["model"] == "sd15"
    assert vram.next_evict(6.0) == "chat"
    vram.release("chat")
    s2 = vram.snapshot()
    assert s2["leases"]["image"]["model"] == "sd15" and "chat" not in s2["leases"]


def test_stale_lease_is_ignored(tmp_path, monkeypatch):
    state = tmp_path / "vram.json"
    monkeypatch.setattr(vram, "STATE", state)
    monkeypatch.setattr(vram, "budget_gb", lambda: 10.0)
    state.write_text(json.dumps({"leases": {"image": {"gb": 6.0, "model": "old", "at": 0}}}),
                     encoding="utf-8")
    assert vram.snapshot()["leases"] == {}
    assert vram.snapshot()["free_gb"] == 10.0
