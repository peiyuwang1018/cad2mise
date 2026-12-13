r"""M2: check an assembly sequence step by step, the way forward planning will use it.

    cad2mise-check FILE.step --config CFG --plan OUT/assembly_plan.json   # replay a plan
    cad2mise-check FILE.step --config CFG --sequence SEQ.yaml -o OUT      # replay a hand-written order

A step puts one part (an item that is not a fastener) into the state S of what is already
assembled, together with the fasteners that can go in once it is there. For every step:

insert     Is there a straight direction along which the part reaches its place without running
           into anything in S? If the part has a preferred direction (the axis of the screws that
           clamp it, from the head side; the open side of a pin or a sleeve) and that direction is
           blocked, the step is flagged even when some other direction is free: that is how the
           rail of the gripper ended up sliding in from the side.
connect    Does the part touch something in S? Otherwise it floats.
hold       Once the step's fasteners are in, is the part tied to the base? Rigidly (screwed,
           pressed, glued), or through a joint that is meant to move (pin, rail). If neither, can it
           rest under gravity until it is fixed (a linear programme over the contact forces, with
           friction), with the work turned so that the part goes in from above?
tool       Can the tool reach every fastener of the step? Graded: easy (straight hex key, socket or
           open-end wrench), limited (ball-end key at an angle, short arm only, pliers from the
           side), impossible.
lookahead  After the step, can every part and fastener still to come get in, and can its tool
           still reach it? Straight-line blocking and tool space only grow as S grows, so a part
           that cannot get in now never will.

Fasteners join the first step after which everything they clamp is in place (a nut after its
screw or pin). Results go to check.json; with --sequence a plan file for the step player is
written as well.
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import pickle
import re
import shutil
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import trimesh

from .blocking import BlockingAnalyzer, candidate_directions, screw_axis
from .relations import analyse, annotate, contact_freedom, is_cylindrical, screw_chain
from .semantics import Item, build_items, reconcile_size
from .step_io import read_step

SCHEMA = "cad2mise/check"
VERSION = "0.2-m3.7"
ANGLE_OK = np.radians(15)          # a free direction this close to the preferred one counts as it
RIGID = {"threaded", "press", "bonded"}
MOTION = {"revolute", "prismatic"}
FRICTION = 0.3
PRELOAD = 2.0                      # contact normal forces may add up to this many times the weight
KEY_EASY, KEY_SHORT = 40.0, 12.0   # mm of straight clearance for a hex key: long arm / short arm only
TILT = np.radians(25)              # ball-end hex key
WRENCH_REACH, PLIERS_REACH = 40.0, 20.0
TWO_STAGE = (3.0, 8.0, 15.0)       # mm a part may move out of its seat before it turns aside
GRADE = {"easy": 0, "limited": 1, "impossible": 2}
GRADE_ZH = {"easy": "顺手", "limited": "受限", "impossible": "不能"}


def natural(s: str):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s)]


def short(iid: str) -> str:
    return iid.split("/")[-1] if "/" in iid else iid


def dir_label(d) -> str:
    d = np.asarray(d, float)
    for k, name in enumerate("xyz"):
        if abs(abs(d[k]) - 1) < 1e-3:
            return ("+" if d[k] > 0 else "−") + name
    return "(" + ", ".join(f"{c:.2f}" for c in d) + ")"


def _T(v) -> np.ndarray | None:
    """A configuration entry as a 4x4 transform: None, a translation vector, or a matrix."""
    if v is None:
        return None
    v = np.asarray(v, float)
    return _translate(v) if v.shape == (3,) else v


def _translate(v) -> np.ndarray:
    T = np.eye(4)
    T[:3, 3] = v
    return T


def _rotate(axis: np.ndarray, point: np.ndarray, angle: float) -> np.ndarray:
    a = axis / np.linalg.norm(axis)
    K = np.array([[0, -a[2], a[1]], [a[2], 0, -a[0]], [-a[1], a[0], 0]])
    R = np.eye(3) + np.sin(angle) * K + (1 - np.cos(angle)) * K @ K
    T = np.eye(4)
    T[:3, :3] = R
    T[:3, 3] = point - R @ point
    return T


def _apply(T: np.ndarray, pts: np.ndarray) -> np.ndarray:
    return pts @ T[:3, :3].T + T[:3, 3]


def dirs_text(dirs) -> tuple[str, str]:
    """Axis directions by name, the rest only counted: a list of tilted vectors helps nobody."""
    named = [dir_label(d) for d in dirs if dir_label(d)[0] in "+−"]
    rest = len(dirs) - len(named)
    zh = ", ".join(named) + (f"{'等 ' if named else ''}{rest} 个斜向" if rest else "")
    en = ", ".join(named) + (f"{' and ' if named else ''}{rest} oblique" if rest else "")
    return zh, en


def _angle(a, b) -> float:
    return float(np.arccos(np.clip(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b)), -1, 1)))


def _basis(d: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    u = np.cross(d, [1, 0, 0] if abs(d[0]) < 0.9 else [0, 1, 0])
    u /= np.linalg.norm(u)
    return u, np.cross(d, u)


# --------------------------------------------------------------------------------------------- world

@dataclass
class World:
    """Everything the checks need that does not depend on the sequence."""

    items: list[Item]
    rel: dict
    analyzer: BlockingAnalyzer
    base: int
    source: Path
    touch: dict = field(init=False)
    solid: list[int] = field(init=False)
    needs: dict = field(init=False)          # fastener -> items that must be in place first
    fastener_axis: dict = field(init=False)  # fastener -> (removal direction, head/top point)
    preferred: dict = field(init=False)      # solid item -> (preferred removal direction, reason)
    nuts_on: dict = field(init=False)        # screw or pin -> nuts on it

    def __post_init__(self):
        items, touch = self.items, self.rel["touch"]
        self.touch = touch
        self.ids = [it.id for it in items]
        self.solid = [k for k, it in enumerate(items) if it.kind != "fastener"]
        self.nuts_on = defaultdict(list)
        self.needs, self.fastener_axis, chains = {}, {}, {}
        for k, it in enumerate(items):
            if it.kind != "fastener" or it.fastener.type != "screw":
                continue
            chain = [j for j, _ in screw_chain(items, touch, k)]
            chains[k] = chain
            self.needs[k] = set(chain) or {j for j in touch[k] if items[j].kind != "fastener"}
            ax, head, _ = screw_axis(it.mesh, it.axes)
            self.fastener_axis[k] = (ax, head)
        for k, it in enumerate(items):
            if it.kind != "fastener" or it.fastener.type == "screw":
                continue
            on = [j for j in touch[k] if (items[j].kind == "fastener" and items[j].fastener.type == "screw")
                  or self.role(j) == "pin"]
            for j in on:
                self.nuts_on[j].append(k)
                # a nut and the screw it sits on share a thread: one more piece of size evidence
                if (it.fastener.type == "nut" and items[j].kind == "fastener" and items[j].fastener.thread):
                    reconcile_size(it.fastener, f"on {items[j].label}", [items[j].fastener.thread])
            self.needs[k] = set(on) | {j for j in touch[k] if items[j].kind != "fastener"}
            carrier = on[0] if on else None
            if carrier is not None:
                ax = self.head_axis(carrier)
                self.fastener_axis[k] = (-ax, items[k].mesh.centroid)  # a nut leaves towards the tip
            else:
                a = it.axes[0] if it.axes else np.array([0, 0, 1.0])
                self.fastener_axis[k] = (a / np.linalg.norm(a), items[k].mesh.centroid)
        self.chains = chains
        self._bcache: dict = {}
        self.embedded = self._embedded()
        # parts pressed or melted into a part go in with it, prepared on the bench first
        self.children: dict[int, list[int]] = defaultdict(list)
        for k, (host, _, _) in self.embedded.items():
            if k not in getattr(self, "_belt_like", set()):
                self.children[host].append(k)
        self.belts = self._belts()
        for b in self.belts:      # a belt overlapping its pulley's teeth is not pressed into it, nor anything into it
            for host in list(self.children):
                if b in self.children[host]:
                    self.children[host].remove(b)
            for c in self.children.pop(b, []):
                self.embedded.pop(c, None)
            self.embedded.pop(b, None)
        self.child_of = {k: h for h, ks in self.children.items() for k in ks}
        self.clashes = self._clashes()
        self.preferred = self._preferred()
        # joints by pair
        self.pair_joints = defaultdict(list)
        for j in self.rel["joints"]:
            self.pair_joints[frozenset((j.a, j.b))].append(j)

    def _embedded(self) -> dict:
        """Small parts that overlap the part they sit in (interference fit): heat-set inserts, pressed
        bearings and bushings. They go in along their axis and the host does not count as an
        obstacle in that direction: pressing or melting them in is the point.
        Returns {part: (host, axis or None, overlap fraction)}."""
        out = {}
        for k in self.solid:
            mk = self.items[k].mesh
            if k == self.base or mk.volume <= 0:
                continue
            pts = self.analyzer.points[k]
            for j in self.touch[k]:
                if j == k or self.items[j].kind == "fastener" or self.items[j].volume <= 2 * self.items[k].volume:
                    continue
                if self.role(j) == "pin" or self.items[j].shape is not None:
                    continue          # a cage threaded on a pin is not pressed into it
                mj = self.items[j].mesh
                lo, hi = mj.bounds
                sel = np.all((pts >= lo) & (pts <= hi), axis=1)
                if not sel.any():
                    continue
                try:   # ray parity; reliable enough on printed parts that are not quite watertight
                    inside = mj.contains(pts[sel])
                except Exception:
                    continue
                frac = float(inside.sum()) / len(pts)
                if frac > 0.01:
                    axes = self.items[k].axes
                    a = None
                    if axes:
                        cyl = [c for p in self.items[k].parts for c in p.cylinders]
                        if cyl:
                            best = max(cyl, key=lambda c: c.area)
                            a = best.axis / np.linalg.norm(best.axis)
                    if k not in out or frac > out[k][2]:
                        out[k] = (j, a, frac)
        # a sleeve found pressed into a bigger part (a bushing modelled line on line, with no overlap to
        # see) is prepared in its host just the same. Bought bearings stay separate (seen line on line
        # they may be a slip fit, and a housing cap must still wait for them)
        for jt in self.rel["joints"]:
            if jt.type != "press":
                continue
            for k, j in ((jt.a, jt.b), (jt.b, jt.a)):
                if (k in out or k == self.base or self.role(k) != "sleeve" or self.items[k].kind == "purchased"
                        or self.items[j].kind == "fastener" or self.items[j].volume <= 2 * self.items[k].volume):
                    continue
                cyl = [c for p in self.items[k].parts for c in p.cylinders]
                a = None
                if cyl:
                    best = max(cyl, key=lambda c: c.area)
                    a = best.axis / np.linalg.norm(best.axis)
                out[k] = (j, a, 0.0)
        return out

    def _belts(self) -> dict:
        """Closed belts: a thin part that wraps two or more parts turning on parallel axes (pulleys).
        A belt is not a rigid body: it is slipped over the pulleys once they are all in place.
        Returns {belt: [pulleys]}."""
        def main_axis(j):
            cyl = [c for p in self.items[j].parts for c in p.cylinders]
            if not cyl:
                return None
            c = max(cyl, key=lambda c: c.area)
            return c.axis / np.linalg.norm(c.axis), c.point
        out = {}
        for k in self.solid:
            m = self.items[k].mesh
            if m.area <= 0 or k == self.base or len(self.items[k].parts) != 1 or self.items[k].parts[0].solids != 1:
                continue
            thickness = 2 * abs(m.volume) / m.area
            if thickness > 3.0 or m.euler_number != 0:      # thin, and a single loop (one hole through)
                continue
            pulleys = []
            for j in self.touch[k]:
                if self.items[j].kind == "fastener":
                    continue
                ax = main_axis(j)
                if ax is not None:
                    pulleys.append((j, ax))
            if len(pulleys) < 2:
                continue
            a0 = pulleys[0][1][0]
            par = [(j, ax) for j, ax in pulleys if abs(abs(float(ax[0] @ a0)) - 1) < 0.01]
            if len(par) < 2:
                continue
            # the belt surrounds each pulley axis: in the plane normal to the axis, every pulley centre
            # lies inside the belt's outline (its bounding box in that plane)
            u = np.cross(a0, [1, 0, 0] if abs(a0[0]) < 0.9 else [0, 1, 0])
            u /= np.linalg.norm(u)
            v = np.cross(a0, u)
            P = m.vertices
            pu, pv = P @ u, P @ v
            inside = [(j, pt) for j, (a, pt) in par
                      if pu.min() < pt @ u < pu.max() and pv.min() < pt @ v < pv.max()]
            # at least two different axes, well apart: a belt runs between pulleys, a ring sits on one
            centres = [np.array([pt @ u, pt @ v]) for _, pt in inside]
            apart = any(np.linalg.norm(c1 - c2) > 10.0 for i, c1 in enumerate(centres) for c2 in centres[i + 1:])
            # and it is wide along the axis only a little compared with how far it runs
            width = float(np.ptp(P @ a0))
            span = max(float(np.ptp(pu)), float(np.ptp(pv)))
            if len(inside) >= 2 and apart and width < 0.5 * span:
                out[k] = sorted(j for j, _ in inside)
                self.belt_axis = getattr(self, "belt_axis", {})
                self.belt_axis[k] = a0
        return out

    def belt_way(self, k: int, S: set[int]) -> tuple[np.ndarray | None, list[int]]:
        """A belt is a flexible loop: it is laid round its pulleys one by one, each time slipped over
        that pulley's end along its axis, from either side. So every pulley already in place needs
        one open end. What
        turns with a pulley or carries it (a shaft, bearings: parts on its axis clearly smaller
        than it) does not close an end, nor do the other pulleys; a flange or cover on its axis, a
        housing round it, or a plate across its end does. Returns the side the first pulley is
        reached from (or None) and what closes the worst pulley."""
        a = self.belt_axis[k]
        pulleys = list(self.belts[k])
        first, worst = None, []
        # a pulley not in yet is no constraint: the belt goes round it on the bench, or the pulley goes
        # in through the loop
        for p in [q for q in pulleys if q in S]:
            mp = self.items[p].mesh
            c = mp.centroid
            r_p = float(np.linalg.norm((mp.vertices - c) - np.outer((mp.vertices - c) @ a, a), axis=1).max())
            others = []
            for j in S:
                if j in pulleys or self.items[j].kind == "fastener":
                    continue
                v = self.items[j].mesh.vertices - c
                r_j = float(np.linalg.norm(v - np.outer(v @ a, a), axis=1).max())
                coax = any(abs(abs(float(cy.axis @ a) / np.linalg.norm(cy.axis)) - 1) < 1e-3
                           and np.linalg.norm((cy.point - c) - ((cy.point - c) @ a) * a) < 0.5
                           for part in self.items[j].parts for cy in part.cylinders)
                if coax and r_j < r_p - 1.0:      # clearly smaller: the belt stretches over it
                    continue
                others.append(j)
            sides = []
            for d in (a, -a):
                bl = self.blockers(p, others, d)
                if not bl:
                    sides.append(d)
                    break
                if not worst or len(bl) < len(worst):
                    worst = bl
            if not sides:
                return None, worst
            if first is None:
                first = sides[0]
        return first, []

    def _clashes(self) -> set:
        """Pairs of screws that overlap each other in the CAD (any real overlap: two screws cannot
        share material): a modelling clash, reported, but not treated as one screw blocking the
        other."""
        out = set()
        fs = [f for f in self.needs if self.items[f].fastener.type == "screw"]
        for i, a in enumerate(fs):
            for b in fs[i + 1:]:
                if b not in self.touch[a]:
                    continue
                try:
                    frac = max(float(self.items[a].mesh.contains(self.analyzer.points[b]).mean()),
                               float(self.items[b].mesh.contains(self.analyzer.points[a]).mean()))
                except Exception:
                    continue
                if frac > 0.005:
                    out.add(frozenset((a, b)))
        return out

    def shaft_group_of(self, r: int) -> list[int] | None:
        """The shaft assembly (shaft and the parts on it) that part r belongs to, if any."""
        if not hasattr(self, "_shaft_groups"):
            from .forward import shaft_assemblies
            self._shaft_groups = {}
            for g in shaft_assemblies(self, set(self.solid)):
                for m in g:
                    self._shaft_groups.setdefault(m, g)
        return self._shaft_groups.get(r)

    def role(self, k: int) -> str | None:
        return self.rel["roles"].get(k)

    def head_axis(self, k: int) -> np.ndarray:
        if k in self.fastener_axis and self.items[k].kind == "fastener":
            return self.fastener_axis[k][0]
        return screw_axis(self.items[k].mesh, self.items[k].axes)[0]

    def _preferred(self) -> dict:
        """Preferred removal direction of a part: out of the heads of the screws that clamp it, the
        head side of a pin, or the side of its seat a sleeve or ring can leave by."""
        out = {}
        votes = defaultdict(list)
        for k, chain in self.chains.items():
            if chain:
                votes[chain[0]].append(self.fastener_axis[k][0])
        for i, axes in votes.items():
            groups: list[list[np.ndarray]] = []
            for a in axes:
                for g in groups:
                    if _angle(a, g[0]) < ANGLE_OK:
                        g.append(a)
                        break
                else:
                    groups.append([a])
            best = max(groups, key=len)
            d = np.mean(best, axis=0)
            out[i] = (d / np.linalg.norm(d), f"axis of the {len(best)} screw(s) that clamp it, head side")
        # a part pressed or melted into another goes in from the open side of its hole
        for k, (host, a, _) in self.embedded.items():
            if a is None:
                continue
            free = [s * a for s in (1, -1) if not self.blocked(k, host, s * a, max_len=0.5)]
            if len(free) == 1:
                out[k] = (free[0], "pressed or heat-set in: the open side of its hole")
        for ag in self.rel["axis_groups"]:
            a = np.array(ag["axis"], float)
            for m in ag["members"]:
                if m in out:
                    continue
                if self.role(m) == "pin":
                    out[m] = (self.head_axis(m), "pin: head side")
                    continue
                # everything it touches, not only the parts it fits in: a seat may be a plain face
                hosts = [h for h in self.touch[m] if self.items[h].kind != "fastener" and h != m]
                free = [s * a for s in (1, -1) if not any(self.blocked(m, h, s * a) for h in hosts)]
                if len(free) == 1:
                    out[m] = (free[0], "the open side of its seat")
        return out

    def directions(self, k: int) -> list[np.ndarray]:
        dirs = candidate_directions(self.items[k].axes)
        if k in self.preferred:
            p = self.preferred[k][0]
            if all(_angle(p, d) > np.radians(3) for d in dirs):
                dirs.append(p)
        return dirs

    def _enters_pts(self, pts: np.ndarray, dst: int, d: np.ndarray, max_len: float | None = None) -> int:
        """Rays from pts (in dst's frame) along d that enter dst, within max_len."""
        an = self.analyzer
        lo, hi = an.bounds[dst]
        u, v = _basis(d)
        cj = np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])
        pu, pv = pts @ u, pts @ v
        keep = ((pu >= (cj @ u).min() - 1e-6) & (pu <= (cj @ u).max() + 1e-6)
                & (pv >= (cj @ v).min() - 1e-6) & (pv <= (cj @ v).max() + 1e-6) & (pts @ d <= (cj @ d).max() + 1e-6))
        pts = pts[keep]
        if len(pts) == 0:
            return 0
        mesh = an.meshes[dst]
        origins = pts - an.eps * d
        tri, ray, loc = mesh.ray.intersects_id(origins, np.repeat(d[None, :], len(pts), axis=0),
                                               multiple_hits=True, return_locations=True)
        if len(tri) == 0:
            return 0
        sel = mesh.face_normals[tri] @ d < -an.cos_enter
        if max_len is not None:
            sel &= np.einsum("ij,j->i", loc - origins[ray], d) <= max_len + an.eps
        return len(np.unique(ray[sel]))

    def blocked(self, i: int, j: int, d: np.ndarray, cfg: dict | None = None, max_len: float | None = None) -> bool:
        """Does i, moved along d (at most max_len), run into j? Parts may be moved by cfg (item ->
        4x4 transform). Stricter than BlockingAnalyzer.blocked: a handful of entering rays (under
        1 % of the samples) are slivers of a tight fit in the tessellation, not a collision."""
        Ti, Tj = _T(cfg.get(i) if cfg else None), _T(cfg.get(j) if cfg else None)
        moved = Ti is not None or Tj is not None
        Ti = np.eye(4) if Ti is None else Ti
        Tj = np.eye(4) if Tj is None else Tj
        M = np.linalg.inv(Tj) @ Ti
        key = (i, j, tuple(np.round(d, 4)), max_len, tuple(np.round(M, 3).ravel()) if moved else None)
        hit = self._bcache.get(key)
        if hit is not None:
            return hit
        an = self.analyzer
        if not moved and not an.blocked(i, j, d):
            hit = False
        elif max_len is not None and not self.blocked(i, j, d, cfg):
            hit = False
        else:
            Mr = np.linalg.inv(M)
            fwd = self._enters_pts(_apply(M, an.points[i]), j, np.linalg.inv(Tj)[:3, :3] @ d, max_len)
            rev = self._enters_pts(_apply(Mr, an.points[j]), i, np.linalg.inv(Ti)[:3, :3] @ -d, max_len)
            hit = (fwd >= max(an.min_hits, 0.01 * len(an.points[i]))
                   or rev >= max(an.min_hits, 0.01 * len(an.points[j])))
        self._bcache[key] = hit
        return hit

    def blockers(self, k: int, others, d: np.ndarray, cfg: dict | None = None) -> list[int]:
        skip = self._embed_skip(k, d)
        clash = getattr(self, "clashes", set())
        belts = getattr(self, "belts", {})
        # a belt in place is a slack loop: it is pushed aside, it does not stop a part
        return [j for j in others if j != k and j != skip and frozenset((k, j)) not in clash
                and j not in belts and self.blocked(k, j, d, cfg)]

    def _embed_skip(self, k: int, d: np.ndarray) -> int | None:
        """The host of an embedded part, when d is the part's own axis (or it has none)."""
        e = self.embedded.get(k) if hasattr(self, "embedded") else None
        if e is None:
            return None
        host, a, _ = e
        if a is None or abs(float(np.dot(a, d))) > np.cos(ANGLE_OK):
            return host
        return None

    def blocked_short(self, i: int, j: int, d: np.ndarray, length: float, cfg: dict | None = None) -> bool:
        return self.blocked(i, j, d, cfg, max_len=length)

    def two_stage(self, k: int, state, d: np.ndarray, cfg: dict | None = None):
        """Can k leave its place along d by a short distance, and from there along some other
        direction? Returns (distance, second direction) or None. Covers parts that sit in a seat
        while something lies further out on the same line (the other finger, a fork)."""
        skip = self._embed_skip(k, d)
        others = [j for j in state if j != k and j != skip]
        for dist in TWO_STAGE:
            if any(self.blocked_short(k, j, d, dist, cfg) for j in others):
                continue
            cfg2 = dict(cfg or {})
            cfg2[k] = _translate(dist * d) @ (_T(cfg2.get(k)) if cfg2.get(k) is not None else np.eye(4))
            for e in self.directions(k):
                if np.dot(e, d) < -0.5:
                    continue
                if not any(self.blocked(k, j, e, cfg2) for j in others):
                    return dist, e
        return None

    def can_go(self, k: int, state, cfg: dict | None = None, dirs=None) -> bool:
        dirs = dirs or self.directions(k)
        if any(not self.blockers(k, state, d, cfg) for d in dirs):
            return True
        return any(self.two_stage(k, state, d, cfg) for d in dirs)

    def motion_axis(self, j) -> tuple[np.ndarray, np.ndarray] | None:
        """Axis and a point on it for a revolute or prismatic joint."""
        if j.axis and j.type == "prismatic":
            return np.array(j.axis, float), self.items[j.a].mesh.centroid
        if j.type == "revolute":
            if j.axis:
                pins = [e for e in j.elements if self.role(e) == "pin"] or [e for e in j.elements if self.items[e].kind != "fastener"]
                pt = self.items[pins[0]].mesh.centroid if pins else self.items[j.b].mesh.centroid
                return np.array(j.axis, float), pt
            for unit in (j.a, j.b):  # a bought unit with a turning member (servo and horn)
                parts = self.items[unit].parts
                for x in range(len(parts)):
                    for y in range(x + 1, len(parts)):
                        free = contact_freedom(parts[x].mesh, parts[y].mesh)
                        if len(free) == 1 and is_cylindrical(parts[x].mesh, parts[y].mesh, free[0]):
                            small = min((parts[x], parts[y]), key=lambda p: abs(p.mesh.volume))
                            return free[0], small.mesh.centroid
            # a horn: the screws that hold the turning part sit around the output axis
            screws = [e for o in self.pair_joints[frozenset((j.a, j.b))] if o.type == "threaded"
                      for e in o.elements if e in self.fastener_axis and self.items[e].fastener.type == "screw"]
            if len(screws) >= 3:
                axes = np.array([self.fastener_axis[e][0] for e in screws])
                heads = np.array([self.fastener_axis[e][1] for e in screws])
                a = axes.mean(axis=0)
                return a / np.linalg.norm(a), heads.mean(axis=0)
        return None

    def motion_clusters(self, S: set[int]) -> list[dict]:
        """Groups of parts in S that a joint lets move together: a slide on its rail, a crank on the
        servo, a link on its pin, with everything rigidly fixed to the moving side and the fasteners
        between them. Closed loops are not followed: each joint is moved on its own."""
        status = tie_status(self, S)
        out, seen = [], set()
        for j in self.rel["joints"]:
            if j.type not in MOTION or not _joint_complete(self, j, S):
                continue
            if j.type == "prismatic":
                start, other = j.a, j.b
            else:
                ends = [x for x in (j.a, j.b) if status.get(x) != "fixed"] or [j.b]
                start = ends[0] if len(ends) == 1 else min(ends, key=lambda x: self.items[x].volume)
                other = j.a if start == j.b else j.b
            key = (start, j.type)
            if key in seen:
                continue
            ax = self.motion_axis(j)
            if ax is None:
                continue
            seen.add(key)
            cl, stack = {start}, [start]
            while stack:
                x = stack.pop()
                for pair, js in self.pair_joints.items():
                    if x not in pair or len(pair) != 2:
                        continue
                    (y,) = pair - {x}
                    if y in cl or y not in S or y in (other, self.base):
                        continue
                    if any(o.type in MOTION for o in js):
                        continue
                    if any(o.type in RIGID and _joint_complete(self, o, S) for o in js):
                        cl.add(y)
                        stack.append(y)
            cl |= {f for f in S if self.items[f].kind == "fastener" and self.needs.get(f) and self.needs[f] <= cl}
            out.append({"items": cl, "type": j.type, "axis": ax[0], "point": ax[1], "main": start})
        return out


def _config(path: str | None) -> dict:
    if not path:
        return {}
    import yaml
    return yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}


def load_world(step: str, config: dict, contact_tol: float = 0.2, cache_dir: str | Path | None = None,
               samples: int = 2000) -> World:
    """Read the STEP file, build items and the relation graph; cached by file and config content."""
    key = hashlib.sha256(Path(step).read_bytes() + json.dumps(config, sort_keys=True).encode()
                         + f"{contact_tol}|{VERSION}".encode()).hexdigest()[:16]
    cache = Path(cache_dir or Path(step).parent) / f".cad2mise-world-{key}.pkl"
    if cache.exists():
        items, rel = pickle.loads(cache.read_bytes())
        for it in items:  # spatial indexes (rtree) do not survive pickling; let trimesh rebuild them
            for m in [it.mesh] + [p.mesh for p in it.parts]:
                m._cache.clear()
    else:
        parts = read_step(step, split=config.get("split", []))
        only = config.get("only", [])
        if only:
            parts = [p for p in parts if any(fnmatch.fnmatch(p.id, pat) for pat in only)]
        items = build_items(parts, config.get("unit", []), contact_tol)
        rel = annotate(analyse(items, contact_tol), items, config)
        try:
            cache.write_bytes(pickle.dumps((items, rel)))
        except OSError:
            pass
    base = config.get("base")
    nf = [k for k, it in enumerate(items) if it.kind != "fastener"]
    if base:
        cand = [k for k in nf if items[k].id == base or items[k].label == base]
        if not cand:
            raise ValueError(f"base {base!r} not found")
        b = cand[0]
    else:
        z0 = min(items[k].mesh.bounds[0][2] for k in nf)
        b = max((k for k in nf if items[k].mesh.bounds[0][2] < z0 + 1.0), key=lambda k: items[k].volume)
    fast = type(trimesh.creation.box().ray)  # Embree when embreex is installed, else trimesh's own
    for it in items:  # meshes from the cache keep the intersector they were pickled with
        for m in [it.mesh] + [p.mesh for p in it.parts]:
            if type(m.ray) is not fast:
                m.ray = fast(m)
    analyzer = BlockingAnalyzer([it.mesh for it in items], samples=samples)
    return World(items, rel, analyzer, b, Path(step))


# --------------------------------------------------------------------------------------------- checks

# What each check rests on. L0: topology and the relation graph; L1: sampled rays, the stability
# linear programme, a sampled tool model (fast screening, sensitive to sampling); L2: exact B-rep
# checks (verify.py); L3: a physical trial. A negative L1 result on tool access is not proof.
EVIDENCE = {
    "insert": ("L1", "straight translations along the candidate directions (axes, faces, the preferred "
                     "direction), two-stage paths 3/8/15 mm, mechanism moves; rays from sampled surfaces"),
    "connect": ("L0", "contacts and fasteners in the relation graph"),
    "fastener": ("L1", "fastener path along its axis, or sideways for a nut or washer; rays"),
    "tool": ("L1", "tool modelled as a clear cylinder or wrench sectors around the axis; rays"),
    "hold": ("L1", "gravity, friction 0.3, linear programme on sampled contacts"),
    "lookahead": ("L1", "the same insert and tool checks, repeated for the parts still to come"),
    "size": ("L0", "shape, part name and mating fastener"),
}


def _judge(m: dict, w: "World") -> None:
    """Split a check message into feasibility and preference.

    status   feasible | infeasible | unknown. Infeasible: within the stated motions and tools, every
             candidate was excluded. Unknown: the evidence is not enough to decide (a model problem,
             a size that does not agree, or a tool found blocked only by the sampled L1 screen).
    blocking an unknown that the planner treats as a rejection unless told otherwise (it used to be
             an error): tool access and later-fastener access found impossible at L1.
    prefs    named preference terms the step incurs; 'curable' ones may get better by waiting (a part
             that needs holding), 'sunk' ones cannot (blocking only grows)."""
    data, check, level = m.get("data", {}), m["check"], m["level"]
    level_ev, method = EVIDENCE.get(check, ("L1", ""))
    prefs: list[dict] = []
    status, blocking = "feasible", False
    if check == "tool":
        if data.get("no_access"):
            status, blocking = "unknown", True     # an L1 negative: unverified
        elif level == "warn" and not m.get("intrinsic"):
            prefs.append({"term": "tool_limited", "kind": "sunk"})
        if data.get("model"):
            status = "unknown"
    elif check == "lookahead":
        if data.get("kind") == "tool_or_shim" and not data.get("shims"):
            status, blocking = "unknown", True
        elif level == "error":
            status = "infeasible"
    elif check == "size":
        status = "unknown"
    elif check == "fastener" and data.get("model"):
        status = "unknown"
        prefs.append({"term": "model_clash", "kind": "sunk"})
    elif level == "error":
        status = "infeasible"
    elif level == "warn" and not m.get("intrinsic"):
        prefs.append({"term": f"{check}_warning", "kind": "curable" if check == "hold" else "sunk"})
    m["status"] = status
    if blocking:
        m["blocking"] = True
    if prefs:
        m["prefs"] = prefs
    m["evidence"] = {"level": level_ev, "method": method,
                     **({"samples": w.analyzer.samples} if level_ev == "L1" and hasattr(w.analyzer, "samples") else {})}


def _msg(level: str, check: str, zh: str, en: str, **data) -> dict:
    return {"check": check, "level": level, "text": {"zh": zh, "en": en}, **({"data": data} if data else {})}


SHIFTS = (4.0, 8.0, 12.0, 16.0)     # mm a slide may be pushed to make room


TURNS = (15.0, 30.0, 45.0, 60.0, 90.0)   # degrees a crank or link may be turned to make room


def _move_options(w: World, k: int, S: set[int]):
    """Configurations that move the mechanism to make room for part k: each slide pushed away from
    k, each turning part turned either way, then all slides pushed apart at once (fingers open).
    Smallest moves first. Yields (cfg, description) with description = [(cluster, kind, amount)]."""
    clusters = w.motion_clusters(S)
    ck = w.items[k].mesh.centroid
    opts = []
    slides = [c for c in clusters if c["type"] == "prismatic"]
    for step in range(max(len(SHIFTS), len(TURNS))):
        for c in clusters:
            if c["type"] == "prismatic" and step < len(SHIFTS):
                cc = np.mean([w.items[j].mesh.centroid for j in c["items"]], axis=0)
                sgn = 1.0 if np.dot(cc - ck, c["axis"]) >= 0 else -1.0
                T = _translate(sgn * SHIFTS[step] * c["axis"])
                opts.append(({j: T for j in c["items"]}, [(c, "shift", sgn * SHIFTS[step])]))
            elif c["type"] == "revolute" and step < len(TURNS):
                for sgn in (1, -1):
                    T = _rotate(c["axis"], c["point"], np.radians(sgn * TURNS[step]))
                    opts.append(({j: T for j in c["items"]}, [(c, "turn", sgn * TURNS[step])]))
        if len(slides) > 1 and step < len(SHIFTS):
            cfg, desc = {}, []
            for c in slides:
                cc = np.mean([w.items[j].mesh.centroid for j in c["items"]], axis=0)
                sgn = 1.0 if np.dot(cc - ck, c["axis"]) >= 0 else -1.0
                T = _translate(sgn * SHIFTS[step] * c["axis"])
                cfg.update({j: T for j in c["items"]})
                desc.append((c, "shift", sgn * SHIFTS[step]))
            opts.append((cfg, desc))
    return opts


def _move_text(w: World, desc) -> tuple[str, str]:
    zh, en = [], []
    for c, kind, amount in desc:
        n = short(w.ids[c["main"]])
        if kind == "shift":
            d = dir_label(np.sign(amount) * c["axis"])
            zh.append(f"{n} 沿 {d} 推开 {abs(amount):g} mm")
            en.append(f"{n} pushed {abs(amount):g} mm along {d}")
        else:
            zh.append(f"{n} 绕 {dir_label(c['axis'])} 轴转 {amount:+g}°")
            en.append(f"{n} turned {amount:+g}° about {dir_label(c['axis'])}")
    return "、".join(zh), ", ".join(en)


def check_insert_rigid(w: World, group: list[int], S: set[int], up: np.ndarray | None) -> tuple[dict, np.ndarray | None]:
    """A sub-assembly built on the bench (a shaft with its bearings and pulleys) put in as one body:
    blocked along d if any of its parts runs into something already in place."""
    names = ", ".join(short(w.ids[m]) for m in group)
    dirs: list[np.ndarray] = []
    for m in group:
        for d in w.directions(m):
            if all(_angle(d, e) > np.radians(3) for e in dirs):
                dirs.append(d)
    free = []
    rigid = [m for m in group if m not in w.belts]      # a belt hung on the assembly hangs loose
    for d in dirs:
        if not any(w.blocked(m, j, d) for m in rigid for j in S if j not in group and j not in w.belts):
            free.append(d)
    if not free:
        return _msg("error", "insert", f"组件（{names}）整体放不进去：每个直线方向都被挡住",
                    f"the sub-assembly ({names}) cannot go in as one piece: every straight direction is blocked"), None
    d = max(free, key=lambda d: np.dot(d, up)) if up is not None else free[0]
    zh, en = dirs_text(free)
    return _msg("ok", "insert", f"先在台面上组装 {names}，再整体放入（可行方向 {zh}）",
                f"built on the bench first ({names}), then put in as one piece (free directions {en})",
                free=[dir_label(x) for x in free], subassembly=[w.ids[m] for m in group]), d


def _returns_clear(w: World, k: int, desc) -> bool:
    """After part k is in its place, can the moved mechanism go back to the CAD pose without passing
    through k? Checked at the move's intermediate positions (3/4, 1/2, 1/4 of the way back): k's
    sample points must not sit inside a moved part. Pushing a slide aside only makes room when k goes
    into a gap; it does not help a part whose own hole moved away with the slide."""
    pts = w.analyzer.points[k]
    for c, kind, amount in desc:
        for frac in (0.75, 0.5, 0.25):
            if kind == "shift":
                T = _translate(frac * amount * c["axis"])
            else:
                T = _rotate(c["axis"], c["point"], np.radians(frac * amount))
            Ti = np.linalg.inv(T)
            local = _apply(Ti, pts)
            for j in c["items"]:
                if j == k or w.items[j].kind == "fastener":
                    continue
                lo, hi = w.analyzer.bounds[j]
                sel = np.all((local >= lo - 0.1) & (local <= hi + 0.1), axis=1)
                if not sel.any():
                    continue
                try:
                    inside = w.items[j].mesh.contains(local[sel])
                except Exception:
                    continue
                if inside.sum() > max(3, 0.005 * len(pts)):
                    return False
    return True


def check_insert_moving(w: World, k: int, S: set[int], up: np.ndarray | None):
    """check_insert in the CAD configuration; if that fails, with slides pushed out of the way.
    Returns (message, direction, configuration)."""
    msg, d = check_insert(w, k, S, up)
    if msg["level"] != "error":
        return msg, d, {}
    for cfg, desc in _move_options(w, k, S):
        m2, d2 = check_insert(w, k, S, up, cfg)
        if m2["level"] != "error" and _returns_clear(w, k, desc):
            zh, en = _move_text(w, desc)
            m2["level"] = "warn"
            m2["text"] = {"zh": f"先把 {zh}（机构可动），{m2['text']['zh']}", "en": f"with {en} (the mechanism moves): {m2['text']['en']}"}
            m2.setdefault("data", {})["moved"] = [{"items": sorted(w.ids[j] for j in c["items"]), "kind": kind, "amount": amount}
                                                  for c, kind, amount in desc]
            return m2, d2, cfg
    return msg, d, {}


def check_insert(w: World, k: int, S: set[int], up: np.ndarray | None, cfg: dict | None = None) -> tuple[dict, np.ndarray | None]:
    L = w.items[k].label
    if k in w.child_of and w.child_of[k] not in S:
        h = short(w.ids[w.child_of[k]])
        return _msg("error", "insert", f"{L} 压入或热熔在 {h} 里，要和 {h} 一起（先在台面上装进 {h}）",
                    f"{L} is pressed or heat-set into {h}: it goes in with {h}, prepared on the bench"), None
    if k in w.belts:
        names = ", ".join(short(w.ids[j]) for j in w.belts[k])
        if not any(j in S for j in w.belts[k]):
            return _msg("error", "insert", f"{L} 是同步带，至少要有一个带轮（{names}）在位才能挂上",
                        f"{L} is a belt: it needs at least one of its pulleys ({names}) in place to hang on"), None
        d, bl = w.belt_way(k, S)
        if d is None:
            bn = ", ".join(sorted({short(w.ids[j]) for j in bl}, key=natural))
            return _msg("error", "insert", f"{L} 是同步带，要沿轴线套过每个带轮的一端，可有一个带轮两端都被 {bn} 封住了",
                        f"{L} is a belt: it slips over one end of each pulley along its axis, but a pulley has both ends closed by {bn}"), None
        return _msg("ok", "insert", f"同步带，从 {dir_label(d)} 一侧套到 {names} 上",
                    f"belt, slipped over {names} from the {dir_label(d)} side", belt=True), d
    dirs = w.directions(k)
    blocked = {i: w.blockers(k, S, d, cfg) for i, d in enumerate(dirs)}
    free = [dirs[i] for i in blocked if not blocked[i]]
    pref = w.preferred.get(k)
    labels = [dir_label(d) for d in free]
    # a part that cannot leave in a straight line may still leave its seat along the preferred (or
    # any) direction and then turn aside
    if pref is not None and not any(_angle(d, pref[0]) < ANGLE_OK for d in free):
        ts = w.two_stage(k, S, pref[0], cfg)
        if ts:
            dist, e = ts
            return _msg("ok", "insert", f"从 {dir_label(e)} 一侧移到座前，再沿首选方向放入最后 {dist:g} mm（拆出方向 {dir_label(pref[0])}，{_why_zh(pref[1])}）",
                        f"comes from the {dir_label(e)} side, then the last {dist:g} mm along its preferred direction "
                        f"(removal {dir_label(pref[0])}: {pref[1]})", free=labels, preferred=dir_label(pref[0]),
                        two_stage=[dist, dir_label(e)]), pref[0]
    if not free:
        for d0 in dirs:
            ts = w.two_stage(k, S, d0, cfg)
            if ts:
                dist, e = ts
                return _msg("ok", "insert", f"从 {dir_label(e)} 一侧移到位置前，再沿 {dir_label(-d0)} 放入最后 {dist:g} mm",
                            f"comes from the {dir_label(e)} side, then the last {dist:g} mm along {dir_label(-d0)}",
                            free=[], two_stage=[dist, dir_label(e)]), d0
        i = min(blocked, key=lambda i: len(blocked[i]))
        names = ", ".join(sorted({short(w.ids[j]) for j in blocked[i]}, key=natural))
        return _msg("error", "insert", f"{L} 装不进去：每个直线方向都被已装零件挡住（最少的是 {dir_label(dirs[i])}，被 {names} 挡住）",
                    f"{L} cannot get in: every straight direction is blocked (fewest blockers along "
                    f"{dir_label(dirs[i])}: {names})", free=[]), None
    labels = [dir_label(d) for d in free]
    if pref is not None:
        p, why = pref
        near = [d for d in free if _angle(d, p) < ANGLE_OK]
        if near:
            return _msg("ok", "insert", f"沿首选方向放入（拆出方向 {dir_label(p)}，{_why_zh(why)}）",
                        f"goes in along its preferred direction (removal {dir_label(p)}: {why})",
                        free=labels, preferred=dir_label(p)), near[0]
        bl = w.blockers(k, S, p, cfg)
        names = ", ".join(sorted({short(w.ids[j]) for j in bl if w.items[j].kind != "fastener"}, key=natural)) or \
            ", ".join(sorted({w.items[j].label for j in bl}))
        d = max(free, key=lambda d: np.dot(d, p))
        return _msg("error", "insert",
                    f"首选方向 {dir_label(p)}（{_why_zh(why)}）被 {names} 挡住，只能沿 {dirs_text(free)[0]} 装入",
                    f"preferred direction {dir_label(p)} ({why}) is blocked by {names}; only {dirs_text(free)[1]} "
                    f"are free", free=labels, preferred=dir_label(p), blockers=[w.ids[j] for j in bl]), d
    d = max(free, key=lambda d: np.dot(d, up)) if up is not None else free[0]
    zh, en = dirs_text(free)
    return _msg("ok", "insert", f"可以放入（可行方向 {zh}）", f"can go in (free directions {en})", free=labels), d


def _why_zh(why: str) -> str:
    if why.startswith("axis of the"):
        n = re.search(r"(\d+)", why).group(1)
        return f"压住它的 {n} 颗螺钉的轴线，钉头一侧"
    return {"pin: head side": "销轴的头部一侧", "the open side of its seat": "座孔开口的一侧",
            "pressed or heat-set in: the open side of its hole": "压入或热熔，从孔的开口一侧"}.get(why, why)


def check_connect(w: World, k: int, S: set[int]) -> dict:
    L = w.items[k].label
    if k == w.base:
        return _msg("ok", "connect", "基件", "base")
    on = sorted({j for j in w.touch[k] if j in S and w.items[j].kind != "fastener"}, key=lambda j: natural(w.ids[j]))
    if not on:
        return _msg("error", "connect", f"{L} 悬空：和已装的零件没有接触", f"{L} floats: it touches nothing already in place")
    names = ", ".join(short(w.ids[j]) for j in on)
    return _msg("ok", "connect", f"接触 {names}", f"touches {names}", touches=[w.ids[j] for j in on])


def _joint_complete(w: World, j, S: set[int]) -> bool:
    if j.a not in S or j.b not in S:
        return False
    if any(e not in S for e in j.elements):
        return False
    if j.type == "prismatic" or (j.type == "revolute" and not j.elements):
        # motion that comes with a screwed joint on the same pair (carriage, servo horn)
        return any(o.type == "threaded" and _joint_complete(w, o, S) for o in w.pair_joints[frozenset((j.a, j.b))])
    return True


def tie_status(w: World, S: set[int]) -> dict[int, str]:
    """For each solid item in S: 'fixed' (rigidly tied to the base), 'moves' (tied through a joint
    meant to move) or 'loose'. Elements of a complete pin joint count with that joint."""
    adj = defaultdict(list)
    held_elements: dict[int, str] = {}
    for pair, js in w.pair_joints.items():
        a, b = tuple(pair) if len(pair) == 2 else (next(iter(pair)),) * 2
        done = [j for j in js if j.type in RIGID | MOTION and _joint_complete(w, j, S)]
        if not done:
            continue
        kind = "moves" if any(j.type in MOTION for j in js) else "fixed"
        adj[a].append((b, kind))
        adj[b].append((a, kind))
        for j in done:
            if j.type == "revolute":
                for e in j.elements:
                    if w.items[e].kind != "fastener":
                        held_elements[e] = "moves"
    status = {w.base: "fixed"}
    stack = [w.base]
    while stack:  # widest search; a 'moves' edge downgrades everything behind it
        x = stack.pop()
        for y, kind in adj[x]:
            if y not in S:
                continue
            s = "fixed" if status[x] == "fixed" and kind == "fixed" else "moves"
            if y not in status or (status[y] == "moves" and s == "fixed"):
                status[y] = s
                stack.append(y)
    for e, s in held_elements.items():
        status.setdefault(e, s)
    # sleeves pressed into a part that is tied count with it
    for k in S:
        if w.items[k].kind != "fastener":
            status.setdefault(k, "loose")
    return status


def contact_points(w: World, k: int, others: set[int], tol: float = 0.25, n: int = 3000) -> tuple[np.ndarray, np.ndarray]:
    """Points on part k where it touches `others`, and normals pointing into k."""
    mk = w.items[k].mesh
    pts_all, nrm_all = [], []
    for j in others:
        if j == k or j not in w.touch[k]:
            continue
        mj = w.items[j].mesh
        lo, hi = mj.bounds[0] - tol, mj.bounds[1] + tol
        pts, _ = trimesh.sample.sample_surface(mk, n, seed=0)
        pts = pts[np.all((pts >= lo) & (pts <= hi), axis=1)]
        if len(pts) == 0:
            continue
        try:
            cp, dist, tri = trimesh.proximity.closest_point(mj, pts)
        except IndexError:
            continue
        sel = dist < tol
        pts_all.append(cp[sel])
        nrm_all.append(mj.face_normals[tri[sel]])
    if not pts_all:
        return np.zeros((0, 3)), np.zeros((0, 3))
    P, N = np.vstack(pts_all), np.vstack(nrm_all)
    if len(P) > 400:
        idx = np.random.default_rng(0).choice(len(P), 400, replace=False)
        P, N = P[idx], N[idx]
    return P, N


def rests(w: World, k: int, others: set[int], up: np.ndarray) -> bool:
    """Can part k stay put under gravity (pointing along -up), held only by contact forces with
    friction FRICTION? Force and moment balance as a linear feasibility problem."""
    from scipy.optimize import linprog
    P, N = contact_points(w, k, others)
    if len(P) < 3:
        return False
    m = w.items[k].mesh
    c = m.center_mass if m.is_volume else m.centroid
    L = float(np.linalg.norm(m.extents)) or 1.0
    cols = []
    for p, n in zip(P, N):
        t1, t2 = _basis(n)
        for t in (t1, -t1, t2, -t2):
            e = n + FRICTION * t
            e /= np.linalg.norm(e)
            cols.append(np.concatenate([e, np.cross(p - c, e) / L]))
    A = np.array(cols).T
    b = np.concatenate([up, np.zeros(3)])  # contact forces carry the weight (unit), no net moment
    # Nothing presses the part into its seat yet, so the contacts cannot be squeezed at will: without
    # this bound, friction on opposite walls of a bore would hold any weight.
    a_ub = np.full((1, A.shape[1]), 1 / np.sqrt(1 + FRICTION ** 2))
    res = linprog(np.zeros(A.shape[1]), A_ub=a_ub, b_ub=[PRELOAD], A_eq=A, b_eq=b, bounds=(0, None), method="highs")
    return bool(res.status == 0)


def _radial(pts: np.ndarray, origin: np.ndarray, a: np.ndarray):
    rel = pts - origin
    u = rel @ a
    r = np.linalg.norm(rel - np.outer(u, a), axis=1)
    return u, r, rel


def _obstacles(w: World, S: set[int], skip: set[int], cfg: dict | None = None, near: np.ndarray | None = None,
               radius: float = KEY_EASY + 15.0) -> dict[int, np.ndarray]:
    """Sample points of the parts in S, moved by cfg; with `near`, only parts whose box comes within
    `radius` of that point (tools reach no further)."""
    cfg = cfg or {}
    out = {}
    for j in S:
        if j in skip:
            continue
        if near is not None and j not in cfg:
            lo, hi = w.analyzer.bounds[j]
            if np.linalg.norm(np.maximum(0, np.maximum(lo - near, near - hi))) > radius:
                continue
        out[j] = _apply(_T(cfg[j]), w.analyzer.points[j]) if j in cfg else w.analyzer.points[j]
    return out


def key_access(w: World, k: int, obstacles: dict[int, np.ndarray], key_mm: float) -> tuple[str, list[int], float]:
    """Grade the hex-key access to the head of screw or pin k."""
    a, top = (w.fastener_axis[k] if w.items[k].kind == "fastener" else (w.head_axis(k), None))
    if top is None:
        top = screw_axis(w.items[k].mesh, w.items[k].axes)[1]
    r_key = 0.6 * key_mm + 0.3

    def clearance(d):
        best, hit = np.inf, []
        for j, pts in obstacles.items():
            u, r, _ = _radial(pts, top, d)
            sel = (u > 0.05) & (r < r_key)
            if np.count_nonzero(sel) >= 3:
                uj = float(np.sort(u[sel])[2])
                if uj < KEY_EASY:
                    hit.append(j)
                best = min(best, uj)
        return best, hit

    straight, hit = clearance(a)
    if straight >= KEY_EASY:
        return "easy", [], straight
    u0, v0 = _basis(a)
    for ang in np.linspace(0, 2 * np.pi, 8, endpoint=False):
        d = np.cos(TILT) * a + np.sin(TILT) * (np.cos(ang) * u0 + np.sin(ang) * v0)
        if clearance(d)[0] >= KEY_EASY:
            return "limited", hit, straight
    if straight >= KEY_SHORT:
        return "limited", hit, straight
    return "impossible", hit, straight


def _nut_trap(w: World, k: int, a: np.ndarray, c: np.ndarray, R: float) -> bool:
    """Is nut k held by a hexagonal pocket? Rays from the nut's centre outwards in its plane: in 10 of
    12 directions a touching part must meet the ray within 0.6 mm of the nut's own outline there,
    at the flats and at the corners alike. A round counterbore is close at the corners only: it
    does not stop the nut turning, and the nut still needs a socket."""
    u0, v0 = _basis(a)
    dirs = np.array([np.cos(t) * u0 + np.sin(t) * v0 for t in np.linspace(0, 2 * np.pi, 12, endpoint=False) + 0.13])
    nut = w.items[k].mesh
    own = []
    for d in dirs:   # the nut's outline: its farthest surface along the ray
        loc, _, _ = nut.ray.intersects_location(c[None, :], d[None, :], multiple_hits=True)
        own.append(max((float(np.dot(p - c, d)) for p in loc), default=R))
    for j in w.touch[k]:
        if w.items[j].kind == "fastener":
            continue
        mesh = w.items[j].mesh
        snug = 0
        for d, o in zip(dirs, own):
            loc, _, _ = mesh.ray.intersects_location(c[None, :], d[None, :], multiple_hits=True)
            dist = [float(np.dot(p - c, d)) for p in loc if np.dot(p - c, d) > o - 0.6]
            if dist and min(dist) - o < 0.6:      # the wall meets the nut's outline, not its bolt
                snug += 1
        if snug >= 10:
            return True
    return False


def nut_access(w: World, k: int, carrier: int | None, obstacles: dict[int, np.ndarray]) -> tuple[str, str, list[int]]:
    """Grade the access to nut k: socket along the axis, open-end wrench or pliers from the side."""
    a, c = w.fastener_axis[k]       # a: the side the nut leaves by
    v = w.items[k].mesh.vertices
    u, r, _ = _radial(v, c, a)
    R, h = float(r.max()), float(np.ptp(u))
    lo_face = c + a * float(u.max())
    obs = {j: p for j, p in obstacles.items() if j != carrier}
    # nut trap: a pocket of one part closes around the nut's flats, which then needs no wrench
    u0, v0 = _basis(a)
    if _nut_trap(w, k, a, c, R):
        return "easy", "nut trap", []
    # socket: a tube around the nut, from its outer face outwards (the bolt end goes inside it)
    sock_hit = []
    for j, pts in obs.items():
        uu, rr, _ = _radial(pts, lo_face, a)
        if np.count_nonzero((uu > -h) & (uu < 30) & (rr > R * 0.6) & (rr < R + 1.5)) >= 3:
            sock_hit.append(j)
    if not sock_hit:
        return "easy", "socket", []
    # side access: sectors of the nut's plane
    u0, v0 = _basis(a)
    blocked_at = np.full(12, np.inf)
    hits = defaultdict(set)
    for j, pts in obs.items():
        uu, rr, rel = _radial(pts, c, a)
        sel = (np.abs(uu) < h / 2 + 0.5) & (rr > R) & (rr < R + WRENCH_REACH)
        if not sel.any():
            continue
        ang = (np.degrees(np.arctan2(rel[sel] @ v0, rel[sel] @ u0)) % 360 // 30).astype(int)
        for s, dist in zip(ang, rr[sel] - R):
            if dist < blocked_at[s]:
                blocked_at[s] = dist
            hits[s].add(j)
    # an open-end wrench needs its head in the gap and room to swing the handle: 90° free (three
    # adjacent 30° sectors) is easy; 60° only lets it turn a flat at a time, flipping the wrench
    def run(n):
        return any(all(blocked_at[(s + i) % 12] >= WRENCH_REACH for i in range(n)) for s in range(12))
    if run(3):
        return "easy", "open-end wrench", []
    if run(2):
        return "limited", "open-end wrench, flipped", sorted(set().union(*hits.values())) if hits else []
    if any(blocked_at[s] >= PLIERS_REACH for s in range(12)):
        return "limited", "pliers from the side", sock_hit
    return "impossible", "", sorted(set(sock_hit) | set().union(*hits.values()) if hits else set(sock_hit))


def _key_mm(w: World, k: int) -> float:
    it = w.items[k]
    if it.fastener and it.fastener.tool and it.fastener.tool.startswith("hex key"):
        return float(it.fastener.tool.split()[2])
    m = re.search(r"MSB(\d\d)", it.label)            # Misumi shoulder screws: MSB<shoulder Ø>
    if m:
        return {3: 1.5, 4: 2.0, 5: 2.5, 6: 3.0, 8: 4.0, 10: 5.0}.get(int(m.group(1)), 2.0)
    return 2.0


def tool_grade(w: World, f: int, S: set[int], cfg: dict | None = None) -> dict:
    """Access to fastener f with everything in S (except f) in place, slides shifted by cfg."""
    it = w.items[f]
    near = w.fastener_axis[f][1]
    partners = {j for c in w.clashes if f in c for j in c}     # overlapping in the CAD: not obstacles
    obs = _obstacles(w, S, {f} | partners, cfg, near)
    if it.fastener.type == "washer":
        return {"grade": "easy", "tool": "by hand", "blockers": []}
    if it.fastener.type == "screw":
        g, hit, clear = key_access(w, f, obs, _key_mm(w, f))
        tool = it.fastener.tool or "hex key"
        out = {"grade": g, "tool": tool, "blockers": hit, "clearance": None if np.isinf(clear) else round(clear, 1)}
        if g == "impossible" and partners:
            # a screw overlapping another one is a modelling problem: what blocks it is not to be trusted
            out.update(grade="limited", model=True)
        return out
    carriers = [j for j, ns in w.nuts_on.items() if f in ns]
    carrier = carriers[0] if carriers else None
    g, how, hit = nut_access(w, f, carrier, obs)
    out = {"grade": g, "tool": how or "wrench", "blockers": hit}
    if carrier is not None:  # the head has to be held against the nut
        gh, hith, _ = key_access(w, carrier, _obstacles(w, S, {carrier, f}, cfg, near), _key_mm(w, carrier))
        out["hold"] = {"grade": gh, "item": w.ids[carrier], "blockers": hith}
        if GRADE[gh] > GRADE[g]:
            out["grade"] = gh
    return out


def _tool_text(w: World, f: int, t: dict) -> tuple[str, str]:
    L = w.items[f].label
    zh_tool = {"socket": "套筒", "open-end wrench": "开口扳手", "pliers from the side": "钳子侧夹",
               "open-end wrench, flipped": "开口扳手（来回翻面）",
               "nut trap": "螺母槽卡住", "wrench": "扳手"}.get(t["tool"], t["tool"])
    zh = f"{L}：{zh_tool} {GRADE_ZH[t['grade']]}"
    en = f"{L}: {t['tool']} {t['grade']}"
    if t.get("hold"):
        h = t["hold"]
        zh += f"；{short(h['item'])} 头部用内六角扶住 {GRADE_ZH[h['grade']]}"
        en += f"; hold {short(h['item'])} with a hex key: {h['grade']}"
    names = sorted({short(w.ids[j]) for j in t["blockers"] + (t.get("hold") or {}).get("blockers", [])
                    if w.items[j].kind != "fastener"}, key=natural)
    if names and t["grade"] != "easy":
        zh += f"（受 {', '.join(names)} 影响）"
        en += f" (in the way: {', '.join(names)})"
    if t.get("model"):
        zh += "；它在 CAD 里和别的螺钉重叠，够不到按模型问题处理"
        en += "; it overlaps another screw in the CAD, so the lack of access is taken as a modelling problem"
    return zh, en


# --------------------------------------------------------------------------------------------- replay

def fasteners_ready(w: World, S: set[int], done: set[int]) -> list[int]:
    """Fasteners not yet used whose parts are all in S: screws first, then nuts on them."""
    out = []
    for k in sorted(w.needs, key=lambda k: (w.items[k].fastener.type != "screw", natural(w.ids[k]))):
        if k in done or k in out:
            continue
        if w.needs[k] <= (S | set(out)):
            out.append(k)
    return out


def _bare(w: World, f: int, state: set[int]) -> set[int]:
    """Fastener f with only the parts it joins and the screw or pin it goes on: what is in its way
    there is in the design, not in the order."""
    carriers = {c for c, ns in w.nuts_on.items() if f in ns}
    return {j for j in state if j in w.needs.get(f, ()) or j in carriers} | (carriers & state)


def _nut_trap_of(w: World, f: int) -> bool:
    cache = w.__dict__.setdefault("_trap_cache", {})
    if f not in cache:
        a, c = w.fastener_axis[f]
        _, r, _ = _radial(w.items[f].mesh.vertices, c, a)
        cache[f] = _nut_trap(w, f, a, c, float(r.max()))
    return cache[f]


def nut_axial_free(w: World, f: int, state: set[int]) -> bool:
    """Can nut f come onto its bolt along the axis with `state` in place (trapped nuts always can:
    they slide into their slot)?"""
    a, _ = w.fastener_axis[f]
    skip = set(w.needs.get(f, ()))
    return not any(w.blocked_short(f, j, a, 5.0, {}) for j in state
                   if j not in skip and j != f and w.items[j].kind != "fastener" and frozenset((f, j)) not in w.clashes)


def check_fastener_insert(w: World, f: int, state: set[int], cfg: dict) -> dict | None:
    """A screw goes in along its axis from the head side; the parts it passes through are not
    obstacles (simplified models leave out holes and threads). A nut comes onto the tip along the
    axis, or is held in a gap from the side while the screw is turned into it."""
    it = w.items[f]
    a, _ = w.fastener_axis[f]
    skip = set(w.needs.get(f, ()))
    others = [j for j in state if j not in skip and j != f and frozenset((f, j)) not in w.clashes
              and j not in w.belts]
    # out of its hole a fastener is free in the hand: only the stretch along the axis matters
    reach = float(it.fastener.length or 0) + 5.0 if it.fastener.type == "screw" else 5.0
    if not any(w.blocked_short(f, j, a, reach, cfg) for j in others):
        return None
    if it.fastener.type != "screw":
        u0, v0 = _basis(a)
        for ang in np.linspace(0, 2 * np.pi, 8, endpoint=False):
            d = np.cos(ang) * u0 + np.sin(ang) * v0
            if not w.blockers(f, others, d, cfg):
                if it.fastener.type != "nut":   # a washer or shim is slid into its gap as the bolt comes through
                    return _msg("info", "fastener", f"{it.label} 沿轴线放不进去，从侧面放进缝里，螺钉穿过时对正",
                                f"{it.label} cannot come on along the axis: slid into its gap and lined up as the screw comes through")
                if _nut_trap_of(w, f):     # a hexagonal slot made for it: sliding in sideways is the design
                    return _msg("info", "fastener", f"{it.label} 从侧面推进六角槽里，再拧螺钉",
                                f"{it.label} slides sideways into its hexagonal slot, then the screw is turned")
                return _msg("warn", "fastener", f"{it.label} 沿轴线放不进去，只能从侧面塞进缝里扶住再拧：空间受限，应在挡住它的零件之前装",
                            f"{it.label} cannot come on along the axis: it has to be pushed into the gap from the side and held "
                            f"while the screw is turned; cramped, it should go in before the parts in its way")
    bl = [j for j in others if w.blocked_short(f, j, a, reach, cfg)]
    names = ", ".join(sorted({short(w.ids[j]) for j in bl if w.items[j].kind != "fastener"}, key=natural)) or \
        ", ".join(sorted({w.items[j].label for j in bl}))
    return _msg("error", "fastener", f"{it.label} 放不进去，被 {names} 挡住", f"{it.label} cannot go in: {names} in the way")


def _insertable(w: World, r: int, state: set[int]) -> bool:
    """Could part r still go in the way the insert check wants it: along its preferred direction if it
    has one (straight, or out of its seat and aside), otherwise along any direction; with the
    mechanism moved if need be."""
    pref = w.preferred.get(r)
    dirs = [pref[0]] if pref is not None else None

    def ok(cfg=None):
        if dirs is None:
            return w.can_go(r, state, cfg)
        return not w.blockers(r, state, dirs[0], cfg) or w.two_stage(r, state, dirs[0], cfg) is not None

    return ok() or any(ok(cfg) and _returns_clear(w, r, desc) for cfg, desc in _move_options(w, r, state))


def _stuck_after(w: World, r: int, before: set[int], after: set[int]) -> bool:
    """Part r could get in before this step but cannot after it. Blocking only grows with the state,
    so a part shut out now stays shut out."""
    if not (after - before) or not any(w.items[j].kind != "fastener" for j in after - before):
        return False
    if r in w.belts:
        # flexible: only the ends of the pulleys matter; once both are closed it cannot go on
        ok_before = w.belt_way(r, before)[0] is not None or not any(q in before for q in w.belts[r])
        ok_after = w.belt_way(r, after)[0] is not None or not any(q in after for q in w.belts[r])
        return ok_before and not ok_after
    grp = w.shaft_group_of(r)
    if grp:
        # it comes with what is left of its shaft assembly (a shaft and the pulleys and bearings on it
        # are built on the bench): judge what is left as one piece. Once part of the assembly is in,
        # the rest still has to fit round it, so a bearing laid in its seat alone can shut out the
        # shaft with its pulleys
        def rigid_ok(state, rest):
            dirs = [d for m in rest for d in w.directions(m)]
            return any(not any(w.blocked(m, j, d) for m in rest for j in state if j not in rest and j not in w.belts)
                       for d in dirs)
        rest_a = [m for m in grp if m not in after]
        rest_b = [m for m in grp if m not in before]
        # only a real shaft assembly (bought bearings or pulleys on a shaft); a link on its pin goes
        # in first and the pin after it
        real = not any(w.role(m) == "pin" or (w.items[m].shape is not None and w.items[m].shape.kind in ("pin", "shoulder"))
                       for m in grp) and any(w.items[m].kind in ("purchased", "unit") for m in grp)
        # and only where shims sit between its parts: then they go on the shaft one after another, on
        # the bench. Without shims a pulley may go onto a shaft that is already through a plate
        shims = [f for f in w.needs if w.items[f].fastener.type == "washer"
                 and len(set(w.needs[f]) & set(grp)) >= 2]
        if len(rest_a) > 1 and rigid_ok(after, rest_a):
            return False        # what is left of the assembly can still go in as one piece
        if real and shims and len(rest_a) > 1 and rigid_ok(before, rest_b):
            return True
    pref = w.preferred.get(r)
    d = pref[0] if pref is not None else None
    # quick exit: nothing new blocks r along its preferred direction (or at all)
    new = after - before
    if d is not None and not any(w.blocked(r, j, d) for j in new) and _insertable_cached(w, r, before):
        return False
    if _insertable(w, r, after):
        return False
    return _insertable_cached(w, r, before)


def _insertable_cached(w: World, r: int, state: set[int]) -> bool:
    key = ("insertable", r, frozenset(state))
    hit = w._bcache.get(key)
    if hit is None:
        hit = w._bcache[key] = _insertable(w, r, state)
    return hit


@dataclass
class SeqState:
    """What a sequence has built so far."""

    S: set = field(default_factory=set)
    done_f: set = field(default_factory=set)
    up: np.ndarray | None = None
    turns: int = 0
    loose_since: dict = field(default_factory=dict)
    bad_tool_seen: set = field(default_factory=set)
    n: int = 0

    def copy(self) -> "SeqState":
        return SeqState(set(self.S), set(self.done_f), self.up, self.turns, dict(self.loose_since),
                        set(self.bad_tool_seen), self.n)


def check_step(w: World, state: "SeqState", st: dict, planned: set[int], lookahead: bool = True):
    """Check one step on top of `state` without changing it. Returns (record, new state)."""
    S, done_f, up, turns = state.S, state.done_f, state.up, state.turns
    loose_since, bad_tool_seen = dict(state.loose_since), set(state.bad_tool_seen)
    n = state.n + 1
    turned = False
    degraded: list[int] = []
    group = list(st["items"])
    k = group[0]
    msgs = []
    member_dirs: dict[int, list[float]] = {}
    cfg: dict = {}
    d = None
    inside = set(S)
    prep = [c for m in group for c in w.children.get(m, []) if c not in S and c not in group]
    if prep:
        names = ", ".join(short(w.ids[c]) for c in prep)
        hosts = ", ".join(sorted({short(w.ids[w.child_of[c]]) for c in prep}))
        msgs.append(_msg("info", "prep", f"台面预装：先把 {names} 压入或热熔进 {hosts}",
                         f"prepared on the bench: {names} pressed or heat-set into {hosts} first"))
    if st.get("rigid") and len(group) > 1:
        ins, d = check_insert_rigid(w, group, S, up)
        msgs.append(ins)
        if d is not None:
            for m in group:
                member_dirs[m] = [round(float(x), 4) for x in d]
        inside |= set(group)
    for m in ([] if st.get("rigid") and len(group) > 1 else group):
        if m == w.base:
            ins, dm, cm = _msg("ok", "insert", "基件", "base"), None, {}
        else:
            ins, dm, cm = check_insert_moving(w, m, inside, up)
        if len(group) > 1:
            ins["text"] = {lg: f"{short(w.ids[m])}：{t}" for lg, t in ins["text"].items()}
        msgs.append(ins)
        cfg = cfg or cm
        if dm is not None:
            member_dirs[m] = [round(float(x), 4) for x in dm]
            d = d if d is not None else dm
        inside.add(m)
    group = group + prep
    # fasteners that can go in once the group is there: a screw through a stack of parts connects them
    fs_pre = fasteners_ready(w, S | set(group), done_f) if st.get("fasteners") is None else list(st["fasteners"])
    via = [f for f in fs_pre if any(j in S for j in w.needs.get(f, ())) and any(m in w.needs.get(f, ()) for m in group)]
    if len(group) == 1 and not via:
        msgs.append(check_connect(w, k, S))
    elif k == w.base:
        pass
    else:
        on = sorted({j for m in group for j in w.touch[m] if j in S and w.items[j].kind != "fastener"},
                    key=lambda j: natural(w.ids[j]))
        names = ", ".join(short(w.ids[j]) for j in on)
        vn = sorted({w.items[f].label for f in via})
        ok = bool(on or via)
        zh = (f"一起装 {len(group)} 个零件，手扶住直到紧固件装好；" if len(group) > 1 else "") + \
            (f"接触 {names}" if on else "") + (f"{'；' if on else ''}由 {'、'.join(vn)} 穿过连到已装部分" if via else "")
        en = (f"{len(group)} parts put in together and held until fastened; " if len(group) > 1 else "") + \
            (f"touches {names}" if on else "") + (f"{'; ' if on else ''}joined to the rest by {', '.join(vn)} passing through" if via else "")
        msgs.append(_msg("ok" if ok else "error", "connect", zh if ok else "悬空", en if ok else "floats"))
    if d is not None:
        if up is not None and _angle(d, up) > np.radians(30):
            turns += 1
            msgs.append(_msg("info", "orient", f"工件转向：放入方向由 {dir_label(up)} 变为 {dir_label(d)}",
                             f"work turned: insertion side changes from {dir_label(up)} to {dir_label(d)}"))
        up = d
    S2 = S | set(group)
    fs = fasteners_ready(w, S2, done_f) if st.get("fasteners") is None else list(st["fasteners"])
    fs.sort(key=lambda f: w.items[f].fastener.type != "screw")
    for f in fs:
        missing = [j for j in w.needs.get(f, ()) if j not in S2 and j not in fs]
        if missing:
            names = ", ".join(sorted({short(w.ids[j]) for j in missing}, key=natural))
            m = _msg("error", "fastener", f"{w.items[f].label} 早于它要固定的 {names}",
                     f"{w.items[f].label} comes before {names}, which it fastens")
            if all(x["text"] != m["text"] for x in msgs):
                msgs.append(m)
    S3 = S2 | set(fs)
    for c in w.clashes:
        a, b = tuple(c)
        if (a in fs and b in S3) or (b in fs and a in S3):
            if not (a in S and b in S):
                msgs.append(_msg("warn", "fastener", f"CAD 里 {w.items[a].label} 和 {w.items[b].label} 相互干涉，请检查模型",
                                 f"in the CAD, {w.items[a].label} and {w.items[b].label} overlap: check the model",
                                 model=[w.ids[a], w.ids[b]]))
    seen_msg = set()
    placed = set(S2)
    # put the fasteners in an order that works: each one that can go in with what is placed by then,
    # screws before the nuts on them; whatever is left over is reported
    todo = list(fs)
    order = []
    while todo:
        for f in todo:
            if w.items[f].fastener.type != "screw" and any(c in todo for c, ns in w.nuts_on.items() if f in ns):
                continue
            if check_fastener_insert(w, f, placed, cfg) is None or w.items[f].fastener.type != "screw":
                break
        else:
            f = todo[0]
        m = check_fastener_insert(w, f, placed, cfg)
        if m and m["level"] == "warn":
            # as cramped with only the parts it joins? then no order would help: say so, cost nothing
            m["intrinsic"] = check_fastener_insert(w, f, _bare(w, f, placed), {}) is not None
        placed.add(f)
        order.append(f)
        todo.remove(f)
        if m and m["text"]["zh"] not in seen_msg:
            seen_msg.add(m["text"]["zh"])
            msgs.append(m)
    fs = order
    grades = [(f, tool_grade(w, f, S3, cfg)) for f in fs]
    # grades an order can change: a fastener as hard to reach with only the parts it joins counts as easy
    grades_cost = [t["grade"] if t["grade"] == "easy" or GRADE[tool_grade(w, f, _bare(w, f, S3))["grade"]] < GRADE[t["grade"]]
                   else "easy" for f, t in grades]
    if grades:
        worst = max(GRADE[t["grade"]] for _, t in grades)
        counts = defaultdict(int)
        for _, t in grades:
            counts[t["grade"]] += 1
        details, seen = [], set()
        for f, t in grades:
            if t["grade"] == "easy":
                continue
            zh, en = _tool_text(w, f, t)
            key = re.sub(r":\d+", "", zh)
            if key in seen:
                continue
            seen.add(key)
            details.append({"grade": t["grade"], "zh": zh, "en": en})
        order = sorted(counts.items(), key=lambda x: GRADE[x[0]])
        msgs.append(_msg({0: "ok", 1: "warn", 2: "error"}[worst], "tool",
                         "工具：" + "，".join(f"{c} 个{GRADE_ZH[g]}" for g, c in order),
                         "tools: " + ", ".join(f"{c} {g}" for g, c in order), details=details,
                         no_access=[w.ids[f] for f, t in grades if t["grade"] == "impossible"],
                         model=[w.ids[f] for f, t in grades if t.get("model")] or None,
                         blockers={w.ids[f]: [w.ids[j] for j in t.get("blockers", [])] for f, t in grades
                                   if t["grade"] != "easy"}))
    uncertain = [f for f in fs if w.items[f].fastener.size_uncertain]
    if uncertain:
        names = "; ".join(sorted({w.items[f].label for f in uncertain}))
        msgs.append(_msg("info", "size", f"规格不确定（形状、名称、配对螺钉不一致）：{names}",
                         f"size uncertain (shape, name and mating fastener disagree): {names}",
                         evidence={w.ids[f]: w.items[f].fastener.size_evidence for f in uncertain}))
        if worst == 1 and all(g == "easy" for g in grades_cost):
            msgs[-1]["intrinsic"] = True
    if len(fs) > 12:
        msgs.append(_msg("warn", "fastener", f"这一步有 {len(fs)} 个紧固件", f"{len(fs)} fasteners in one step"))
    status = tie_status(w, S3)
    for m in group:
        s = status.get(m, "loose")
        pre = f"{short(w.ids[m])}：" if len(group) > 1 else ""
        dm = np.array(member_dirs[m]) if m in member_dirs else None
        if m == w.base:
            continue
        if s == "fixed":
            msgs.append(_msg("ok", "hold", pre + "已固定", pre + "fixed"))
        elif s == "moves":
            msgs.append(_msg("ok", "hold", pre + "已连上，可按设计活动", pre + "tied through a joint that is meant to move"))
        elif dm is not None and rests(w, m, S3 - {m}, dm):
            msgs.append(_msg("info", "hold", pre + f"还没有固定，工件 {dir_label(dm)} 朝上时能放稳",
                             pre + f"not fixed yet; rests with {dir_label(dm)} up"))
        else:
            msgs.append(_msg("warn", "hold", pre + "还没有固定，也放不稳，需要扶住", pre + "not fixed and does not rest: needs holding"))
        if s == "loose":
            loose_since.setdefault(m, n)
    for j in list(loose_since):
        if status.get(j) in ("fixed", "moves"):
            del loose_since[j]
    long_loose = [j for j, n0 in loose_since.items() if n - n0 == 3]
    if long_loose:
        names = ", ".join(sorted({short(w.ids[j]) for j in long_loose}, key=natural))
        msgs.append(_msg("warn", "hold", f"已经 3 步以上没有固定：{names}", f"loose for 3 steps or more: {names}"))
    if lookahead:
        rest = [r for r in w.solid if r not in S3 and r in planned and r not in w.child_of]
        k = group[-1]
        new_stuck = [r for r in rest if _stuck_after(w, r, S, S3)]
        if new_stuck:
            names = ", ".join(sorted({short(w.ids[r]) for r in new_stuck}, key=natural))
            msgs.append(_msg("error", "lookahead", f"装上 {w.items[k].label} 之后，{names} 就装不进去了",
                             f"once {w.items[k].label} is in, {names} can no longer get in",
                             kind="stuck", parts=[w.ids[r] for r in new_stuck]))
        bad_tool, degraded = [], []
        new = S3 - S
        for f in set(w.needs) - done_f - set(fs):
            if f in bad_tool_seen:
                continue
            head = w.fastener_axis[f][1]
            if all(np.linalg.norm(np.maximum(0, np.maximum(w.analyzer.bounds[j][0] - head, head - w.analyzer.bounds[j][1])))
                   > KEY_EASY + 15.0 for j in new):
                continue  # nothing new near this fastener: its access cannot have changed
            if w.items[f].fastener.type == "washer":
                # a shim between parts on a shaft: once nothing lets it in, the order is dead
                before = check_fastener_insert(w, f, S - {f}, {})
                if before is None or before["level"] != "error":
                    after = check_fastener_insert(w, f, S3 - {f}, {})
                    if after is not None and after["level"] == "error":
                        bad_tool_seen.add(f)
                        bad_tool.append(f)
                continue
            if (w.items[f].fastener.type == "nut" and not _nut_trap_of(w, f)
                    and nut_axial_free(w, f, S) and not nut_axial_free(w, f, S3)):
                degraded.append(f)      # the nut now has to be pushed in from the side
                continue
            g3 = tool_grade(w, f, S3)["grade"]
            if g3 == "easy":
                continue
            g0 = tool_grade(w, f, S)["grade"]
            if GRADE[g3] > GRADE[g0]:
                degraded.append(f)      # this step makes a later fastener harder to reach
            if g3 == "impossible":
                bad_tool_seen.add(f)
                if g0 != "impossible":
                    bad_tool.append(f)
        if bad_tool:
            names = sorted({w.items[f].label for f in bad_tool})
            msgs.append(_msg("error", "lookahead",
                             f"装上 {w.items[k].label} 之后，后面的 {len(bad_tool)} 个紧固件或垫片就够不到、放不进了（{'; '.join(names)}）",
                             f"once {w.items[k].label} is in, the tool can no longer reach {len(bad_tool)} later "
                             f"fastener(s) ({'; '.join(names)})", fasteners=[w.ids[f] for f in bad_tool],
                             kind="tool_or_shim",
                             shims=[w.ids[f] for f in bad_tool if w.items[f].fastener.type == "washer"]))
    for m in msgs:
        _judge(m, w)
    new_state = state.copy()
    new_state.S, new_state.done_f, new_state.up, new_state.turns = S3, done_f | set(fs), up, turns
    new_state.loose_since, new_state.bad_tool_seen, new_state.n = loose_since, bad_tool_seen, n
    level = "error" if any(m["level"] == "error" for m in msgs) else "warn" if any(m["level"] == "warn" for m in msgs) else "ok"
    k = group[0]
    record = ({"index": n, "item": w.ids[k], "label": w.items[k].label,
                      **({"with": [w.ids[m] for m in group[1:]]} if len(group) > 1 else {}),
                      **({"note": st["note"]} if st.get("note") else {}),
                      **({"directions": {w.ids[m]: v for m, v in member_dirs.items()}} if len(group) > 1 else {}),
                      **({"subassembly": True} if st.get("rigid") and len(group) > 1 else {}),
                      "fasteners": [w.ids[f] for f in fs], "level": level,
                      "status": ("infeasible" if any(m["status"] == "infeasible" for m in msgs)
                                 else "unknown" if any(m["status"] == "unknown" for m in msgs) else "feasible"),
                      "direction": [round(float(x), 4) for x in d] if d is not None else None,
                      **({"moved": ins.get("data", {}).get("moved", [])} if cfg else {}),
                      "checks": msgs})
    record["_stats"] = {"turned": turned, "grades": grades_cost, "status": {m: status.get(m, "loose") for m in group}, "fasteners": len(fs), "moved": bool(cfg), "degraded": [w.ids[f] for f in degraded],
                          "rigid": bool(st.get("rigid") and len(st["items"]) > 1)}
    return record, new_state


def check_sequence(w: World, steps: list[dict], lookahead: bool = True) -> dict:
    """steps: [{"items": [index, ...], "fasteners": [index, ...] or None}]. With fasteners None, they
    are assigned automatically (the first step after which they can go in)."""
    state = SeqState()
    planned = {m for s in steps for m in s["items"]}
    out_steps = []
    for st in steps:
        rec, state = check_step(w, state, st, planned, lookahead)
        rec.pop("_stats", None)
        out_steps.append(rec)
    return summarise(w, state, out_steps)


def summarise(w: World, state: "SeqState", out_steps: list[dict]) -> dict:
    S, done_f = state.S, state.done_f
    final = tie_status(w, S)
    summary = {
        "steps": len(out_steps),
        "error_steps": sum(s["level"] == "error" for s in out_steps),
        "warn_steps": sum(s["level"] == "warn" for s in out_steps),
        "feasibility": {v: sum(s.get("status") == v for s in out_steps) for v in ("feasible", "unknown", "infeasible")},
        "errors": {}, "warnings": {},
        "turns": state.turns,
        "loose_at_end": [w.ids[k] for k in w.solid if k in S and final.get(k) == "loose"],
        "parts_missing": [w.ids[k] for k in w.solid if k not in S],
        "fasteners_unused": [w.ids[f] for f in w.needs if f not in done_f],
    }
    for s_ in out_steps:
        for m in s_["checks"]:
            if m["level"] in ("error", "warn"):
                bucket = summary["errors" if m["level"] == "error" else "warnings"]
                bucket[m["check"]] = bucket.get(m["check"], 0) + 1
    return {"schema": SCHEMA, "version": VERSION, "base": w.ids[w.base], "steps": out_steps, "summary": summary}


def steps_from_plan(w: World, plan: dict) -> list[dict]:
    idx = {iid: k for k, iid in enumerate(w.ids)}
    return [{"items": [idx[st["item"]]] + [idx[x] for x in st.get("with", [])],
             "fasteners": [idx[f] for f in st["fasteners"]], "rigid": bool(st.get("subassembly"))} for st in plan["steps"]]


def steps_from_sequence(w: World, seq: dict) -> list[dict]:
    """Entries of `sequence:` are id patterns (one step per matching part) or {group: [patterns],
    note: ...}: parts put in together in one step, held by hand until their fasteners are in (a link
    with its needle cages and pins)."""
    steps, used = [], set()

    def match(pats):
        pats = [pats] if isinstance(pats, str) else pats
        out = []
        for p in pats:
            ks = sorted({k for k in w.solid if fnmatch.fnmatch(w.ids[k], p) and k not in used and k not in out},
                        key=lambda k: natural(w.ids[k]))
            if not ks:
                raise ValueError(f"sequence pattern {p!r} matches no part (or only parts already listed)")
            out.extend(ks)
        return out

    for entry in seq["sequence"]:
        if isinstance(entry, dict) and ("group" in entry or "subassembly" in entry):
            ks = match(entry.get("group") or entry["subassembly"])
            steps.append({"items": ks, "fasteners": None, "note": entry.get("note"), "rigid": "subassembly" in entry})
            used.update(ks)
            continue
        pats = entry["items"] if isinstance(entry, dict) else entry
        for k in match(pats):
            steps.append({"items": [k], "fasteners": None})
            used.add(k)
    return steps


def plan_from_check(w: World, result: dict, base_plan: dict | None, source: str) -> dict:
    """A plan file for the step player from a checked sequence: steps, texts and the directions the
    checker chose. Items come from base_plan when given (same STEP and config)."""
    idx = {iid: k for k, iid in enumerate(w.ids)}
    items_json = []
    dirs = {s["item"]: s["direction"] for s in result["steps"] if s["direction"]}
    for s in result["steps"]:
        dirs.update(s.get("directions", {}))
    for k, it in enumerate(w.items):
        e = {"id": it.id, "label": it.label, "kind": it.kind, "parts": [p.id for p in it.parts],
             "touches": sorted(w.ids[j] for j in w.touch[k])}
        if it.fastener:
            e["fastener"] = it.fastener.to_dict()
            e["fastens"] = sorted(w.ids[j] for j in w.needs.get(k, ()))
            e["removal_direction"] = [round(float(x), 4) for x in w.fastener_axis.get(k, (np.array([0, 0, 1.0]), None))[0]]
        elif it.id in dirs:
            e["removal_direction"] = dirs[it.id]
        items_json.append(e)
    steps = []
    for s in result["steps"]:
        k = idx[s["item"]]
        groups: dict[str, int] = {}
        for f in s["fasteners"]:
            groups[w.items[idx[f]].label] = groups.get(w.items[idx[f]].label, 0) + 1
        tools = sorted({w.items[idx[f]].fastener.tool for f in s["fasteners"] if w.items[idx[f]].fastener.tool})
        fx = "; ".join(f"{c} × {lbl}" for lbl, c in groups.items())
        tl = f" ({', '.join(tools)})" if tools else ""
        L = w.items[k].label
        if s.get("with"):
            names: dict[str, int] = {}
            for x in [s["item"]] + s["with"]:
                names[w.items[idx[x]].label] = names.get(w.items[idx[x]].label, 0) + 1
            L = " + ".join(f"{c} × {lbl}" if c > 1 else lbl for lbl, c in names.items())
        if k == w.base:
            text = {"en": f"Place {L} as the base" + (f", then fit {fx}{tl}." if groups else "."),
                    "zh": f"放好基件 {L}" + (f"，再装 {fx}{tl}。" if groups else "。")}
        else:
            text = {"en": f"Fit {L}" + (f", then fasten with {fx}{tl}." if groups else "."),
                    "zh": f"装上 {L}" + (f"，再用 {fx} 固定{tl}。" if groups else "。")}
        steps.append({"index": s["index"], "item": s["item"], **({"with": s["with"]} if s.get("with") else {}),
                      **({"subassembly": True} if s.get("subassembly") else {}),
                      "label": L, "fasteners": s["fasteners"],
                      "tools": tools, "after": [], "text": text})
    return {"schema": "cad2mise/assembly_plan", "version": VERSION, "units": "mm",
            "source": {"file": Path(source).name}, "base": w.ids[w.base], "items": items_json,
            "constraints": [], "order": [], "steps": steps, "warnings": [],
            "note": "order from a hand-written sequence, checked by cad2mise-check"}


def report(w: World, r: dict, lang: str = "zh") -> str:
    mark = {"ok": "✓", "warn": "!", "error": "✗", "info": "·"}
    lines = []
    for s in r["steps"]:
        lines.append(f"{mark[s['level']]} {s['index']:2d}. {s['label']}"
                     + (f"  +{len(s['fasteners'])} fasteners" if s["fasteners"] else "")
                     + (f"  [{dir_label(s['direction'])}]" if s["direction"] else ""))
        for m in s["checks"]:
            if m["level"] == "ok":
                continue
            lines.append(f"      {mark[m['level']]} {m['check']:9s} {m['text'][lang]}")
            for d in (m.get("data") or {}).get("details", []):
                lines.append(f"            {mark['warn' if d['grade'] == 'limited' else 'error']} {d[lang]}")
    sm = r["summary"]
    lines.append("")
    lines.append(f"steps {sm['steps']}: {sm['error_steps']} with errors, {sm['warn_steps']} with warnings only")
    lines.append(f"errors   {sm['errors'] or '-'}")
    lines.append(f"warnings {sm['warnings'] or '-'}")
    lines.append(f"turns of the work {sm['turns']}")
    if sm["loose_at_end"]:
        lines.append("loose at the end: " + ", ".join(short(x) for x in sm["loose_at_end"]))
    if sm["parts_missing"]:
        lines.append("parts not in the sequence: " + ", ".join(short(x) for x in sm["parts_missing"]))
    if sm["fasteners_unused"]:
        lines.append(f"fasteners never used: {len(sm['fasteners_unused'])}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="cad2mise-check", description=__doc__.splitlines()[0])
    ap.add_argument("step", help="STEP assembly file")
    ap.add_argument("--config", help="project YAML (only, unit, base, joints)")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--plan", help="assembly_plan.json to replay")
    src.add_argument("--sequence", help="YAML with a `sequence:` list of item id patterns")
    ap.add_argument("-o", "--out", help="output directory (default: the plan's directory)")
    ap.add_argument("--model", help="model.glb of a cad2mise run on the same STEP and config, copied next to the "
                                    "sequence's plan for the step player")
    ap.add_argument("--no-lookahead", action="store_true", help="skip the lookahead check (faster)")
    ap.add_argument("--lang", default="zh", choices=["zh", "en"])
    ap.add_argument("--contact-tol", type=float, default=0.2)
    args = ap.parse_args(argv)
    import yaml
    config = _config(args.config)
    w = load_world(args.step, config, args.contact_tol)
    base_plan = None
    if args.plan:
        base_plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
        steps = steps_from_plan(w, base_plan)
        out = Path(args.out or Path(args.plan).parent)
    else:
        seq = yaml.safe_load(Path(args.sequence).read_text(encoding="utf-8"))
        steps = steps_from_sequence(w, seq)
        out = Path(args.out or "out_sequence")
    r = check_sequence(w, steps, lookahead=not args.no_lookahead)
    r["source"] = {"step": Path(args.step).name, "plan": Path(args.plan).name if args.plan else None,
                   "sequence": Path(args.sequence).name if args.sequence else None}
    out.mkdir(parents=True, exist_ok=True)
    (out / "check.json").write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
    written = [out / "check.json"]
    if args.sequence:
        plan = plan_from_check(w, r, base_plan, args.step)
        (out / "assembly_plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
        written.append(out / "assembly_plan.json")
        if args.model and Path(args.model).resolve() != (out / "model.glb").resolve():
            shutil.copy(args.model, out / "model.glb")
            written.append(out / "model.glb")
    print(report(w, r, args.lang))
    print("wrote " + ", ".join(str(p) for p in written))
    return 1 if r["summary"]["error_steps"] else 0


if __name__ == "__main__":
    sys.exit(main())
