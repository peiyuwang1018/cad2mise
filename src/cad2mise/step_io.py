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
from OCP.GeomAbs import GeomAbs_Cylinder
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPCAFControl import STEPCAFControl_Reader
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDataStd import TDataStd_Name
from OCP.TDF import TDF_Label
from OCP.TDocStd import TDocStd_Document
from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS
from OCP.XCAFDoc import XCAFDoc_DocumentTool, XCAFDoc_ShapeTool

try:  # OCP >= 7.8 exposes NCollection sequences here
    from OCP.collections import Sequence_TDF_Label as _LabelSeq
except ImportError:  # older OCP
    from OCP.TDF import TDF_LabelSequence as _LabelSeq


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


def _mesh_shape(shape, lin_tol: float, ang_tol: float) -> tuple[trimesh.Trimesh, list[np.ndarray]]:
    BRepMesh_IncrementalMesh(shape, lin_tol, False, ang_tol, True)
    verts, faces, axes = [], [], []
    offset = 0
    exp = TopExp_Explorer(shape, TopAbs_FACE)
    while exp.More():
        face = TopoDS.Face_s(exp.Current())
        surf = BRepAdaptor_Surface(face)
        if surf.GetType() == GeomAbs_Cylinder:
            d = surf.Cylinder().Axis().Direction()
            axes.append(np.array([d.X(), d.Y(), d.Z()]))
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
            verts.append(pts)
            faces.append(np.array(tris) - 1 + offset)
            offset += len(pts)
        exp.Next()
    if not verts:
        return trimesh.Trimesh(), axes
    mesh = trimesh.Trimesh(np.vstack(verts), np.vstack(faces), process=True)
    mesh.merge_vertices()
    return mesh, axes


def read_step(path: str | Path, lin_tol: float = 0.1, ang_tol: float = 0.3) -> list[Part]:
    """Return every leaf solid of the STEP assembly as a placed Part."""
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
        mesh, axes = _mesh_shape(shape, lin_tol, ang_tol)
        if mesh.is_empty:
            return
        pid = "/".join(path + [inst])
        base, k = pid, 2
        while pid in used_ids:
            pid, k = f"{base}#{k}", k + 1
        used_ids.add(pid)
        parts.append(Part(pid, inst, _name(referred), list(path), _trsf_matrix(loc), mesh, axes))

    free = _LabelSeq()
    tool.GetFreeShapes(free)
    for i in range(1, free.Length() + 1):
        walk(free.Value(i), TopLoc_Location(), [])
    return parts
