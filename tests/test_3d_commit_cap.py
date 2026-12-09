from backend.pipeline import _octree_cap_by_commit


def test_octree_cap_follows_commit_memory():
    assert _octree_cap_by_commit(8.0) is None
    assert _octree_cap_by_commit(6.0) == 256
    assert _octree_cap_by_commit(5.0) == 192
    assert _octree_cap_by_commit(0) is None
