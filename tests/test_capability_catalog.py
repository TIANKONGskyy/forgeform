# -*- coding: utf-8 -*-
from backend import capability_catalog as C


def test_catalog_covers_internal_capabilities():
    ids = {c["id"] for c in C.public()}
    for need in ("chat", "image", "mesh", "stl", "pptx", "docx", "xlsx",
                 "website", "rig", "paint", "memory", "cloud"):
        assert need in ids
    assert len(ids) == len(C.public())
    assert "cap-card" in C.html_cards()
    assert "generate_3d" in C.agent_spec()
