"""Conservative mesh distortion screening; not a natural-motion score."""
from __future__ import annotations

import numpy as np


def edge_stretch(rest, posed, edges, *, stretch_limit=2.0, fraction_limit=0.01):
    """Measure edges over twice their rest length, excluding near-zero edges.

    The default thresholds catch a visibly torn 300k-vertex template sample;
    they are not calibrated for all models. Small meshes are not classified.
    """
    rest = np.asarray(rest, dtype=np.float64)
    posed = np.asarray(posed, dtype=np.float64)
    edges = np.asarray(edges, dtype=np.int64).reshape(-1, 2)
    if rest.shape != posed.shape or rest.ndim != 2 or rest.shape[1] != 3:
        raise ValueError("动作评估的顶点数量或维度不一致")
    if len(rest) == 0 or not np.isfinite(rest).all() or not np.isfinite(posed).all():
        raise ValueError("动作评估的顶点数据为空或无效")
    if len(edges) and (edges.min() < 0 or edges.max() >= len(rest)):
        raise ValueError("动作评估的网格边索引无效")
    extent = float(np.linalg.norm(np.ptp(rest, axis=0)))
    lengths = np.linalg.norm(rest[edges[:, 0]] - rest[edges[:, 1]], axis=1)
    usable = lengths > max(extent * 1e-5, 1e-12)
    count = int(usable.sum())
    if count < 100:
        return {"checked": False, "edges": count, "reason": "有效边少于 100，无法可靠评估拉伸"}
    deformed = np.linalg.norm(posed[edges[:, 0]] - posed[edges[:, 1]], axis=1)
    ratio = deformed[usable] / lengths[usable]
    fraction = float(np.mean(ratio > stretch_limit))
    return {"checked": True, "edges": count, "fraction": fraction,
            "stretch_limit": stretch_limit, "fraction_limit": fraction_limit,
            "p99": float(np.percentile(ratio, 99)), "pass": fraction <= fraction_limit}
