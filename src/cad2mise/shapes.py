"""Recognise standard parts from their shape: screws, shoulder screws, nuts, washers.

Names are written by people and change with the person, the CAD program and the supplier: the
Remibot model says "ISO 4762 - M3 x 12", the Voron model "M3x12 SHCS", and a belt may be called
"零部件53". The faces of a solid do not change. A screw is a solid of revolution with a shank and a
larger head; a nut is a hexagonal prism with a hole through it; a washer is a thin ring. Sizes come
from the geometry as well: the thread from the shank (or from the width across flats of a nut), the
length from the shank, the hex key from the socket in the head.

recognise(part) returns a Shape or None. None means "not a standard fastener by shape", which is
also the answer for anything unusual (a model with no B-rep faces, a bearing of many solids).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .step_io import Part, Surface

THREADS = [1.6, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0, 12.0, 16.0]
# width across flats of hexagon nuts (ISO 4032 / DIN 934, both series where they differ)
NUT_FLATS = {1.6: [3.2], 2.0: [4.0], 2.5: [5.0], 3.0: [5.5], 4.0: [7.0], 5.0: [8.0], 6.0: [10.0],
             8.0: [13.0], 10.0: [16.0, 17.0], 12.0: [18.0, 19.0], 16.0: [24.0]}
# coarse pitch, for the minor diameter D1 = d - 1.0825 p of an internal thread drawn cut
PITCH = {1.6: 0.35, 2.0: 0.4, 2.5: 0.45, 3.0: 0.5, 4.0: 0.7, 5.0: 0.8, 6.0: 1.0, 8.0: 1.25, 10.0: 1.5,
         12.0: 1.75, 16.0: 2.0}
ANG = np.radians(2.0)


@dataclass
class Shape:
    kind: str                    # screw | shoulder | pin | nut | washer
    axis: np.ndarray             # axis of the part; for a screw it points out of the head
    thread: float | None         # nominal diameter, mm
    length: float | None         # screw: nominal length (under the head, or overall if countersunk)
    head: str | None             # screw: cap | button | countersunk | hex | none
    drive: str | None            # "hex socket 2.5", "hex 5.5" (outer, for a wrench), or None
    standard: str | None         # best guess from the head shape
    note: str = ""
    # the sizes each piece of evidence allows: [(what, [sizes])]; uncertain when they do not agree
    size_evidence: list = field(default_factory=list)
    size_uncertain: bool = False

    @property
    def tool(self) -> str | None:
        if self.drive and self.drive.startswith("hex socket"):
            return f"hex key {self.drive.split()[-1]} mm"
        if self.drive and self.drive.startswith("hex "):
            return "wrench"
        return None


def _axis_groups(surfs: list[Surface]):
    """Surfaces of revolution grouped by common axis line; largest total area first."""
    groups: list[dict] = []
    for s in surfs:
        if s.kind not in ("cylinder", "cone", "torus") or s.axis is None:
            continue
        a = s.axis / np.linalg.norm(s.axis)
        for g in groups:
            if abs(abs(float(a @ g["axis"])) - 1) < 1 - np.cos(ANG):
                d = s.point - g["point"]
                if np.linalg.norm(d - (d @ g["axis"]) * g["axis"]) < 0.05 + 0.002 * s.radius:
                    g["area"] += s.area
                    g["members"].append(s)
                    break
        else:
            groups.append({"axis": a, "point": s.point, "area": s.area, "members": [s]})
    return sorted(groups, key=lambda g: -g["area"])


def _hex(planes: list[tuple[Surface, float, float]], lo: float = 0.0, hi: float = np.inf):
    """Six planes parallel to the axis whose normals step by 60° and whose distances from the axis
    agree within 3 %: returns that distance (half the width across flats), or None."""
    cand = [(s, d, ang) for s, d, ang in planes if lo <= d <= hi]
    cand.sort(key=lambda x: x[1])
    for i in range(len(cand)):
        d0 = cand[i][1]
        same = [c for c in cand if abs(c[1] - d0) <= 0.03 * d0 + 0.02]
        if len(same) < 6:
            continue
        a0 = same[0][2]
        rel = [((c[2] - a0) % 360) for c in same]
        bins = {int(round(r / 60.0)) % 6 for r in rel if abs(((r % 60) + 30) % 60 - 30) < 3}
        if len(bins) == 6:
            return float(np.mean([c[1] for c in same]))
    return None


def _merge_cylinders(cyls: list[Surface], a: np.ndarray, p0: np.ndarray) -> list[Surface]:
    """Cylinders on the same axis with the same radius and side, as one surface (patches of a thread
    or a face split in two by the CAD program). Spans become relative to p0 along a."""
    out: list[Surface] = []
    for c in cyls:
        off = float((c.point - p0) @ a)
        lo, hi = (off + c.span[0], off + c.span[1]) if float(c.axis @ a) > 0 else (off - c.span[1], off - c.span[0])
        for o in out:
            if o.convex == c.convex and abs(o.radius - c.radius) <= 0.02 * c.radius + 0.01:
                o.span = (min(o.span[0], lo), max(o.span[1], hi))
                o.area += c.area
                break
        else:
            out.append(Surface("cylinder", a.copy(), p0.copy(), c.radius, c.convex, c.area, (lo, hi), c.centroid))
    return out


def nut_size(s_flat: float, hole: float) -> tuple[float, list, bool]:
    """Thread size of a nut from its width across flats and its hole. The hole may be drawn at the
    nominal diameter or at the minor diameter of the thread (an M3 nut's hole is often Ø2.46, which is
    also within 2 % of M2.5), so the hole alone is ambiguous; the width across flats is a standard
    size per thread. Take the size both allow; if they disagree, follow the flats and say so."""
    by_flats = [d for d in THREADS if min(abs(s_flat - f) for f in NUT_FLATS[d]) <= 0.06 * s_flat]
    nominal = [d for d in THREADS if abs(hole - d) <= 0.05 * d]
    minor = [d for d in THREADS if abs(hole - (d - 1.0825 * PITCH[d])) <= 0.05 * d and d not in nominal]
    by_hole = nominal + minor            # a hole at the nominal size first: that is how most CAD draws it
    evidence = [(f"across flats {s_flat:.2f} mm", by_flats), (f"hole Ø{hole:.2f} (nominal or minor diameter)", by_hole)]
    both = [d for d in by_flats if d in by_hole]
    if both:
        return both[0], evidence, len(both) > 1
    if by_flats:
        return by_flats[0], evidence, bool(by_hole)
    if by_hole:
        return by_hole[0], evidence, len(by_hole) > 1
    return _thread_from_shank(hole), evidence, True


def _thread_from_shank(dia: float) -> float:
    """Nominal thread for a modelled shank diameter: the nominal diameter itself, or the minor
    diameter (about 0.8 d) when the thread was modelled cut."""
    near = [d for d in THREADS if abs(dia - d) <= 0.12 * d]
    if near:
        return min(near, key=lambda d: abs(dia - d))
    best, score = None, np.inf
    for d in THREADS:
        s = min(abs(dia - d), 1.2 * abs(dia - 0.8 * d)) / d
        if s < score:
            best, score = d, s
    return best


why: str = ""   # why the last call to recognise returned None (for diagnostics)


def _no(reason: str):
    global why
    why = reason
    return None


def recognise(part: Part) -> Shape | None:
    surfs = part.surfaces
    if not surfs or part.solids > 2:      # a bearing or a cage of rollers is many solids
        return _no("no faces, or many solids")
    total = sum(s.area for s in surfs)
    groups = _axis_groups(surfs)
    if not groups or total <= 0:
        return _no("no surface of revolution")
    g = groups[0]
    a, p0 = g["axis"], g["point"]
    # gather every surface of revolution on this axis line, with a looser tolerance than the grouping
    # (a modelled thread is cut into many patches whose axes wander by a few hundredths)
    members = []
    for x in surfs:
        if x.kind in ("cylinder", "cone", "torus") and x.axis is not None and abs(abs(float(x.axis @ a)) - 1) < 1 - np.cos(ANG):
            d = x.point - p0
            if np.linalg.norm(d - (d @ a) * a) < 0.15 + 0.01 * x.radius:
                members.append(x)
    g = {"axis": a, "point": p0, "area": sum(x.area for x in members), "members": members}
    # how much of the surface belongs to this axis: surfaces of revolution about it, planes normal to
    # it, planes parallel to it (flats of a nut or hex head, walls of a socket), spheres on it
    rev = g["area"]
    global why
    why = ""
    perp, par, sph, other = 0.0, [], 0.0, 0.0
    for s in surfs:
        if s.kind == "plane":
            c = abs(float(s.axis @ a))
            if c > 1 - 1e-3:
                perp += s.area
            elif c < 2e-2:
                r = s.centroid - p0
                r = r - (r @ a) * a
                d = abs(float((s.centroid - p0) @ s.axis))
                u = np.cross(a, [1, 0, 0] if abs(a[0]) < 0.9 else [0, 1, 0])
                u /= np.linalg.norm(u)
                v = np.cross(a, u)
                ang = np.degrees(np.arctan2(s.axis @ v, s.axis @ u))
                par.append((s, d, ang))
        elif s.kind == "sphere":
            r = s.point - p0
            if np.linalg.norm(r - (r @ a) * a) < 0.1:
                sph += s.area
        elif s.kind == "other":
            # a modelled thread is a helical free-form face: wrapped round the axis, so its centre
            # of area lies on it
            r = s.centroid - p0
            if np.linalg.norm(r - (r @ a) * a) < 0.1 + 0.05 * np.sqrt(s.area):
                other += s.area
    par_area = sum(x[0].area for x in par)
    # the rest (the faceted bottom of a hex socket, small fillets, the run-out of a thread) at most 10 %
    if (rev + perp + sph + par_area + other) / total < 0.9 or other > 0.7 * total:
        return _no(f"not a solid of revolution ({(rev + perp + sph + par_area + other) / total:.2f} of the area)")
    v = part.mesh.vertices
    t = (v - p0) @ a
    radial = np.linalg.norm((v - p0) - np.outer(t, a), axis=1)
    R, tlo, thi = float(radial.max()), float(t.min()), float(t.max())
    L = thi - tlo
    cyl = _merge_cylinders([s for s in g["members"] if s.kind == "cylinder"], a, p0)
    holes = [s for s in cyl if not s.convex]
    shafts = [s for s in cyl if s.convex]
    def span(s):  # a member's extent along the main axis, measured from p0
        off = float((s.point - p0) @ a)
        lo, hi = s.span
        return (off + lo, off + hi) if float(s.axis @ a) > 0 else (off - hi, off - lo)
    # a hole through: concave cylinders and cones (chamfers, countersinks) on the axis covering its length
    inner = sorted(span(x) for x in g["members"] if not x.convex and x.kind in ("cylinder", "cone"))
    covered, reach = 0.0, -np.inf
    for lo, hi in inner:
        lo = max(lo, reach)
        if hi > lo:
            covered += hi - lo
            reach = hi
    through = holes if holes and covered >= 0.9 * L - 0.05 else []
    outer_hex = _hex(par, lo=0.8 * R * np.cos(np.radians(30)) - 0.05)

    # nut: hexagonal outside, a hole through, not long
    if outer_hex and through:
        s_flat = 2 * outer_hex
        r_hole = min(h.radius for h in through)
        if L <= 1.3 * s_flat and r_hole < outer_hex:
            thread, evidence, uncertain = nut_size(s_flat, 2 * r_hole)
            return Shape("nut", a, thread, None, None, f"hex {s_flat:.3g}", None,
                         f"across flats {s_flat:.2f} mm, hole Ø{2 * r_hole:.2f}, height {L:.2f}",
                         evidence, uncertain)
    # washer: a thin ring with a hole through
    outer = [s for s in shafts if abs(s.radius - R) < 0.05 * R]
    if through and outer and not outer_hex:
        r_in = min(h.radius for h in through)
        # a fastener washer fits a screw up to M16; a larger thin ring is a spacer or a bearing washer
        # proportions of plain, large and fender washers and shims (ISO 7089/7093, DIN 988):
        # outer/inner diameter 1.5 to 3.2, thickness at least 6 % of the outer diameter
        if 2 * r_in <= 17.5 and 1.5 <= R / r_in <= 3.2 and 0.12 * R <= L <= 0.35 * R:
            return Shape("washer", a, _thread_from_shank(2 * r_in * 0.92), None, None, None, None,
                         f"Ø{2 * R:.2f}/Ø{2 * r_in:.2f} × {L:.2f}")
    if through or not shafts:
        return _no("hole through or no shaft, and not a nut or washer")
    # screw: a shank and a head at one end, larger than the shank
    body = [s for s in shafts if s.radius < 0.8 * R] or shafts   # not the head
    longest = max(span(s)[1] - span(s)[0] for s in body)
    # the shank: the thickest cylinder along most of the body (with a modelled thread, the crests
    # rather than the core), and for equal radii the one with most area
    shank = max((s for s in body if span(s)[1] - span(s)[0] >= 0.5 * longest), key=lambda s: (round(s.radius, 2), s.area))
    r_s = shank.radius
    slo, shi = span(shank)
    # the head is the end beyond the shank that reaches furthest out from the axis
    r_hi = float(radial[t > shi - 0.05].max()) if np.any(t > shi - 0.05) else 0.0
    r_lo = float(radial[t < slo + 0.05].max()) if np.any(t < slo + 0.05) else 0.0
    head_side = 1.0 if r_hi > r_lo else -1.0
    head_len = (thi - shi) if head_side > 0 else (slo - tlo)
    if R < 1.25 * r_s or R > 1.4 * 2 * r_s or L > 30 * r_s or 2 * r_s > 17:
        return _no(f"no head, or not proportioned like a screw (R {R:.2f}, shank r {r_s:.2f}, L {L:.2f})")
    # a shoulder screw: a second, thinner cylinder on the far side of the shank (the thread)
    thinner = [s for s in shafts if s.radius < 0.95 * r_s and s is not shank and
               ((span(s)[1] <= slo + 0.05) if head_side > 0 else (span(s)[0] >= shi - 0.05))]
    tip_len = sum(span(s)[1] - span(s)[0] for s in thinner)
    head_region = (lambda s: span(s)[0] >= shi - 0.05) if head_side > 0 else (lambda s: span(s)[1] <= slo + 0.05)
    head_surfs = [s for s in g["members"] if head_region(s)]
    cones = [s for s in head_surfs if s.kind == "cone"]
    kind_head = "cap"
    if _hex(par, lo=1.1 * r_s, hi=R + 0.05) and abs((_hex(par, lo=1.1 * r_s, hi=R + 0.05) or 0) - R * np.cos(np.radians(30))) < 0.1 * R:
        kind_head = "hex"
    elif any(abs(np.degrees(c.radius) - 45) < 5 and c.convex for c in cones) and head_len < 0.75 * R:
        kind_head = "countersunk"
    elif sph > 0.15 * total or any(s.kind == "torus" and s.convex and s.area > 0.15 * total for s in head_surfs):
        kind_head = "button"
    socket = _hex(par, lo=0.2 * r_s, hi=r_s * 1.4)
    drive = f"hex socket {round(2 * socket * 2) / 2:g}" if socket and kind_head != "hex" else None
    if kind_head == "hex":
        drive = f"hex {2 * _hex(par, lo=1.1 * r_s, hi=R + 0.05):.3g}"
    if thinner and (shi - slo) >= 1.5 * r_s and tip_len >= 0.6 * max(s.radius for s in thinner):
        return Shape("shoulder", a * head_side, _thread_from_shank(2 * max(s.radius for s in thinner)),
                     round(shi - slo, 2), kind_head, drive, None,
                     f"shoulder Ø{2 * r_s:.2f} × {shi - slo:.2f}, thread side {tip_len:.2f}")
    d = _thread_from_shank(2 * r_s)
    length = L if kind_head == "countersunk" else L - head_len
    if drive is None and kind_head != "countersunk":
        # a headed shaft with nothing to turn it by: a pin (or a screw drawn without its socket,
        # which only its name can tell)
        return Shape("pin", a * head_side, d, round(float(length), 2), kind_head, None, None,
                     f"shaft Ø{2 * r_s:.2f}, head Ø{2 * R:.2f} × {head_len:.2f}, no drive")
    std = {"cap": "ISO 4762", "button": "ISO 7380", "countersunk": "ISO 10642", "hex": "ISO 4017"}[kind_head]
    if kind_head == "cap" and R < 0.6 * d:     # a low head: not a socket head cap screw
        std = None
    return Shape("screw", a * head_side, d, round(float(length), 2), kind_head, drive, std,
                 f"shank Ø{2 * r_s:.2f}, head Ø{2 * R:.2f} × {head_len:.2f}")
