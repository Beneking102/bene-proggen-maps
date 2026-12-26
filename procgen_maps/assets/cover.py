"""The ground cover assets: grass tufts, wild flowers, ferns and stones.

Each is one small shared mesh that assets/scatter.py instances by the ten
thousand. `share` is the fraction of all placed cover a kind gets; the
grass variants split whatever is left.
"""
import random
from dataclasses import dataclass

from . import foliage

_MESH_PREFIX = "ProcgenMaps_Cover_"


@dataclass(frozen=True)
class CoverAsset:
    """One ground cover mesh."""
    name: str
    kind: str       # 'grass' | 'flower' | 'fern' | 'stone'
    share: float = 0.0


# Grass first: the scatter node tree relies on it.
COVER_ASSETS = (CoverAsset("grass_a", "grass"), CoverAsset("grass_b", "grass"), CoverAsset("grass_c", "grass"),
                CoverAsset("flower_white", "flower", 0.012), CoverAsset("flower_yellow", "flower", 0.014),
                CoverAsset("fern", "fern", 0.006), CoverAsset("stone", "stone", 0.004))


def get_or_build_meshes():
    """The cover meshes in COVER_ASSETS order (each built once)."""
    import bpy

    return [bpy.data.meshes.get(_MESH_PREFIX + asset.name) or _build(asset) for asset in COVER_ASSETS]


def _build(asset: CoverAsset):
    import bpy

    from ..materials import prop_mat

    if asset.kind == "stone":
        return _build_stone(_MESH_PREFIX + asset.name)
    materials = ["cover_grass"]
    if asset.kind == "grass":
        height = {"a": 0.16, "b": 0.24, "c": 0.12}[asset.name[-1]]
        verts, faces, normals = foliage.grass_tuft(26, height, 0.17, asset.name)
        slots = [0] * len(faces)
    elif asset.kind == "fern":
        verts, faces, normals = foliage.fern(8, 0.5, asset.name)
        slots = [0] * len(faces)
        materials = ["cover_fern"]
    else:
        verts, faces, normals = foliage.grass_tuft(9, 0.20, 0.08, asset.name)
        slots = [0] * len(faces)
        # Petals: one small six-sided head on every third blade tip.
        import math
        for blade in range(0, 9, 3):
            x, y, z = verts[blade * 5 + 4]
            start = len(verts)
            verts += [(x + 0.022 * math.cos(math.tau * k / 6), y + 0.022 * math.sin(math.tau * k / 6), z) for k in range(6)]
            normals += [(0.0, 0.0, 1.0)] * 6
            faces.append(tuple(range(start, start + 6)))
            slots.append(1)
        materials.append("cover_" + asset.name)
    mesh = bpy.data.meshes.new(_MESH_PREFIX + asset.name)
    mesh.from_pydata(verts, [], faces)
    mesh.update(calc_edges=True)
    for key in materials:
        mesh.materials.append(prop_mat.get_or_create_prop_material(key))
    mesh.polygons.foreach_set("material_index", slots)
    mesh.polygons.foreach_set("use_smooth", [True] * len(faces))
    mesh.normals_split_custom_set_from_vertices(normals)
    return mesh


def _build_stone(name):
    import bmesh
    import bpy

    from ..materials import prop_mat

    rng = random.Random("stone")
    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=2, radius=0.09)
    for vert in bm.verts:
        vert.co *= rng.uniform(0.82, 1.12)
        vert.co.z = max(vert.co.z * 0.6, -0.03)
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    mesh.polygons.foreach_set("use_smooth", [True] * len(mesh.polygons))
    mesh.materials.append(prop_mat.get_or_create_prop_material("cover_stone"))
    return mesh
