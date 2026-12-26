"""Central asset spawning and LOD.

Builds each (asset_id, detail) primitive mesh exactly once, storing it in an
unlinked "source" Collection referenced by Blender's Instance Collection
mechanism - so placing thousands of props costs one lightweight Empty object
each, not thousands of independent mesh datablocks. `update_lod` cheaply
re-points already-spawned Empties at a different detail's source collection
based on distance from the camera; the geometry for every detail level is
built once and cached, so LOD switching never rebuilds meshes.
"""
import math
import random

from . import foliage, library
from ..materials import prop_mat

_source_collection_cache = {}  # (asset_id, detail) -> bpy.types.Collection (never linked into the scene)

_TREE_SWAY_FREQ_RANGE = (0.02, 0.04)       # radians/frame; a full cycle every ~150-300 frames
_TREE_SWAY_AMPLITUDE_RANGE = (0.012, 0.027)  # radians; ~0.7-1.5 degrees, subtle rather than cartoonish


def spawn(asset_id: str, location, rotation_z: float = 0.0, scale: float = 1.0,
          detail: str = "high", collection=None, sway: bool = True):
    """Create one Instance-Collection Empty of `asset_id` at `location`. Returns the Empty object.
    Trees get wind drivers unless `sway` is off (assets/scatter.py's exports)."""
    import bpy

    source_collection = _get_or_build_instance_source(asset_id, detail)

    empty = bpy.data.objects.new(f"{asset_id}_inst", None)
    empty.location = location
    empty.rotation_euler = (0.0, 0.0, rotation_z)
    empty.scale = (scale, scale, scale)
    empty.instance_type = 'COLLECTION'
    empty.instance_collection = source_collection
    empty["procgen_maps_asset_id"] = asset_id
    empty["procgen_maps_lod_detail"] = detail

    target = collection if collection is not None else bpy.context.scene.collection
    target.objects.link(empty)

    if sway and library.get_asset(asset_id).category == "tree":
        _add_tree_sway_drivers(empty)

    return empty


def _add_tree_sway_drivers(empty):
    """A subtle, driver-based back-and-forth sway on the Empty's own X/Y
    rotation (Z is left alone - that's the placement yaw set in `spawn`) -
    no keyframes, so it costs nothing to generate for thousands of trees.
    Each tree's own (rounded, so still deterministic for a given layout)
    location seeds its own frequency/phase/amplitude, so a row of trees
    sways out of sync with its neighbors instead of like one rigid grid."""
    seed = hash((round(empty.location[0], 3), round(empty.location[1], 3))) & 0xFFFFFFFF
    rng = random.Random(seed)

    for axis_index in (0, 1):
        freq = rng.uniform(*_TREE_SWAY_FREQ_RANGE)
        amplitude = rng.uniform(*_TREE_SWAY_AMPLITUDE_RANGE)
        phase = rng.uniform(0.0, 6.2831853)
        fcurve = empty.driver_add("rotation_euler", axis_index)
        fcurve.driver.type = 'SCRIPTED'
        fcurve.driver.expression = f"sin(frame*{freq:.5f}+{phase:.5f})*{amplitude:.5f}"


def update_lod(empties, camera_location, high_distance, medium_distance):
    """Re-point each previously-spawned Empty's `instance_collection` to the
    detail level appropriate for its distance from `camera_location`."""
    import mathutils

    cam_co = mathutils.Vector(camera_location)
    for empty in empties:
        asset_id = empty.get("procgen_maps_asset_id")
        if not asset_id:
            continue
        distance = (empty.location - cam_co).length
        if distance <= high_distance:
            detail = "high"
        elif distance <= medium_distance:
            detail = "medium"
        else:
            detail = "low"

        if empty.get("procgen_maps_lod_detail") == detail:
            continue
        empty.instance_collection = _get_or_build_instance_source(asset_id, detail)
        empty["procgen_maps_lod_detail"] = detail


def _get_or_build_instance_source(asset_id: str, detail: str):
    """Return the (lazily built) source Collection containing exactly one
    master mesh object for (asset_id, detail). Intentionally never linked
    into the scene - it exists only to be referenced by Empties'
    `instance_collection`, so the geometry is stored once no matter how many
    instances are placed."""
    import bpy

    key = (asset_id, detail)
    cached = _source_collection_cache.get(key)
    try:
        if cached is not None and cached.name in bpy.data.collections:
            return cached
    except ReferenceError:
        pass   # the cached collection was removed behind our back (orphan purge, file reload): rebuild

    mesh = get_or_build_mesh(asset_id, detail)
    master_obj = bpy.data.objects.new(f"ProcgenMaps_AssetMaster_{asset_id}_{detail}", mesh)

    source_collection = bpy.data.collections.new(f"ProcgenMaps_AssetSrc_{asset_id}_{detail}")
    source_collection.objects.link(master_obj)

    _source_collection_cache[key] = source_collection
    return source_collection


def release_sources(keys):
    """Drop source collections that were only built for an export."""
    import bpy

    for key in keys:
        source = _source_collection_cache.pop(key, None)
        try:
            masters = list(source.objects) if source is not None else []
            meshes = [master.data for master in masters]
            bpy.data.batch_remove(masters)
            bpy.data.batch_remove([mesh for mesh in meshes if mesh is not None and mesh.users == 0])
            if source is not None:
                bpy.data.collections.remove(source)
        except ReferenceError:
            pass    # already gone


def get_or_build_mesh(asset_id: str, detail: str):
    """The shared mesh of (asset_id, detail), built on first use."""
    import bpy

    name = f"ProcgenMaps_Asset_{asset_id}_{detail}"
    existing = bpy.data.meshes.get(name)
    if existing is not None:
        return existing
    return _build_primitive_mesh(name, library.get_asset(asset_id).builder(detail))


_PART_MATERIALS_BY_KIND = {
    "tree": ("tree_trunk", "tree_canopy"),
    "lamp": ("lamp_pole", "lamp_head"),
    "bench": ("bench",),
    "car": ("car", "car_glass", "car_tyre", "car_light", "car_taillight"),
    "sign": ("sign_pole", "sign_board"),
    "bush": ("bush_leaf",),
    "hedge": ("bush_leaf",),
    "planter": ("fountain_stone", "bush_leaf"),
    "trash_bin": ("street_metal", "car_tyre"),
    "hydrant": ("hydrant_red", "car_light"),
    "bike_rack": ("furniture_metal", "furniture_metal", "car_tyre", "hydrant_red", "bike_blue"),
    "rooftop_unit": ("rooftop_unit",),
    "rooftop_tank": ("furniture_metal", "rooftop_tank"),
    "antenna_mast": ("furniture_metal",),
    "fountain": ("fountain_stone", "fountain_water"),
    "parking_lot": ("parking_asphalt", "parking_line"),
    "bed": ("furniture_soft",),
    "table": ("furniture_wood",),
    "chair": ("furniture_wood",),
    "shelf": ("furniture_wood",),
    "desk": ("furniture_wood",),
    "counter": ("furniture_wood",),
    "crate": ("furniture_crate",),
    "machinery": ("furniture_metal",),
}


def _build_primitive_mesh(name: str, params: dict):
    import bmesh
    import bpy

    bm = bmesh.new()
    kind = params["kind"]
    part_faces = []  # list of (material_index, [BMFace, ...]) in build order
    leaf_verts, leaf_normals = [], []   # BMVerts of the leaves and their custom normals (detailed trees only)

    if kind == "tree" and params["leafy"]:
        height, r = params["height"], params["canopy_radius"]
        conifer = params["canopy_shape"] == "cone"
        part_faces.append((0, _add_cone(bm, params["trunk_radius"] * 1.25, params["trunk_radius"] * (0.15 if conifer else 0.6),
                                         height * (0.95 if conifer else 0.62), params["segments"],
                                         z_offset=height * (0.475 if conifer else 0.31))))
        if conifer:
            leaves = foliage.conifer_crown(r * 1.15, height * 0.82, height * 0.2, 1700, name)
        else:
            lobes = foliage.crown_lobes(params["canopy_shape"], r, height * 0.55 + r * 0.55, params["seed"])
            for (x, y, z, _lobe_radius) in lobes[1:-1:2]:       # a branch into every other lobe
                part_faces.append((0, _add_strut(bm, (0.0, 0.0, height * 0.40), (x * 0.9, y * 0.9, z),
                                                 params["trunk_radius"] * 0.5, params["trunk_radius"] * 0.2, 5)))
            # A dark core per lobe keeps the sky from showing through the leaf shell.
            for (x, y, z, lobe_radius) in lobes:
                part_faces.append((1, _add_icosphere(bm, lobe_radius * 0.78, 2, x_offset=x, y_offset=y, z_offset=z)))
            leaves = foliage.leaf_crown(lobes, 3600, 0.17 * r ** 0.5, name)
        points, leaf_faces, leaf_normals = leaves
        leaf_verts = [bm.verts.new(co) for co in points]
        part_faces.append((1, [bm.faces.new([leaf_verts[i] for i in face]) for face in leaf_faces]))

    elif kind == "tree":
        part_faces.append((0, _add_cone(bm, params["trunk_radius"], params["trunk_radius"], params["height"] * 0.4,
                                         max(4, params["segments"] // 2), z_offset=params["height"] * 0.2)))
        # The same outline as the leafy tree (its seed: the high mesh's name),
        # so nothing jumps where the detail distance switches over.
        height, r = params["height"], params["canopy_radius"]
        if params["canopy_shape"] == "cone":
            for i, (low, high, wide) in enumerate(((0.20, 0.56, 1.0), (0.42, 0.78, 0.72), (0.64, 1.03, 0.45))):
                part_faces.append((1, _add_cone(bm, r * 1.1 * wide, r * 0.12 * (2 - i), height * (high - low),
                                                params["segments"] + 3, z_offset=height * (low + high) / 2.0)))
        else:
            lobes = foliage.crown_lobes(params["canopy_shape"], r, height * 0.55 + r * 0.55, params["seed"])
            for (x, y, z, lobe_radius) in [lobes[0]] + lobes[1::2]:
                part_faces.append((1, _add_icosphere(bm, lobe_radius * 1.02, 1, x_offset=x, y_offset=y, z_offset=z)))

    elif kind == "lamp" and params["segments"] > 4:
        # A lantern: foot, tapered pole, glass between a ring and a cap.
        r, h, seg = params["pole_radius"], params["height"], params["segments"]
        for r1, r2, z0, z1 in ((r * 2.6, r * 2.2, -0.15, 0.10), (r * 2.0, r * 1.5, 0.10, 0.62), (r * 1.8, r * 1.8, 0.62, 0.68),
                               (r, r * 0.75, 0.68, h - 0.24), (0.10, 0.15, h - 0.24, h - 0.19)):
            part_faces.append((0, _add_cone(bm, r1, r2, z1 - z0, seg, z_offset=(z0 + z1) / 2.0)))
        part_faces.append((1, _add_cone(bm, 0.13, 0.20, 0.34, seg, z_offset=h - 0.02)))
        part_faces.append((0, _add_cone(bm, 0.27, 0.07, 0.13, seg, z_offset=h + 0.215)))
        part_faces.append((0, _add_icosphere(bm, 0.05, 1, z_offset=h + 0.31)))

    elif kind == "lamp":
        part_faces.append((0, _add_cone(bm, params["pole_radius"], params["pole_radius"], params["height"],
                                         params["segments"], z_offset=params["height"] / 2.0)))
        part_faces.append((1, _add_icosphere(bm, params["head_radius"], 1, z_offset=params["height"])))

    elif kind == "bench":
        part_faces.append((0, _add_cube(bm, (params["width"], params["depth"], 0.08),
                                         z_offset=params["height"] * 0.5)))
        if params["detailed"]:
            part_faces.append((0, _add_cube(bm, (params["width"], 0.06, params["height"]),
                                             z_offset=params["height"], y_offset=-params["depth"] / 2.0)))

    elif kind == "car":
        length, width, height = params["length"], params["width"], params["height"]
        # Side profiles (x, z) as fractions of length and height, extruded across the width.
        body = ((-0.50, 0.18), (0.49, 0.18), (0.50, 0.42), (0.46, 0.52), (0.20, 0.62), (-0.34, 0.65), (-0.49, 0.60))
        cabin = ((-0.36, 0.63), (0.21, 0.61), (0.06, 0.97), (-0.24, 1.0))
        part_faces.append((0, _add_prism(bm, [(x * length, z * height) for x, z in body], width, width * 0.94)))
        part_faces.append((1, _add_prism(bm, [(x * length, z * height) for x, z in cabin], width * 0.88, width * 0.72)))
        part_faces.append((0, _add_prism(bm, [(x * length, z * height) for x, z in
                                               ((-0.235, 0.985), (0.055, 0.955), (0.05, 1.0), (-0.23, 1.03))],
                                          width * 0.74, width * 0.70)))
        for sx in (-0.31, 0.31):
            for side in (-1.0, 1.0):
                part_faces.append((2, _add_wheel(bm, sx * length, side * width * 0.44, height * 0.23, 0.2,
                                                  params["segments"] + 4)))
        for x, slot in ((0.488, 3), (-0.492, 4)):
            for side in (-1.0, 1.0):
                lens = _add_cube(bm, (0.05, width * 0.22, height * 0.09), z_offset=height * 0.47, y_offset=side * width * 0.34)
                for vert in {vert for face in lens for vert in face.verts}:
                    vert.co.x += x * length
                part_faces.append((slot, lens))

    elif kind == "sign":
        part_faces.append((0, _add_cone(bm, 0.04, 0.04, params["pole_height"], 6,
                                         z_offset=params["pole_height"] / 2.0)))
        part_faces.append((1, _add_cube(bm, (params["board_width"], 0.04, params["board_height"]),
                                         z_offset=params["pole_height"])))

    elif kind in ("bush", "hedge", "planter"):
        leaf_slot, detailed = 0, params["leafy"]
        if kind == "planter":
            leaf_slot = 1
            part_faces.append((0, _add_cube(bm, (1.1, 0.46, 0.50), z_offset=0.22)))
            part_faces.append((0, _add_cube(bm, (1.18, 0.54, 0.07), z_offset=0.46)))
            lobes = [(-0.32, 0.0, 0.60, 0.24), (0.03, 0.02, 0.66, 0.28), (0.35, -0.02, 0.58, 0.22)]
        elif kind == "bush":
            r = params["radius"]
            lobes = [(0.0, 0.0, r * 0.55, r * 0.72), (r * 0.5, r * 0.22, r * 0.35, r * 0.5), (-r * 0.42, r * 0.3, r * 0.4, r * 0.5),
                     (-r * 0.08, -r * 0.5, r * 0.32, r * 0.48)]
        if kind == "hedge":
            size = params["size"]
            core = tuple(axis * (0.86 if detailed else 1.0) for axis in size)
            part_faces.append((0, _add_cube(bm, core, z_offset=core[2] / 2.0 - 0.25)))
            leaves = foliage.box_crown(size, -0.25, 900, 0.10, name) if detailed else None
        else:
            for (x, y, z, radius) in lobes:
                part_faces.append((leaf_slot, _add_icosphere(bm, radius * (0.8 if detailed else 1.0), 1,
                                                             x_offset=x, y_offset=y, z_offset=z)))
            leaves = foliage.leaf_crown(lobes, 260 if kind == "planter" else 620, 0.09, name) if detailed else None
        if leaves is not None:
            points, leaf_faces, leaf_normals = leaves
            leaf_verts = [bm.verts.new(co) for co in points]
            part_faces.append((leaf_slot, [bm.faces.new([leaf_verts[i] for i in face]) for face in leaf_faces]))

    elif kind == "trash_bin":
        seg = params["segments"] + 2
        part_faces.append((0, _add_cone(bm, 0.17, 0.21, 0.95, seg, z_offset=0.325)))
        part_faces.append((0, _add_cone(bm, 0.235, 0.235, 0.05, seg, z_offset=0.80)))
        part_faces.append((1, _add_cone(bm, 0.17, 0.17, 0.012, seg, z_offset=0.827)))

    elif kind == "hydrant":
        seg = params["segments"]
        for r1, r2, z0, z1 in ((0.17, 0.17, -0.12, 0.05), (0.10, 0.10, 0.05, 0.55), (0.14, 0.14, 0.50, 0.55), (0.13, 0.05, 0.55, 0.68),
                               (0.035, 0.035, 0.68, 0.74)):
            part_faces.append((0, _add_cone(bm, r1, r2, z1 - z0, seg, z_offset=(z0 + z1) / 2.0)))
        part_faces.append((1, _add_strut(bm, (-0.18, 0.0, 0.38), (0.18, 0.0, 0.38), 0.055, 0.055, seg)))
        part_faces.append((1, _add_strut(bm, (0.0, 0.0, 0.34), (0.0, -0.19, 0.34), 0.07, 0.07, seg)))

    elif kind == "bike_rack":
        for x in (-0.9, -0.3, 0.3, 0.9):
            for a, b in (((x, -0.3, -0.1), (x, -0.3, 0.78)), ((x, 0.3, -0.1), (x, 0.3, 0.78)), ((x, -0.3, 0.76), (x, 0.3, 0.76))):
                part_faces.append((0, _add_strut(bm, a, b, 0.024, 0.024, 5)))
        for index, x in enumerate((-0.78, 0.18) if params["segments"] > 4 else ()):
            for y in (-0.52, 0.52):
                rim = [(x, y + 0.33 * math.cos(math.tau * i / 12), 0.34 + 0.33 * math.sin(math.tau * i / 12)) for i in range(13)]
                for a, b in zip(rim, rim[1:]):
                    part_faces.append((2, _add_strut(bm, a, b, 0.02, 0.02, 4)))
            for a, b in (((x, -0.52, 0.34), (x, -0.42, 0.86)), ((x, -0.44, 0.74), (x, 0.0, 0.32)), ((x, 0.0, 0.32), (x, 0.18, 0.84)),
                         ((x, -0.43, 0.78), (x, 0.15, 0.76)), ((x, 0.52, 0.34), (x, 0.15, 0.76)), ((x, 0.52, 0.34), (x, 0.0, 0.32))):
                part_faces.append((3 + index, _add_strut(bm, a, b, 0.018, 0.018, 5)))
            part_faces.append((2, _add_strut(bm, (x, 0.06, 0.86), (x, 0.30, 0.86), 0.05, 0.07, 5)))      # saddle
            part_faces.append((2, _add_strut(bm, (x - 0.24, -0.40, 0.90), (x + 0.24, -0.40, 0.90), 0.015, 0.015, 5)))

    elif kind == "rooftop_unit":
        part_faces.append((0, _add_cube(bm, (params["width"], params["depth"], params["height"]),
                                         z_offset=params["height"] / 2.0)))

    elif kind == "rooftop_tank":
        r, h, legs = params["radius"], params["height"], params["leg_height"]
        segments = params["segments"]
        for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            leg = _add_cube(bm, (0.12, 0.12, legs), z_offset=legs / 2.0)
            for vert in {vert for face in leg for vert in face.verts}:
                vert.co.x += sx * r * 0.6
                vert.co.y += sy * r * 0.6
            part_faces.append((0, leg))
        part_faces.append((1, _add_cone(bm, r, r, h, segments, z_offset=legs + h / 2.0)))
        part_faces.append((1, _add_cone(bm, r, r * 0.3, 0.5, segments, z_offset=legs + h + 0.25)))

    elif kind == "antenna_mast":
        r, h = params["radius"], params["height"]
        part_faces.append((0, _add_cone(bm, r * 2.5, r * 2.5, 0.3, params["segments"], z_offset=0.15)))
        part_faces.append((0, _add_cone(bm, r, r * 0.5, h, params["segments"], z_offset=h / 2.0)))
        part_faces.append((0, _add_cube(bm, (1.2, 0.05, 0.05), z_offset=h * 0.75)))
        part_faces.append((0, _add_cube(bm, (0.05, 1.2, 0.05), z_offset=h * 0.9)))

    elif kind == "fountain":
        base_r = params["base_radius"]
        base_h = params["base_height"]
        segments = params["segments"]
        part_faces.append((0, _add_cone(bm, base_r, base_r, base_h, segments, z_offset=base_h / 2.0)))
        part_faces.append((1, _add_cone(bm, base_r * 0.82, base_r * 0.82, 0.06, segments,
                                         z_offset=base_h + 0.03)))
        part_faces.append((0, _add_cone(bm, params["pillar_radius"], params["pillar_radius"] * 0.7,
                                         params["pillar_height"], max(6, segments),
                                         z_offset=base_h + params["pillar_height"] / 2.0)))
        part_faces.append((0, _add_icosphere(bm, params["pillar_radius"] * 1.3, 1,
                                              z_offset=base_h + params["pillar_height"])))

    elif kind == "bed":
        part_faces.append((0, _add_cube(bm, (params["width"], params["length"], params["height"] * 0.4),
                                         z_offset=params["height"] * 0.2)))
        part_faces.append((0, _add_cube(bm, (params["width"] * 0.9, params["length"] * 0.25, params["height"] * 0.3),
                                         z_offset=params["height"] * 0.55, y_offset=-params["length"] * 0.35)))

    elif kind == "table":
        part_faces.append((0, _add_cube(bm, (params["width"], params["length"], 0.05),
                                         z_offset=params["height"])))
        part_faces.append((0, _add_cube(bm, (params["width"] * 0.08, params["length"] * 0.08, params["height"]),
                                         z_offset=params["height"] / 2.0)))

    elif kind == "chair":
        part_faces.append((0, _add_cube(bm, (params["width"], params["depth"], params["height"] * 0.5),
                                         z_offset=params["height"] * 0.25)))
        part_faces.append((0, _add_cube(bm, (params["width"], params["depth"] * 0.12, params["height"] * 0.5),
                                         z_offset=params["height"] * 0.75, y_offset=-params["depth"] * 0.44)))

    elif kind == "shelf":
        part_faces.append((0, _add_cube(bm, (params["width"], params["depth"], params["height"]),
                                         z_offset=params["height"] / 2.0)))

    elif kind == "desk":
        part_faces.append((0, _add_cube(bm, (params["width"], params["depth"], 0.05), z_offset=params["height"])))
        part_faces.append((0, _add_cube(bm, (params["width"] * 0.08, params["depth"] * 0.08, params["height"]),
                                         z_offset=params["height"] / 2.0, y_offset=params["depth"] * 0.4)))

    elif kind == "counter":
        part_faces.append((0, _add_cube(bm, (params["width"], params["depth"], params["height"]),
                                         z_offset=params["height"] / 2.0)))

    elif kind == "crate":
        part_faces.append((0, _add_cube(bm, (params["size"], params["size"], params["size"]),
                                         z_offset=params["size"] / 2.0)))

    elif kind == "machinery":
        part_faces.append((0, _add_cube(bm, (params["width"], params["depth"], params["height"] * 0.7),
                                         z_offset=params["height"] * 0.35)))
        part_faces.append((0, _add_cone(bm, params["width"] * 0.25, params["width"] * 0.25, params["height"] * 0.4,
                                         max(4, params["segments"] // 2), z_offset=params["height"] * 0.9)))

    else:
        part_faces.append((0, _add_cube(bm, (1.0, 1.0, 1.0), z_offset=0.5)))

    for material_index, faces in part_faces:
        for face in faces:
            face.material_index = material_index

    bm.normal_update()
    bm.verts.index_update()
    # A zero vector keeps a vertex's own normal (trunk and core).
    normals = [(0.0, 0.0, 0.0)] * len(bm.verts)
    for vert, normal in zip(leaf_verts, leaf_normals):
        normals[vert.index] = normal
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()

    for material_key in _PART_MATERIALS_BY_KIND.get(kind, ("bench",)):
        mesh.materials.append(prop_mat.get_or_create_prop_material(material_key))
    if leaf_normals or kind in ("tree", "bush"):
        mesh.polygons.foreach_set("use_smooth", [True] * len(mesh.polygons))
    if leaf_normals:
        mesh.normals_split_custom_set_from_vertices(normals)

    return mesh


def _faces_of(made):
    """The faces of a bmesh.ops.create_* result, found through its own
    vertices. (Slicing `bm.faces` from the old count on is wrong: elements
    freed during a subdivision are reused, so new faces can come first.)"""
    return list(dict.fromkeys(face for vert in made["verts"] for face in vert.link_faces))


def _add_prism(bm, profile, width_bottom, width_top):
    """Extrude an (x, z) outline across y, tapering from bottom to top."""
    low, high = min(z for _x, z in profile), max(z for _x, z in profile)
    rings = []
    for side in (-0.5, 0.5):
        rings.append([bm.verts.new((x, side * (width_bottom + (width_top - width_bottom) * (z - low) / (high - low)), z))
                      for x, z in profile])
    faces = [bm.faces.new(rings[0]), bm.faces.new(list(reversed(rings[1])))]
    count = len(profile)
    for i in range(count):
        j = (i + 1) % count
        faces.append(bm.faces.new((rings[0][j], rings[0][i], rings[1][i], rings[1][j])))
    return faces


def _add_wheel(bm, x, y, radius, width, segments):
    import bmesh
    from mathutils import Matrix

    made = bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=segments, radius1=radius, radius2=radius, depth=width,
                          matrix=Matrix.Translation((x, y, radius)) @ Matrix.Rotation(1.5707963, 4, 'X'), calc_uvs=False)
    return _faces_of(made)


def _add_cone(bm, radius1, radius2, depth, segments, z_offset=0.0):
    import bmesh
    from mathutils import Matrix

    made = bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=max(3, segments),
                           radius1=radius1, radius2=radius2, depth=depth,
                           matrix=Matrix.Translation((0, 0, z_offset)), calc_uvs=True)
    return _faces_of(made)


def _add_strut(bm, start, end, radius1, radius2, segments):
    """A tapered bar from one point to another."""
    import bmesh
    from mathutils import Matrix, Vector

    start, end = Vector(start), Vector(end)
    axis = end - start
    matrix = Matrix.Translation((start + end) / 2.0) @ axis.to_track_quat('Z', 'Y').to_matrix().to_4x4()
    made = bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=max(3, segments), radius1=radius1,
                                 radius2=radius2, depth=axis.length, matrix=matrix, calc_uvs=True)
    return _faces_of(made)


def _add_icosphere(bm, radius, subdivisions, z_offset=0.0, x_offset=0.0, y_offset=0.0):
    import bmesh
    from mathutils import Matrix

    made = bmesh.ops.create_icosphere(bm, subdivisions=subdivisions, radius=radius,
                                matrix=Matrix.Translation((x_offset, y_offset, z_offset)), calc_uvs=True)
    return _faces_of(made)


def _add_cube(bm, size, z_offset=0.0, y_offset=0.0):
    import bmesh
    from mathutils import Matrix

    sx, sy, sz = size
    matrix = Matrix.Translation((0, y_offset, z_offset)) @ Matrix.Diagonal((sx, sy, sz, 1.0))
    made = bmesh.ops.create_cube(bm, size=1.0, matrix=matrix, calc_uvs=True)
    return _faces_of(made)
