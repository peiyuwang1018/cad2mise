"""Part semantics: fasteners, purchased parts, tools, and merging parts into units handled as one item.

Everything here works from names and contacts only. Names are hints: a part named after a standard
(ISO 4762, DIN 912, ...) or a supplier number (MGN7C, MSB04-10, 5909K1, ...) is almost certainly bought.
"""
from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field

import numpy as np
import trimesh

from .step_io import Part

# Standards and words that identify fasteners. Order matters: nuts and washers before screws.
_FASTENER_RULES = [
    ("nut", re.compile(r"ISO\s*(4032|4035|7040|10511)|DIN\s*(934|985|439)|\bnut\b|hex\s*nut|mutter|螺母", re.I)),
    ("washer", re.compile(r"ISO\s*(7089|7090|7092)|DIN\s*(125|433)|\bwasher\b|\bshim\b|scheibe|垫圈", re.I)),
    ("screw", re.compile(r"ISO\s*(4762|4014|4017|7380|10642|14579|7045|1207)|DIN\s*(912|933|931|7984|7991|965)"
                         r"|\b(SHCS|BHCS|FHCS)\b|self[ -]?tapp|\bscrew\b|\bbolt\b|schraube|螺钉|螺栓", re.I)),
]
# Shop abbreviations (common in open-source hardware such as Voron) and the standard they stand for.
_ABBREV = {"SHCS": "ISO 4762", "BHCS": "ISO 7380", "FHCS": "ISO 10642"}
# Hex key across flats in mm, by thread size: socket head cap (ISO 4762 / DIN 912), button head
# (ISO 7380) and countersunk (ISO 10642 / DIN 7991) screws.
_HEX_KEY_ISO4762 = {1.6: 1.5, 2.0: 1.5, 2.5: 2.0, 3.0: 2.5, 4.0: 3.0, 5.0: 4.0, 6.0: 5.0,
                    8.0: 6.0, 10.0: 8.0, 12.0: 10.0}
_HEX_KEY_LOW = {2.0: 1.3, 2.5: 1.5, 3.0: 2.0, 4.0: 2.5, 5.0: 3.0, 6.0: 4.0, 8.0: 5.0, 10.0: 6.0, 12.0: 8.0}
_HEX_KEY = {"ISO 4762": _HEX_KEY_ISO4762, "DIN 912": _HEX_KEY_ISO4762, "ISO 7380": _HEX_KEY_LOW,
            "ISO 10642": _HEX_KEY_LOW, "DIN 7991": _HEX_KEY_LOW}
_PURCHASED = re.compile(r"\b(ISO|DIN|EN)\s*\d|^MGN\d|^MSB\d|^\d{4,5}[A-Z]\d+|bearing|lager|轴承"
                        r"|^\s*F?\d{3,5}[- ]?(2RS|ZZ|RS|2Z|Z)\b|\bNEMA\s*\d|stepper|\bGT2\b|\bHTD\s*\d"
                        r"|threaded insert", re.I)
_THREAD = re.compile(r"\bM\s*(\d+(?:\.\d+)?)", re.I)
_LENGTH = re.compile(r"\bM\s*\d+(?:\.\d+)?\s*[x×]\s*(\d+(?:\.\d+)?)", re.I)


@dataclass
class FastenerInfo:
    type: str                    # screw | nut | washer
    thread: float | None         # nominal diameter, mm
    length: float | None         # nominal length, mm (screws)
    standard: str | None         # e.g. "ISO 4762"
    tool: str | None             # e.g. "hex key 2.5 mm"
    source: str = "name"         # shape | name: what recognised it as a fastener
    size_evidence: list | None = None   # [(what, [sizes it allows])]: shape, name, mating fastener
    size_uncertain: bool | None = None  # the evidence does not agree on one size

    def to_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if v is not None}


def reconcile_size(info: FastenerInfo, what: str, sizes: list[float]) -> None:
    """Add a piece of size evidence (the part name, the screw a nut sits on) to a fastener. If the
    evidence so far allows several sizes and this one picks one of them, take it; if it contradicts
    the chosen size, keep the size from the shape and mark it uncertain."""
    if any(w == what for w, _ in (info.size_evidence or [])):
        return
    info.size_evidence = (info.size_evidence or []) + [[what, list(sizes)]]
    allowed = [set(s) for _, s in info.size_evidence if s]
    common = set.intersection(*allowed) if allowed else set()
    if info.thread in common and len(common) == 1:
        info.size_uncertain = None
    elif len(common) == 1:
        info.thread = next(iter(common))
        info.size_uncertain = None
    elif info.thread not in sizes:
        info.size_uncertain = True


@dataclass
class Item:
    """What a person handles in one go: a single part, or a unit of parts that stays together."""

    id: str
    parts: list[Part]
    kind: str                    # made | purchased | fastener
    fastener: FastenerInfo | None = None
    label: str = ""              # name shown to people, e.g. "ISO 4762 - M3 x 12"
    mesh: trimesh.Trimesh = field(default=None, repr=False)
    shape: object = field(default=None, repr=False)   # shapes.Shape when recognised (screw, shoulder, nut, washer)

    def __post_init__(self):
        if self.mesh is None:
            meshes = [p.mesh for p in self.parts]
            self.mesh = meshes[0] if len(meshes) == 1 else trimesh.util.concatenate(meshes)
        if not self.label:
            self.label = _strip_instance(self.parts[0].product if len(self.parts) == 1 else self.id)

    @property
    def axes(self) -> list[np.ndarray]:
        return [a for p in self.parts for a in p.axes]

    @property
    def volume(self) -> float:
        return float(sum(abs(p.mesh.volume) for p in self.parts))


def _strip_instance(name: str) -> str:
    return re.sub(r":\d+$", "", name)


def _generic(name: str) -> bool:
    return name in ("", "?", "SOLID") or name.startswith("=>")


def _unit_label(members: list[Part]) -> str:
    """Name of a unit: its largest member, or the enclosing sub-assembly when that name is generic."""
    name = members[0].product
    if _generic(name):
        common = list(members[0].path)
        for p in members[1:]:
            n = 0
            while n < min(len(common), len(p.path)) and common[n] == p.path[n]:
                n += 1
            common = common[:n]
        name = common[-1] if common else name
    name = _strip_instance(name)
    return name if len(members) == 1 else f"{name} (unit of {len(members)})"


def classify_fastener(name: str) -> FastenerInfo | None:
    for ftype, rx in _FASTENER_RULES:
        if rx.search(name):
            m = _THREAD.search(name)
            thread = float(m.group(1)) if m else None
            m = _LENGTH.search(name)
            length = float(m.group(1)) if m and ftype == "screw" else None
            std = re.search(r"(ISO|DIN)\s*\d+", name, re.I)
            standard = re.sub(r"\s+", " ", std.group(0)).upper() if std else None
            if standard is None:
                ab = re.search(r"\b(SHCS|BHCS|FHCS)\b", name, re.I)
                standard = _ABBREV[ab.group(1).upper()] if ab else None
            tool = None
            if ftype == "screw" and thread in _HEX_KEY.get(standard, {}):
                tool = f"hex key {_HEX_KEY[standard][thread]:g} mm"
            elif ftype == "nut" and thread:
                tool = "wrench"
            return FastenerInfo(ftype, thread, length, standard, tool)
    return None


def is_purchased(name: str) -> bool:
    return bool(_PURCHASED.search(name))


def contact_pairs(meshes: list[trimesh.Trimesh], tol: float = 0.2, samples: int = 1500) -> set[tuple[int, int]]:
    """Index pairs (a < b) whose surfaces come within `tol` mm of each other."""
    pts = [trimesh.sample.sample_surface(m, samples, seed=0)[0] if m.area > 0 else m.vertices for m in meshes]
    pairs = set()
    bounds = [m.bounds for m in meshes]
    for a in range(len(meshes)):
        for b in range(a + 1, len(meshes)):
            lo = np.maximum(bounds[a][0], bounds[b][0]) - tol
            hi = np.minimum(bounds[a][1], bounds[b][1]) + tol
            if np.any(lo > hi):
                continue
            for src, dst in ((a, b), (b, a)):
                p = pts[src]
                p = p[np.all((p >= lo) & (p <= hi), axis=1)]
                if len(p) == 0:
                    continue
                _, dist, _ = trimesh.proximity.closest_point(meshes[dst], p)
                if np.min(dist) < tol:
                    pairs.add((a, b))
                    break
    return pairs


def build_items(parts: list[Part], unit_patterns: list[str] | None = None, contact_tol: float = 0.2) -> list[Item]:
    """Group parts into items.

    A part whose id matches one of `unit_patterns` (shell-style, e.g. "Servo:1/*" or "MGN7*") is merged
    with the other matching parts it touches; each connected group becomes one purchased unit.
    """
    unit_patterns = unit_patterns or []
    pattern_of = [next((k for k, pat in enumerate(unit_patterns) if fnmatch.fnmatch(p.id, pat)), None)
                  for p in parts]
    in_unit = [k is not None for k in pattern_of]
    items: list[Item] = []
    for k in range(len(unit_patterns)):  # parts matched by one pattern are grouped by contact
        idx = [i for i, pk in enumerate(pattern_of) if pk == k]
        if not idx:
            continue
        parent = list(range(len(idx)))

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        for a, b in contact_pairs([parts[i].mesh for i in idx], contact_tol):
            parent[find(a)] = find(b)
        groups: dict[int, list[Part]] = {}
        for g, i in enumerate(idx):
            groups.setdefault(find(g), []).append(parts[i])
        for members in groups.values():
            members.sort(key=lambda p: -abs(p.mesh.volume))
            uid = members[0].id if len(members) == 1 else f"{members[0].id}+{len(members) - 1}"
            items.append(Item(uid, members, "purchased", label=_unit_label(members)))
    for p, u in zip(parts, in_unit):
        if u:
            continue
        it = classify_part(p)
        if it.kind == "made" and p.bodies:
            # a made part of a few separate solids (printed halves, Link1's three bodies) is a few pieces;
            # a bought part of several solids (a pulley with its set screws, a motor) stays one
            items.extend(classify_part(b) for b in p.bodies)
        else:
            items.append(it)
    return items


def classify_part(p: Part) -> Item:
    """Fastener, bought or made part: by shape first, by name second.

    The shape decides whether a part is a screw, nut or washer and gives its size and drive; a name
    such as "ISO 4762 - M3 x 12" only fills in the standard and the nominal length when it agrees.
    A part whose name says fastener but whose shape is not recognised stays a fastener, marked as
    recognised by name (a model with free-form threads, an odd head)."""
    from .shapes import recognise

    name = f"{p.product} {p.name}"
    by_name = classify_fastener(name)
    shape = recognise(p)
    if shape is not None and shape.kind == "pin" and by_name and by_name.type == "screw":
        shape.kind = "screw"            # drawn without its socket; the name says screw
    if shape is not None and shape.kind in ("screw", "nut", "washer"):
        std = by_name.standard if by_name and by_name.standard else shape.standard
        length = shape.length
        if by_name and by_name.length and length and abs(by_name.length - length) <= 1.0:
            length = by_name.length
        tool = shape.tool
        if tool is None and shape.kind == "screw" and by_name:
            tool = by_name.tool
        info = FastenerInfo(shape.kind, shape.thread, length if shape.kind == "screw" else None, std, tool, "shape")
        if shape.size_evidence:
            info.size_evidence = [list(e) for e in shape.size_evidence]
            info.size_uncertain = shape.size_uncertain or None
        if by_name and by_name.thread:
            reconcile_size(info, f"name {p.name!r}", [by_name.thread])
        return Item(p.id, [p], "fastener", info, shape=shape)
    if shape is not None and shape.kind in ("shoulder", "pin"):
        return Item(p.id, [p], "purchased", shape=shape)
    if by_name:
        return Item(p.id, [p], "fastener", by_name)
    bought = is_purchased(name) or p.solids >= 5      # many solids: a bearing, a motor, a cable chain
    return Item(p.id, [p], "purchased" if bought else "made")
