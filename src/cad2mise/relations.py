"""Relations between items: the connection and motion layers of the relation graph (version 0.2).

Every relation found here is a *joint* between two items, with a type:

threaded    a screw (and its nut) clamps the part under its head to the parts its shank passes into
press       a sleeve (bushing, bearing ring, needle cage) sits in a hole of the same nominal size; a
            candidate until a person confirms it, because a STEP file does not carry the fit
revolute    a pin, with the sleeves on it, joins two parts that are not screwed together
prismatic   a carriage slides on its rail inside a bought unit; a part screwed to the carriage moves
            with it along the rail
bonded      glued; geometry cannot show this, it only comes from the project's annotations
contact     the parts touch and nothing else joins them

The sources are geometry (contacts, exact cylinders from the B-rep, screw axes), names (standard
numbers, words such as bushing) and annotations written by a person. Each joint records its source,
so a planner and a reader can tell measured relations from assumed ones.
"""
from __future__ import annotations

import fnmatch
import re
from collections import defaultdict
from dataclasses import dataclass, field

import numpy as np
import trimesh

from .blocking import screw_axis
from .semantics import Item, contact_pairs
from .step_io import Cylinder

_SLEEVE_NAME = re.compile(r"bush|buchse|sleeve|bearing|lager|needle|nadel|轴承|衬套|轴套|滚针", re.I)
_PIN_NAME = re.compile(r"\bpin\b|bolzen|stift|shoulder|achse|^MSB\d|销|轴销", re.I)
ANGLE_TOL = 0.035      # rad (2°) between axes that count as the same axis
AXIS_TOL = 0.1         # mm between two axes that count as the same axis
RADIUS_TOL = 0.15      # mm between a shaft and a hole that count as the same nominal size


@dataclass
class Joint:
    type: str
    a: int                                   # item index (for threaded: the clamped part, under the head)
    b: int
    elements: list[int] = field(default_factory=list)   # fasteners, pins, sleeves that make the joint
    axis: list[float] | None = None
    note: str = ""
    source: str = "geometry"                 # geometry | name | annotation
    confirmed: bool = False


@dataclass
class Fit:
    shaft: int                               # item with the convex cylinder
    hole: int                                # item with the hole
    radius: float
    axis: np.ndarray
    point: np.ndarray


def _same_axis(c1: Cylinder, c2: Cylinder) -> bool:
    if np.linalg.norm(np.cross(c1.axis, c2.axis)) > ANGLE_TOL:
        return False
    return float(np.linalg.norm(np.cross(c2.point - c1.point, c1.axis))) < AXIS_TOL


def _overlap(c1: Cylinder, c2: Cylinder) -> float:
    """Length along the axis over which two coaxial cylindrical faces overlap."""
    sign = 1.0 if np.dot(c1.axis, c2.axis) > 0 else -1.0
    off = float(np.dot(c2.point - c1.point, c1.axis))
    lo2, hi2 = sorted((off + sign * c2.span[0], off + sign * c2.span[1]))
    return min(c1.span[1], hi2) - max(c1.span[0], lo2)


def item_cylinders(it: Item) -> list[Cylinder]:
    return [c for p in it.parts for c in p.cylinders]


def ring_role(it: Item) -> str | None:
    """'sleeve' or 'ring' for a small axisymmetric part with a central hole, else None.

    A sleeve (bushing, bearing ring) is at least as long as its wall is thick and has an outer
    cylindrical surface; a ring is flat (washer, thrust needle cage).
    """
    if it.kind == "fastener" or len(it.parts) != 1:
        return None
    cyl = item_cylinders(it)
    holes = [c for c in cyl if not c.convex and c.radius > 0.5]
    if not holes:
        return None
    hole = min((c for c in holes if c.area > 1.0), key=lambda c: c.radius, default=max(holes, key=lambda c: c.area))
    v = it.mesh.vertices - hole.point
    s = v @ hole.axis
    radial = np.linalg.norm(v - np.outer(s, hole.axis), axis=1)
    r_out, length = float(radial.max()), float(np.ptp(s))
    perp = np.linalg.svd(v - np.outer(s, hole.axis) - (v - np.outer(s, hole.axis)).mean(axis=0), compute_uv=False)
    if r_out > 25 or (len(perp) > 1 and perp[1] < 0.9 * perp[0]):   # not small, or not round
        return None
    if _SLEEVE_NAME.search(it.label):
        return "sleeve"
    outer = [c for c in cyl if c.convex and _same_axis(c, hole) and c.radius > hole.radius]
    if outer and length >= 0.8 * (max(c.radius for c in outer) - hole.radius):
        return "sleeve"
    return "ring" if length < r_out else None


def is_pin(it: Item) -> bool:
    if it.kind == "fastener" or len(it.parts) != 1:
        return False
    if getattr(it, "shape", None) is not None and it.shape.kind in ("shoulder", "pin"):
        return True                     # a shoulder screw: shaft of a pin joint, thread at the end
    if _PIN_NAME.search(it.label):
        return True
    return False


def cylindrical_fits(items: list[Item], touch: dict[int, set[int]]) -> list[Fit]:
    fits = []
    cyl = [item_cylinders(it) for it in items]
    for i, it in enumerate(items):
        if it.kind == "fastener":
            continue
        for j in touch[i]:
            if items[j].kind == "fastener":
                continue
            for cs in (c for c in cyl[i] if c.convex):
                for ch in (c for c in cyl[j] if not c.convex):
                    if abs(cs.radius - ch.radius) < RADIUS_TOL and _same_axis(cs, ch) and _overlap(cs, ch) > 0.1:
                        fits.append(Fit(i, j, cs.radius, cs.axis, cs.point))
                        break
                else:
                    continue
                break
    return fits


def _contact_normals(a: trimesh.Trimesh, b: trimesh.Trimesh, tol: float, samples: int) -> np.ndarray:
    pts, _ = trimesh.sample.sample_surface(a, samples, seed=0)
    lo, hi = b.bounds[0] - tol, b.bounds[1] + tol
    pts = pts[np.all((pts >= lo) & (pts <= hi), axis=1)]
    if len(pts) == 0:
        return np.zeros((0, 3))
    try:
        _, dist, tri = trimesh.proximity.closest_point(b, pts)
    except IndexError:  # trimesh fails when no triangle is a candidate for some point
        return np.zeros((0, 3))
    return b.face_normals[tri[dist < tol]]


def contact_freedom(a: trimesh.Trimesh, b: trimesh.Trimesh, tol: float = 0.2, samples: int = 4000) -> np.ndarray:
    """Directions along which `a` can slide both ways while keeping its contact with `b`.

    The contact normals n_k must all be orthogonal to such a direction: it is the null space of the
    normals. One direction: a slide (rail and carriage). Two: a plane contact. Normals are taken from
    whichever surface gives enough contact samples.
    """
    n = _contact_normals(a, b, tol, samples)
    if len(n) < 8:
        n = _contact_normals(b, a, tol, samples)
    if len(n) < 8:
        return np.zeros((0, 3))
    w, v = np.linalg.eigh(n.T @ n / len(n))
    return v[:, w < 0.05].T


def _contact_pn(a: trimesh.Trimesh, b: trimesh.Trimesh, tol: float, samples: int) -> tuple[np.ndarray, np.ndarray]:
    pts, _ = trimesh.sample.sample_surface(a, samples, seed=0)
    lo, hi = b.bounds[0] - tol, b.bounds[1] + tol
    pts = pts[np.all((pts >= lo) & (pts <= hi), axis=1)]
    if len(pts) == 0:
        return np.zeros((0, 3)), np.zeros((0, 3))
    try:
        cp, dist, tri = trimesh.proximity.closest_point(b, pts)
    except IndexError:
        return np.zeros((0, 3)), np.zeros((0, 3))
    sel = dist < tol
    return cp[sel], b.face_normals[tri[sel]]


def is_cylindrical(a: trimesh.Trimesh, b: trimesh.Trimesh, d: np.ndarray, tol: float = 0.2,
                   samples: int = 4000) -> bool:
    """True when the contact around the free direction d is a cylinder (a shaft or horn turning in
    its seat), not a slide.

    Both leave d free. On a cylinder every contact normal points at one common axis; on a rail
    profile the normals of the flanks and grooves do not. The axis is fitted by least squares in the
    plane normal to d; a cylinder has its normal lines within 0.3 mm of it, all around (4 of the 30°
    sectors at least).
    """
    P, N = _contact_pn(a, b, tol, samples)
    if len(P) < 8:
        P, N = _contact_pn(b, a, tol, samples)
    if len(P) < 8:
        return False
    u = np.cross(d, [1, 0, 0] if abs(d[0]) < 0.9 else [0, 1, 0])
    u /= np.linalg.norm(u)
    v = np.cross(d, u)
    q = np.stack([P @ u, P @ v], axis=1)
    m = np.stack([N @ u, N @ v], axis=1)
    ln = np.linalg.norm(m, axis=1)
    keep = ln > 0.5
    if keep.sum() < 8:
        return False
    q, m = q[keep], m[keep] / ln[keep, None]
    proj = np.eye(2)[None] - m[:, :, None] * m[:, None, :]
    A = proj.sum(axis=0)
    if abs(np.linalg.det(A)) < 1e-9:
        return False
    c = np.linalg.solve(A, np.einsum("nij,nj->i", proj, q))
    res = np.sqrt(np.mean(np.einsum("nij,nj->ni", proj, c - q) ** 2 * 2))
    ang = np.degrees(np.arctan2(*(q - c).T[::-1])) % 360
    sectors = len(np.unique((ang // 30).astype(int)))
    return bool(res < 0.3 and sectors >= 4)


def screw_chain(items: list[Item], touch: dict[int, set[int]], k: int) -> list[tuple[int, int]]:
    """Items (and their member part index) along the shank of screw k, from the head down.

    A part touching only the head is not clamped; a part touching only the tip (a plain disk in a
    simplified model) is where the thread ends. A part the shank passes through is clamped even when
    it does not touch the screw: a clearance hole leaves a gap all round, and a head standing a
    little proud of its counterbore does not touch the part below it.
    """
    it = items[k]
    ax, head, _ = screw_axis(it.mesh, it.axes)
    length = float(it.fastener.length or 6)
    radius = float(it.fastener.thread or 3) / 2
    tip = head - ax * length
    along = []
    lo = np.minimum(head, tip) - radius - 1.5
    hi = np.maximum(head, tip) + radius + 1.5
    near = set(touch[k])
    for j, other in enumerate(items):
        if j != k and other.kind != "fastener" and j not in near:
            b = other.mesh.bounds
            if np.all(b[0] <= hi) and np.all(b[1] >= lo):
                near.add(j)
    for j in near:
        if items[j].kind == "fastener":
            continue
        if j not in touch[k]:
            # not touching: only a hole round the shank counts (points close to the axis on most of
            # the way round), not a part that merely comes near
            for m, part in enumerate(items[j].parts):
                v = part.mesh.vertices
                rel = v - head
                s = rel @ ax
                perp = rel - np.outer(s, ax)
                rad = np.linalg.norm(perp, axis=1)
                sel = (s < -0.3) & (s > -length + 0.5) & (rad < radius + 1.0) & (rad > radius - 0.2)
                if np.count_nonzero(sel) < 6:
                    continue
                u0 = np.cross(ax, [1.0, 0, 0] if abs(ax[0]) < 0.9 else [0, 1.0, 0])
                u0 /= np.linalg.norm(u0)
                v0 = np.cross(ax, u0)
                ang = np.arctan2(perp[sel] @ v0, perp[sel] @ u0)
                if len(np.unique(np.floor((ang + np.pi) / (np.pi / 4)))) >= 6:   # a hole: 6 of 8 sectors
                    along.append((float(s[sel].mean()), j, m))
                    break
            continue
        for m, part in enumerate(items[j].parts):
            v = part.mesh.vertices
            rel = v - head
            s = rel @ ax
            rad = np.linalg.norm(rel - np.outer(s, ax), axis=1)
            sel = (s < -0.3) & (s > -length - 1.0) & (rad < radius + 1.5)
            if sel.any():
                along.append((float(s[sel].mean()), j, m))
            else:
                try:
                    _, d, _ = trimesh.proximity.closest_point(part.mesh, np.array([tip, head]))
                except IndexError:
                    continue
                inside = part.mesh.is_watertight and bool(part.mesh.contains([tip])[0])
                if (d[0] < 1.0 or inside) and d[0] < d[1]:  # the thread ends in this part (holes not modelled)
                    along.append((-length - 0.1, j, m))
    along.sort(key=lambda t: -t[0])
    chain, seen = [], set()
    for _, j, m in along:
        if j not in seen:
            chain.append((j, m))
            seen.add(j)
    return chain


def analyse(items: list[Item], contact_tol: float = 0.2, touch: dict[int, set[int]] | None = None) -> dict:
    """Find the joints between items. Returns a dict with `joints`, `axis_groups`, `roles`, `touch`."""
    if touch is None:
        touch = defaultdict(set)
        for a, b in contact_pairs([it.mesh for it in items], contact_tol):
            touch[a].add(b)
            touch[b].add(a)
    solid = [k for k, it in enumerate(items) if it.kind != "fastener"]
    roles = {k: r for k in solid if (r := ring_role(items[k]))}
    roles.update({k: "pin" for k in solid if is_pin(items[k]) and k not in roles})
    joints: list[Joint] = []

    # Prismatic pairs inside bought units: members that touch and can slide along one direction.
    slides: dict[tuple[int, int], tuple[int, np.ndarray]] = {}    # (item, carriage member) -> (rail member, axis)
    for k in solid:
        parts = items[k].parts
        if len(parts) < 2:
            continue
        for i in range(len(parts)):
            for j in range(i + 1, len(parts)):
                free = contact_freedom(parts[i].mesh, parts[j].mesh, contact_tol)
                if len(free) != 1:
                    continue
                d = free[0]
                if is_cylindrical(parts[i].mesh, parts[j].mesh, d, contact_tol):
                    continue  # a shaft or horn turning in its seat, not a slide
                ext = [np.ptp(p.mesh.vertices @ d) for p in (parts[i], parts[j])]
                rail, car = (i, j) if ext[0] > ext[1] else (j, i)
                slides[(k, car)] = (rail, d)

    # Threaded joints, from every screw: consecutive items along the shank. Nuts join their screw.
    nut_of = defaultdict(list)
    for k, it in enumerate(items):
        if it.kind == "fastener" and it.fastener.type == "nut":
            for j in touch[k]:
                if items[j].kind == "fastener" and items[j].fastener.type == "screw":
                    nut_of[j].append(k)
    grouped: dict[tuple[int, int], list[int]] = defaultdict(list)
    moving: dict[tuple[int, int], np.ndarray] = {}
    for k, it in enumerate(items):
        if it.kind != "fastener" or it.fastener.type != "screw":
            continue
        chain = screw_chain(items, touch, k)
        for (a, _), (b, mb) in zip(chain, chain[1:]):
            grouped[(a, b)].append(k)
            grouped[(a, b)].extend(nut_of[k])
            if (b, mb) in slides:
                moving[(a, b)] = slides[(b, mb)][1]
    for (a, b), els in grouped.items():
        joints.append(Joint("threaded", a, b, sorted(set(els)), source="geometry"))
        if (a, b) in moving:
            joints.append(Joint("prismatic", a, b, [], [round(float(x), 4) for x in moving[(a, b)]],
                                note="moves with the carriage along the rail", source="geometry"))
    screwed = {tuple(sorted((j.a, j.b))) for j in joints if j.type == "threaded"}

    # Axis groups: pins and sleeves fitted into each other; the parts they sit in are the hosts.
    fits = cylindrical_fits(items, touch)
    parent = {k: k for k in roles}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for f in fits:
        if f.shaft in roles and f.hole in roles:
            parent[find(f.shaft)] = find(f.hole)
    groups = defaultdict(set)
    for k in roles:
        groups[find(k)].add(k)
    axis_groups = []
    for members in groups.values():
        host_fits = [f for f in fits if (f.shaft in members) != (f.hole in members)]
        if not host_fits:
            continue
        axis = host_fits[0].axis
        hosts = {}
        for f in host_fits:
            h = f.hole if f.shaft in members else f.shaft
            hosts[h] = float(np.dot(items[h].mesh.bounds.mean(axis=0), axis))
        nuts = sorted({n for m in members for n in touch[m] if items[n].kind == "fastener" and items[n].fastener.type == "nut"})
        order = sorted(hosts, key=hosts.get)
        elements = sorted(members) + nuts
        axis_groups.append({"members": sorted(members), "nuts": nuts, "hosts": order,
                            "axis": [round(float(x), 4) for x in axis]})
        has_pin = any(roles[m] == "pin" for m in members)
        # sleeves sitting directly in a host's hole: press-fit candidates
        for f in host_fits:
            s, h = (f.shaft, f.hole) if f.shaft in members else (f.hole, f.shaft)
            if roles.get(s) == "sleeve" and f.shaft == s and roles.get(h) is None:
                joints.append(Joint("press", s, h, [], [round(float(x), 4) for x in f.axis],
                                    note=f"sleeve Ø{2 * f.radius:.1f} mm in a hole of the same nominal size", source="geometry"))
        if has_pin:
            for a, b in zip(order, order[1:]):
                if tuple(sorted((a, b))) in screwed:
                    continue
                joints.append(Joint("revolute", a, b, elements, [round(float(x), 4) for x in axis],
                                    note="pin and sleeves on a common axis", source="geometry"))

    # Everything else that touches is a plain contact.
    covered = {tuple(sorted((j.a, j.b))) for j in joints}
    covered |= {tuple(sorted((m, g))) for ag in axis_groups for m in ag["members"] for g in ag["members"]}
    for j in joints:  # members of a revolute's axis group are part of that joint
        if j.type == "revolute":
            covered |= {tuple(sorted((e, h))) for e in j.elements for h in (j.a, j.b)}
    fit_of = {tuple(sorted((f.shaft, f.hole))): f for f in fits}
    for i in solid:
        for j in touch[i]:
            if j > i and items[j].kind != "fastener" and (i, j) not in covered:
                f = fit_of.get((i, j))
                note = f"cylindrical fit Ø{2 * f.radius:.1f} mm; kind to confirm (press, set screw, key)" if f else ""
                joints.append(Joint("contact", i, j, axis=[round(float(x), 4) for x in f.axis] if f else None,
                                    note=note, source="geometry"))
    return {"joints": joints, "axis_groups": axis_groups, "roles": roles, "touch": touch, "fits": fits}


def annotate(rel: dict, items: list[Item], config: dict) -> dict:
    """Apply a person's annotations: extra joints (e.g. glued) and confirmations of candidates."""
    def match(pattern: str) -> list[int]:
        return [k for k, it in enumerate(items) if fnmatch.fnmatch(it.id, pattern)]

    motion = {"revolute", "prismatic"}
    for spec in config.get("joints", []):
        for a in match(spec["a"]):
            for b in match(spec["b"]):
                if a != b and b in rel["touch"][a]:
                    # a person's joint replaces a plain contact, and a geometric guess of the same family
                    rel["joints"] = [j for j in rel["joints"] if not ({j.a, j.b} == {a, b} and (
                        j.type == "contact" or (j.source != "annotation" and j.type in motion and spec["type"] in motion)))]
                    rel["joints"].append(Joint(spec["type"], a, b, note=spec.get("note", ""), source="annotation", confirmed=True))
    for spec in config.get("confirm", []):
        sel = set(match(spec.get("a", "*")))
        for j in rel["joints"]:
            if j.type == spec["type"] and (j.a in sel or j.b in sel):
                j.confirmed = True
                if spec.get("note"):
                    j.note = spec["note"]
    return rel


def to_json(rel: dict, items: list[Item]) -> dict:
    ids = [it.id for it in items]
    return {
        "nodes": [{"id": it.id, "label": it.label, "kind": it.kind, **({"role": rel["roles"][k]} if k in rel["roles"] else {})}
                  for k, it in enumerate(items) if it.kind != "fastener"],
        "joints": [{"type": j.type, "a": ids[j.a], "b": ids[j.b], "elements": [ids[e] for e in j.elements],
                    **({"axis": j.axis} if j.axis else {}), **({"note": j.note} if j.note else {}),
                    "source": j.source, "confirmed": j.confirmed} for j in rel["joints"]],
        "axis_groups": [{"members": [ids[m] for m in g["members"]], "nuts": [ids[n] for n in g["nuts"]],
                         "hosts": [ids[h] for h in g["hosts"]], "axis": g["axis"]} for g in rel["axis_groups"]],
    }
