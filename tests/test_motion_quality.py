import numpy as np

from tools.backends.motion.motion_quality import edge_stretch


def test_rigid_mesh_passes_and_torn_edges_are_rejected():
    rest = np.array([(x, y, 0) for x in range(200) for y in (0, 1)], dtype=float)
    edges = np.arange(400).reshape(-1, 2)
    rigid = rest + [10, 20, 30]
    assert edge_stretch(rest, rigid, edges)["pass"]
    torn = rest.copy()
    torn[[1, 3, 5], 1] = 4
    result = edge_stretch(rest, torn, edges)
    assert not result["pass"]
    assert result["edges"] == 200
    assert result["fraction"] == 0.015


def test_small_mesh_is_marked_unchecked():
    result = edge_stretch([[0, 0, 0], [0, 1, 0]], [[0, 0, 0], [0, 1, 0]], [[0, 1]])
    assert not result["checked"]
