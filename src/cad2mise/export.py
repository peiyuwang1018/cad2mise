"""Write the outputs of a run: parts.json, assembly_plan.json and a GLB model with one node per item."""
from __future__ import annotations

import json
from pathlib import Path

import trimesh

from .semantics import Item

_COLOURS = {"made": [190, 205, 220, 255], "purchased": [225, 200, 150, 255], "fastener": [120, 125, 135, 255]}


def write_outputs(out_dir: str | Path, items: list[Item], plan: dict) -> dict[str, Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    parts = [dict(p.summary(), item=it.id, kind=it.kind) for it in items for p in it.parts]
    paths = {"parts": out / "parts.json", "plan": out / "assembly_plan.json", "model": out / "model.glb"}
    paths["parts"].write_text(json.dumps(parts, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    paths["plan"].write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    scene = trimesh.Scene()
    for it in items:
        m = it.mesh.copy()
        m.visual.face_colors = _COLOURS[it.kind]
        scene.add_geometry(m, node_name=it.id, geom_name=it.id)
    scene.export(paths["model"])
    return paths
