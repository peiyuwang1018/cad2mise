"""Read a STEP assembly into parts: instance names, assembly paths, placed meshes and cylinder axes.

Lengths are in millimetres, as OpenCascade converts STEP units to mm on import.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import trimesh
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.GeomAbs import GeomAbs_Cone, GeomAbs_Cylinder, GeomAbs_Plane, GeomAbs_Sphere, GeomAbs_Torus
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPCAFControl import STEPCAFControl_Reader
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDataStd import TDataStd_Name
from OCP.TDF import TDF_Label
from OCP.TDocStd import TDocStd_Document
from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS
from OCP.XCAFDoc import XCAFDoc_DocumentTool, XCAFDoc_ShapeTool

try:  # OCP >= 7.8 exposes NCollection sequences here
    from OCP.collections import Sequence_TDF_Label as _LabelSeq
except ImportError:  # older OCP
    from OCP.TDF import TDF_LabelSequence as _LabelSeq


@dataclass
class Cylinder:
    """A cylindrical face, in the assembly frame: a shaft surface (convex) or a hole (not convex)."""

    axis: np.ndarray             # unit direction
    point: np.ndarray            # a point on the axis
    radius: float                # mm
    convex: bool                 # True: material inside (shaft, pin); False: material outside (hole, bore)
    area: float                  # mm^2, from the triangulation
    span: tuple[float, float]    # extent along the axis, measured from `point`

    def to_dict(self) -> dict:
        return {"axis": [round(float(v), 5) for v in self.axis], "point": [round(float(v), 4) for v in self.point],
                "radius": round(self.radius, 4), "convex": self.convex, "area": round(self.area, 2),
                "span": [round(self.span[0], 3), round(self.span[1], 3)]}


@dataclass
class Surface:
    """One face of a solid, reduced to what shape recognition needs (assembly frame).

    kind: plane | cylinder | cone | sphere | torus | other. For a plane, `axis` is the outward normal;
    for the others it is the axis of revolution (a sphere has none). `radius` is the radius of a
    cylinder, sphere or the major radius of a torus, and the semi-angle (radians) of a cone.
    """

    kind: str
    axis: np.ndarray | None
    point: np.ndarray            # a point on the axis (plane: on the face; sphere: the centre)
    radius: float
    convex: bool                 # material inside (shaft, outer face) or outside (hole)
    area: float                  # mm^2
    span: tuple[float, float]    # extent along the axis from `point` (plane: (0, 0))
    centroid: np.ndarray         # mean of the face's triangulation nodes


@dataclass
class Part:
    """One placed instance of a solid in the assembly."""

    id: str                      # unique path, e.g. "Gripper_New:1/MGN7C:2"
    name: str                    # instance name, e.g. "MGN7C:2"
    product: str                 # name of the referred shape, e.g. "MGN7C"
    path: list[str]              # instance names of the enclosing sub-assemblies, outermost first
    transform: np.ndarray        # 4x4 placement in the assembly frame
    mesh: trimesh.Trimesh        # triangulated geometry in the assembly frame (mm)
    axes: list[np.ndarray] = field(default_factory=list)  # unit axes of cylindrical faces, assembly frame
    cylinders: list[Cylinder] = field(default_factory=list)  # the cylindrical faces themselves
    surfaces: list[Surface] = field(default_factory=list)    # every face, for shape recognition
    solids: int = 1                                           # solids in this leaf (a bearing has many)
    bodies: list = field(default_factory=list, repr=False)   # one Part per solid, for leaves of 2-4 solids

    def summary(self) -> dict:
        lo, hi = self.mesh.bounds
        return {"id": self.id, "name": self.name, "product": self.product, "path": self.path,
                "bbox_mm": [round(float(v), 2) for v in (hi - lo)],
                "volume_mm3": round(float(abs(self.mesh.volume)), 1)}


def _name(label: TDF_Label) -> str:
    attr = TDataStd_Name()
    if label.FindAttribute(TDataStd_Name.GetID_s(), attr):
        return attr.Get().ToExtString()
    return "?"


def _trsf_matrix(loc: TopLoc_Location) -> np.ndarray:
    t = loc.Transformation()
    m = np.eye(4)
    for r in range(3):
        for c in range(4):
            m[r, c] = t.Value(r + 1, c + 1)
    return m


def _vec(d) -> np.ndarray:
    return np.array([d.X(), d.Y(), d.Z()])


def _surface(surf, face, pts: np.ndarray, area: float) -> Surface:
    rev = face.Orientation() == TopAbs_REVERSED
    t = surf.GetType()
    cen = pts.mean(axis=0)
    if t == GeomAbs_Plane:
        pl = surf.Plane()
        n = _vec(pl.Axis().Direction())
        if pl.Position().Direct() == rev:
            n = -n
        return Surface("plane", n, cen, 0.0, True, area, (0.0, 0.0), cen)
    if t in (GeomAbs_Cylinder, GeomAbs_Cone, GeomAbs_Torus):
        g = surf.Cylinder() if t == GeomAbs_Cylinder else surf.Cone() if t == GeomAbs_Cone else surf.Torus()
        a, o = _vec(g.Axis().Direction()), _vec(g.Axis().Location())
        r = g.Radius() if t == GeomAbs_Cylinder else g.SemiAngle() if t == GeomAbs_Cone else g.MajorRadius()
        convex = g.Position().Direct() != rev
        s = (pts - o) @ a
        kind = {GeomAbs_Cylinder: "cylinder", GeomAbs_Cone: "cone", GeomAbs_Torus: "torus"}[t]
        return Surface(kind, a, o, float(r), bool(convex), area, (float(s.min()), float(s.max())), cen)
    if t == GeomAbs_Sphere:
        sp = surf.Sphere()
        return Surface("sphere", None, _vec(sp.Location()), float(sp.Radius()), sp.Position().Direct() != rev,
                       area, (0.0, 0.0), cen)
    return Surface("other", None, cen, 0.0, True, area, (0.0, 0.0), cen)


def _mesh_shape(shape, lin_tol: float, ang_tol: float, surfaces: list | None = None
                ) -> tuple[trimesh.Trimesh, list[np.ndarray], list[Cylinder]]:
    BRepMesh_IncrementalMesh(shape, lin_tol, False, ang_tol, True)
    verts, faces, axes, cylinders = [], [], [], []
    offset = 0
    exp = TopExp_Explorer(shape, TopAbs_FACE)
    while exp.More():
        face = TopoDS.Face_s(exp.Current())
        surf = BRepAdaptor_Surface(face)
        cyl = None
        if surf.GetType() == GeomAbs_Cylinder:
            c = surf.Cylinder()
            d, o = c.Axis().Direction(), c.Axis().Location()
            axes.append(np.array([d.X(), d.Y(), d.Z()]))
            # gp_Cylinder's normal points away from the axis in a direct frame; a reversed face flips it
            convex = c.Position().Direct() != (face.Orientation() == TopAbs_REVERSED)
            cyl = (axes[-1], np.array([o.X(), o.Y(), o.Z()]), float(c.Radius()), bool(convex))
        loc = TopLoc_Location()
        tri = BRep_Tool.Triangulation_s(face, loc)
        if tri is not None:
            m = _trsf_matrix(loc)
            pts = np.array([[tri.Node(i).X(), tri.Node(i).Y(), tri.Node(i).Z()]
                            for i in range(1, tri.NbNodes() + 1)])
            pts = pts @ m[:3, :3].T + m[:3, 3]
            tris = []
            for i in range(1, tri.NbTriangles() + 1):
                t = tri.Triangle(i)
                a, b, c = t.Value(1), t.Value(2), t.Value(3)
                tris.append((a, c, b) if face.Orientation() == TopAbs_REVERSED else (a, b, c))
            if len(tris):
                t = np.array(tris) - 1
                area = 0.5 * float(np.linalg.norm(np.cross(pts[t[:, 1]] - pts[t[:, 0]], pts[t[:, 2]] - pts[t[:, 0]]), axis=1).sum())
            if cyl is not None and len(tris):
                s = (pts - cyl[1]) @ cyl[0]
                cylinders.append(Cylinder(cyl[0], cyl[1], cyl[2], cyl[3], area, (float(s.min()), float(s.max()))))
            if surfaces is not None and len(tris):
                surfaces.append(_surface(surf, face, pts, area))
            verts.append(pts)
            faces.append(np.array(tris) - 1 + offset)
            offset += len(pts)
        exp.Next()
    if not verts:
        return trimesh.Trimesh(), axes, cylinders
    mesh = trimesh.Trimesh(np.vstack(verts), np.vstack(faces), process=True)
    mesh.merge_vertices()
    return mesh, axes, cylinders


def read_step(path: str | Path, lin_tol: float = 0.1, ang_tol: float = 0.3, split: list[str] | None = None) -> list[Part]:
    """Return every leaf solid of the STEP assembly as a placed Part.

    A leaf whose id matches one of the `split` patterns and holds several solids (a CAD part made of
    separate bodies that are really separate pieces) becomes one Part per solid, with ids
    "<leaf id>/body1", "<leaf id>/body2", ... in the order the file stores them."""
    import fnmatch
    split = split or []
    doc = TDocStd_Document(TCollection_ExtendedString("cad2mise"))
    reader = STEPCAFControl_Reader()
    reader.SetNameMode(True)
    if reader.ReadFile(str(path)) != IFSelect_RetDone:
        raise IOError(f"cannot read STEP file {path}")
    reader.Transfer(doc)
    tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())

    parts: list[Part] = []
    used_ids: set[str] = set()

    def walk(label: TDF_Label, loc: TopLoc_Location, path: list[str]):
        referred = TDF_Label()
        if XCAFDoc_ShapeTool.IsReference_s(label):
            XCAFDoc_ShapeTool.GetReferredShape_s(label, referred)
            loc = loc.Multiplied(XCAFDoc_ShapeTool.GetLocation_s(label))
        else:
            referred = label
        inst = _name(label)
        if XCAFDoc_ShapeTool.IsAssembly_s(referred):
            comps = _LabelSeq()
            XCAFDoc_ShapeTool.GetComponents_s(referred, comps, False)
            sub = path + [inst] if label != referred else path  # the root assembly is not part of the path
            for i in range(1, comps.Length() + 1):
                walk(comps.Value(i), loc, sub)
            return
        shape = XCAFDoc_ShapeTool.GetShape_s(referred).Moved(loc)
        pid = "/".join(path + [inst])
        base, k = pid, 2
        while pid in used_ids:
            pid, k = f"{base}#{k}", k + 1
        used_ids.add(pid)
        solids = []
        exp = TopExp_Explorer(shape, TopAbs_SOLID)
        while exp.More():
            solids.append(exp.Current())
            exp.Next()
        if len(solids) > 1 and any(fnmatch.fnmatch(pid, s) for s in split):
            for n, sol in enumerate(solids, 1):
                surfs: list = []
                mesh, axes, cylinders = _mesh_shape(sol, lin_tol, ang_tol, surfs)
                if not mesh.is_empty:
                    parts.append(Part(f"{pid}/body{n}", f"body{n}", f"{_name(referred)} body{n}", list(path) + [inst],
                                      _trsf_matrix(loc), mesh, axes, cylinders, surfs, 1))
            return
        surfs = []
        mesh, axes, cylinders = _mesh_shape(shape, lin_tol, ang_tol, surfs)
        if mesh.is_empty:
            return
        part = Part(pid, inst, _name(referred), list(path), _trsf_matrix(loc), mesh, axes, cylinders,
                    surfs, max(1, len(solids)))
        if 2 <= len(solids) <= 4:   # kept at hand: a made part of a few bodies is usually a few pieces
            for n, sol in enumerate(solids, 1):
                sb: list = []
                m2, a2, c2 = _mesh_shape(sol, lin_tol, ang_tol, sb)
                if not m2.is_empty:
                    part.bodies.append(Part(f"{pid}/body{n}", f"body{n}", f"{_name(referred)} body{n}",
                                            list(path) + [inst], _trsf_matrix(loc), m2, a2, c2, sb, 1))
        parts.append(part)

    free = _LabelSeq()
    tool.GetFreeShapes(free)
    for i in range(1, free.Length() + 1):
        walk(free.Value(i), TopLoc_Location(), [])
    return parts


# ----------------------------------------------------------------------------- tree and extraction

def _load_doc(path: str | Path):
    doc = TDocStd_Document(TCollection_ExtendedString("cad2mise"))
    reader = STEPCAFControl_Reader()
    reader.SetNameMode(True)
    if reader.ReadFile(str(path)) != IFSelect_RetDone:
        raise IOError(f"cannot read STEP file {path}")
    reader.Transfer(doc)
    return doc, XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())


def walk_leaves(path: str | Path):
    """Yield (id, instance name, product name, assembly path, located shape) for every leaf solid,
    without meshing. Ids are the same as read_step's."""
    doc, tool = _load_doc(path)
    used: set[str] = set()
    out = []

    def walk(label, loc, apath):
        referred = TDF_Label()
        if XCAFDoc_ShapeTool.IsReference_s(label):
            XCAFDoc_ShapeTool.GetReferredShape_s(label, referred)
            loc = loc.Multiplied(XCAFDoc_ShapeTool.GetLocation_s(label))
        else:
            referred = label
        inst = _name(label)
        if XCAFDoc_ShapeTool.IsAssembly_s(referred):
            comps = _LabelSeq()
            XCAFDoc_ShapeTool.GetComponents_s(referred, comps, False)
            sub = apath + [inst] if label != referred else apath
            for i in range(1, comps.Length() + 1):
                walk(comps.Value(i), loc, sub)
            return
        shape = XCAFDoc_ShapeTool.GetShape_s(referred)
        if shape.IsNull():
            return
        pid = "/".join(apath + [inst])
        base, k = pid, 2
        while pid in used:
            pid, k = f"{base}#{k}", k + 1
        used.add(pid)
        out.append((pid, inst, _name(referred), list(apath), shape, loc))

    free = _LabelSeq()
    tool.GetFreeShapes(free)
    for i in range(1, free.Length() + 1):
        walk(free.Value(i), TopLoc_Location(), [])
    return out, doc


def print_tree(path: str | Path, depth: int = 3) -> str:
    """Assembly tree down to `depth` levels with the number of leaf solids under each node."""
    leaves, _ = walk_leaves(path)
    counts: dict[tuple, int] = {}
    for pid, inst, prod, apath, _, _ in leaves:
        for d in range(1, min(depth, len(apath)) + 1):
            counts[tuple(apath[:d])] = counts.get(tuple(apath[:d]), 0) + 1
    lines = [f"{len(leaves)} leaf solids"]
    for key in sorted(counts):
        lines.append("  " * (len(key) - 1) + f"{key[-1]}  [{counts[key]}]")
    return "\n".join(lines)


def extract_step(path: str | Path, patterns: list[str], out: str | Path, name: str = "extract") -> int:
    """Write the leaf solids whose id matches any of the fnmatch patterns to a new STEP file, keeping
    their assembly paths, instance names and placement. Returns the number of solids written."""
    import fnmatch

    from OCP.STEPCAFControl import STEPCAFControl_Writer
    from OCP.STEPControl import STEPControl_AsIs

    leaves, _ = walk_leaves(path)
    sel = [lf for lf in leaves if any(fnmatch.fnmatch(lf[0], p) for p in patterns)]
    if not sel:
        raise ValueError("no solid matches the patterns")
    doc = TDocStd_Document(TCollection_ExtendedString("cad2mise-extract"))
    st = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    root = st.NewShape()
    TDataStd_Name.Set_s(root, TCollection_ExtendedString(name, True))
    asm: dict[tuple, TDF_Label] = {(): root}

    def assembly(key: tuple) -> TDF_Label:
        if key in asm:
            return asm[key]
        parent = assembly(key[:-1])
        lab = st.NewShape()
        TDataStd_Name.Set_s(lab, TCollection_ExtendedString(key[-1], True))
        asm[key] = lab
        comp = st.AddComponent(parent, lab, TopLoc_Location())
        TDataStd_Name.Set_s(comp, TCollection_ExtendedString(key[-1], True))
        return lab

    for pid, inst, prod, apath, shape, loc in sel:
        parent = assembly(tuple(apath))
        prod_lab = st.AddShape(shape, False)
        TDataStd_Name.Set_s(prod_lab, TCollection_ExtendedString(prod, True))
        comp = st.AddComponent(parent, prod_lab, loc)
        TDataStd_Name.Set_s(comp, TCollection_ExtendedString(inst, True))
    st.UpdateAssemblies()
    w = STEPCAFControl_Writer()
    w.SetNameMode(True)
    w.Transfer(doc, STEPControl_AsIs)
    w.Write(str(out))
    return len(sel)
