"""Compare graticule PLY files in their deterministic sample/ring order."""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
from plyfile import PlyData
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components


def _geometry(path):
    ply = PlyData.read(path)
    v = ply["vertex"]
    xyz = np.column_stack([v[axis] for axis in "xyz"]).astype(float)
    schema = {e.name: [str(p) for p in e.properties] for e in ply}
    if "edge" in ply:
        edges = np.column_stack([ply["edge"][k] for k in ("vertex1", "vertex2")])
        topology = edges
        lengths = np.linalg.norm(xyz[edges[:, 1]] - xyz[edges[:, 0]], axis=1)
        metrics = {"total_length": lengths.sum(), "zero_length_edges": int((lengths == 0).sum()),
                   "duplicate_edges": len(edges) - len(np.unique(np.sort(edges, axis=1), axis=0))}
    else:
        topology = np.stack(ply["face"]["vertex_indices"])
        edges = np.concatenate((topology[:, :2], topology[:, 1:], topology[:, [2, 0]]))
        u, v, w = xyz[topology].transpose(1, 0, 2)
        areas = np.linalg.norm(np.cross(v-u, w-u), axis=1) / 2
        metrics = {"surface_area": areas.sum(), "degenerate_faces": int((areas == 0).sum())}
    if np.any(edges < 0) or np.any(edges >= len(xyz)):
        raise ValueError(f"Vertex index outside mesh in {path}")
    graph = coo_matrix((np.ones(len(edges), dtype=bool), edges.T), shape=(len(xyz), len(xyz)))
    metrics.update(vertices=len(xyz), elements=len(topology),
                   components=int(connected_components(graph, directed=False, return_labels=False)),
                   duplicate_vertices=len(xyz) - len(np.unique(xyz, axis=0)),
                   bounds=[xyz.min(axis=0).tolist(), xyz.max(axis=0).tolist()])
    attrs = {(e.name, name): e[name] for e in ply for name in e.data.dtype.names
             if name not in ("x", "y", "z", "vertex_indices", "vertex1", "vertex2")}
    return xyz, topology, schema, attrs, metrics


def compare(reference, candidate, absolute=2e-9, relative=5e-7):
    if min(absolute, relative) < 0:
        raise ValueError("Tolerances must be nonnegative")
    a, ta, sa, aa, ma = _geometry(reference)
    b, tb, sb, ab, mb = _geometry(candidate)
    connectivity = np.array_equal(ta, tb)
    attributes = aa.keys() == ab.keys() and all(np.array_equal(aa[k], ab[k]) for k in aa)
    report = dict(reference=Path(reference).name, candidate=Path(candidate).name,
                  reference_sha256=hashlib.sha256(Path(reference).read_bytes()).hexdigest(),
                  candidate_sha256=hashlib.sha256(Path(candidate).read_bytes()).hexdigest(),
                  reference_geometry=ma, candidate_geometry=mb, schema_match=sa == sb,
                  connectivity_match=connectivity, attributes_match=attributes, passed=False)
    if a.shape != b.shape:
        return report
    scale = float(np.max(np.linalg.norm(a - (a.max(axis=0) + a.min(axis=0))/2, axis=1)))
    tolerance = absolute + relative * scale
    delta = b-a
    error = np.linalg.norm(delta, axis=1)
    above = int(np.count_nonzero(error > tolerance))
    discrete = ("components", "zero_length_edges", "degenerate_faces", "duplicate_edges")
    topology_ok = all(ma.get(k) == mb.get(k) for k in discrete)
    report.update(scale=scale, tolerance=tolerance, mean_xyz=delta.mean(axis=0).tolist(),
                  rmse_xyz=np.sqrt((delta**2).mean(axis=0)).tolist(), mean=float(error.mean()),
                  rmse=float(np.sqrt((error**2).mean())), median=float(np.median(error)),
                  p95=float(np.percentile(error, 95)), p99=float(np.percentile(error, 99)),
                  maximum=float(error.max()), relative_maximum=float(error.max()/scale) if scale else None,
                  above_tolerance=above, fraction_above=above/len(a),
                  passed=bool(sa == sb and connectivity and attributes and topology_ok and np.all(error <= tolerance)))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--absolute", type=float, default=2e-9)
    parser.add_argument("--relative", type=float, default=5e-7)
    args = parser.parse_args()
    result = compare(args.reference, args.candidate, args.absolute, args.relative)
    print(json.dumps(result, indent=2))
    raise SystemExit(int(not result["passed"]))
