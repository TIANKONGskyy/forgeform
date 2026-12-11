# -*- coding: utf-8 -*-
from backend.laptop_profile import apply_config, profile


def test_laptop_profiles_match_capabilities():
    p6 = profile(6)
    assert p6["low_memory"] and p6["max_image_dimension"] == 512
    assert p6["max_3d_octree"] == 192 and "2mini" in p6["mesh_model"]
    p12 = profile(12)
    assert not p12["low_memory"] and p12["max_image_dimension"] == 1024
    assert p12["max_3d_octree"] == 384
    p24 = profile(24)
    assert p24["max_3d_octree"] == 512 and "2.1" in p24["mesh_model"]


def test_apply_config_sets_runtime_and_stages():
    cfg = {}
    apply_config(cfg, profile(6))
    assert cfg["runtime"]["low_memory"] is True
    assert cfg["runtime"]["max_image_dimension"] == 512
    assert cfg["stages"]["image"]["hd_redraw"] == "off"
    apply_config(cfg, profile(24))
    assert cfg["runtime"]["low_memory"] is False
    assert cfg["runtime"]["max_3d_octree"] == 512
