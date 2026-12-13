r"""Directional blocking between items, and tool access for screws.

B_d(i, j) = 1 when item i, translated along d by some t > 0, would run into item j. It is evaluated
with rays instead of stepping t: a sample point on i's surface that, moving along d, enters j's
surface means a collision, and so does a point of j that, moving along -d, enters i (this catches
thin features of j that i's samples would step over). "Enters" means the ray meets a face whose
outward normal points against the ray; grazing faces (sliding contact) do not count.
"""
from __future__ import annotations

import numpy as np
import trimesh

AXES = [np.array(v, float) for v in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1))]


def candidate_directions(axes: list[np.ndarray], angle_deg: float = 3.0) -> list[np.ndarray]:
    """The six coordinate directions plus both signs of every cylinder axis, without near-duplicates."""
    out: list[np.ndarray] = []
    cos_tol = np.cos(np.radians(angle_deg))
    for d in AXES + [s * a / np.linalg.norm(a) for a in axes for s in (1, -1)]:
        if all(np.dot(d, e) < cos_tol for e in out):
            out.append(d)
    return out


def _basis(d: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    u = np.cross(d, [1, 0, 0] if abs(d[0]) < 0.9 else [0, 1, 0])
    u /= np.linalg.norm(u)
    return u, np.cross(d, u)


def _corners(bounds: np.ndarray) -> np.ndarray:
    lo, hi = bounds
    return np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])


def _may_meet(bi: np.ndarray, bj: np.ndarray, d: np.ndarray) -> bool:
    """Cheap test: can the box of i, swept along d, touch the box of j?"""
    u, v = _basis(d)
    ci, cj = _corners(bi), _corners(bj)
    for axis in (u, v):
        pi, pj = ci @ axis, cj @ axis
        if pi.max() < pj.min() - 1e-6 or pj.max() < pi.min() - 1e-6:
            return False
    return (cj @ d).max() > (ci @ d).min() - 1e-6


class BlockingAnalyzer:
    def __init__(self, meshes: list[trimesh.Trimesh], samples: int = 2000, eps: float = 0.01,
                 inset: float = 0.25, min_hits: int = 3, min_frac: float = 0.003, cos_enter: float = 0.2,
                 seed: int = 0):
        self.meshes = meshes
        self.bounds = [m.bounds for m in meshes]
        rng = np.random.default_rng(seed)
        self.samples, self.seed = samples, seed
        self.points = []
        for m in meshes:
            pts, fidx = trimesh.sample.sample_surface(m, samples, seed=int(rng.integers(1 << 31)))
            # Move each sample slightly into its own part. Coincident surfaces (a shaft in its bore, a
            # bearing in its seat) are tessellated with different chords, which leaves slivers of
            # apparent overlap up to the meshing tolerance; samples pulled inside by more than that
            # no longer see them, while real contacts across a face are still found.
            self.points.append(pts - inset * m.face_normals[fidx])
        self.eps, self.min_hits, self.min_frac, self.cos_enter = eps, min_hits, min_frac, cos_enter
        self._cache: dict[tuple[int, int, tuple], bool] = {}

    def _enters(self, src: int, dst: int, d: np.ndarray) -> int:
        pts = self.points[src]
        # keep only points whose ray can reach dst's box
        u, v = _basis(d)
        cj = _corners(self.bounds[dst])
        pu, pv = pts @ u, pts @ v
        keep = ((pu >= (cj @ u).min() - 1e-6) & (pu <= (cj @ u).max() + 1e-6)
                & (pv >= (cj @ v).min() - 1e-6) & (pv <= (cj @ v).max() + 1e-6)
                & (pts @ d <= (cj @ d).max() + 1e-6))
        pts = pts[keep]
        if len(pts) == 0:
            return 0
        origins = pts - self.eps * d
        dirs = np.repeat(d[None, :], len(pts), axis=0)
        mesh = self.meshes[dst]
        tri, ray, _ = mesh.ray.intersects_id(origins, dirs, multiple_hits=True, return_locations=True)
        if len(tri) == 0:
            return 0
        entering = mesh.face_normals[tri] @ d < -self.cos_enter
        return len(np.unique(ray[entering]))

    def blocked(self, i: int, j: int, d: np.ndarray) -> bool:
        key = (i, j, tuple(np.round(d, 4)))
        if key not in self._cache:
            if not _may_meet(self.bounds[i], self.bounds[j], d):
                self._cache[key] = False
            else:
                fwd, rev = self._enters(i, j, d), self._enters(j, i, -d)
                need_f = max(self.min_hits, self.min_frac * len(self.points[i]))
                need_r = max(self.min_hits, self.min_frac * len(self.points[j]))
                self._cache[key] = fwd >= need_f or rev >= need_r
        return self._cache[key]


def screw_axis(mesh: trimesh.Trimesh, axes: list[np.ndarray]) -> tuple[np.ndarray, np.ndarray, float]:
    """Axis pointing out of the head, the centre of the head's top face, and the head radius."""
    if axes:
        a = axes[0] / np.linalg.norm(axes[0])
    else:  # longest principal direction
        a = trimesh.bounds.oriented_bounds(mesh)[0][:3, :3].T[np.argmax(mesh.extents)]
    v = mesh.vertices
    c = v.mean(axis=0)
    s = (v - c) @ a
    radial = np.linalg.norm((v - c) - np.outer(s, a), axis=1)
    lo, hi = s.min(), s.max()
    near_hi = radial[s > hi - 0.2 * (hi - lo)].max()
    near_lo = radial[s < lo + 0.2 * (hi - lo)].max()
    if near_lo > near_hi:
        a, s, hi = -a, -s, -lo
    axis_pt = c + a * hi
    return a, axis_pt, float(max(near_hi, near_lo))


def tool_blockers(screw: trimesh.Trimesh, axes: list[np.ndarray], others: dict[int, np.ndarray],
                  radius: float, length: float = 60.0) -> list[int]:
    """Items whose surface samples fall inside the tool cylinder above the screw head."""
    a, top, _ = screw_axis(screw, axes)
    hits = []
    for k, pts in others.items():
        rel = pts - top
        u = rel @ a
        r = np.linalg.norm(rel - np.outer(u, a), axis=1)
        if np.count_nonzero((u > 0.05) & (u < length) & (r < radius)) >= 3:
            hits.append(k)
    return hits
