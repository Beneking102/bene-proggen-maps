"""Volumetric light: a real scattering volume over the whole map.

One box with a scatter shader whose density falls off with height and
drifts in soft patches: low sun throws shafts between the buildings, and
at night every street lamp gets its own cone of light. Works in EEVEE and
Cycles.

It complements the cheap per-material haze (materials/atmosphere.py),
which only fades distance and cannot be lit; while the volume is on, the
haze steps back (`haze_factor`) so the two do not add up to a white-out.
"""
import math

DOMAIN_NAME = "ProcgenMaps_VolumeDomain"
MATERIAL_NAME = "ProcgenMaps_VolumetricLight"
DENSITY_NODE_NAME = "ProcgenMaps_VolumeDensity"
BASE_NODE_NAME = "ProcgenMaps_VolumeBase"

DENSITY_PER_STRENGTH = 0.012    # scattering per meter at ground level at strength 1
FALLOFF_HEIGHT = 14.0           # meters over which the density drops to 1/e
DOMAIN_HEIGHT = 70.0            # above that less than 1% is left
ANISOTROPY = 0.55               # forward scattering: glow toward the light, clear away from it


def density_at(height: float, strength: float) -> float:
    """Mean scattering density `height` meters above the base. Pure Python."""
    return DENSITY_PER_STRENGTH * max(0.0, strength) * math.exp(-max(0.0, height) / FALLOFF_HEIGHT)


def haze_factor(strength: float) -> float:
    """What is left of the material haze while the volume is on."""
    return 1.0 - 0.7 * min(1.0, max(0.0, strength) * 2.0)


def _get_or_create_material():
    import bpy

    from ..materials.node_builder import NodeBuilder

    mat = bpy.data.materials.get(MATERIAL_NAME)
    if mat is not None:
        return mat
    mat = bpy.data.materials.new(MATERIAL_NAME)
    mat.use_nodes = True
    tree = mat.node_tree
    tree.nodes.clear()
    nb = NodeBuilder(tree)
    output = nb.new("ShaderNodeOutputMaterial")
    scatter = nb.new("ShaderNodeVolumeScatter")
    scatter.inputs["Color"].default_value = (0.92, 0.95, 1.0, 1.0)
    scatter.inputs["Anisotropy"].default_value = ANISOTROPY
    density, base = nb.new("ShaderNodeValue"), nb.new("ShaderNodeValue")
    density.name, base.name = DENSITY_NODE_NAME, BASE_NODE_NAME
    place = nb.new("ShaderNodeNewGeometry").outputs["Position"]
    split = nb.new("ShaderNodeSeparateXYZ")
    tree.links.new(place, split.inputs["Vector"])
    height = nb.math('MAXIMUM', nb.math('SUBTRACT', split.outputs["Z"], base.outputs[0]), 0.0)
    falloff = nb.math('EXPONENT', nb.math('DIVIDE', height, -FALLOFF_HEIGHT))
    drift = nb.map_range(nb.noise(place, 0.045, detail=2.0), 0.3, 0.7, 0.55, 1.45)
    tree.links.new(nb.math('MULTIPLY', nb.math('MULTIPLY', density.outputs[0], falloff), drift), scatter.inputs["Density"])
    tree.links.new(scatter.outputs["Volume"], output.inputs["Volume"])
    return mat


def update(scene, strength: float):
    """Create, retune or (at strength 0) remove the volume. Returns the
    domain object or None."""
    import bpy
    import numpy as np

    from ..exporters.game_export import box_corners
    from ..generators import terrain as terrain_gen
    from . import stage

    domain = bpy.data.objects.get(DOMAIN_NAME)
    if strength <= 0.0:
        if domain is not None:
            stage.remove(domain)
        material = bpy.data.materials.get(MATERIAL_NAME)
        if material is not None and material.users == 0:
            bpy.data.materials.remove(material)
        return None

    ground = bpy.data.objects.get(terrain_gen.TERRAIN_OBJECT_NAME)
    half, low, base = 250.0, -5.0, 0.0
    if ground is not None:
        heights = np.empty(len(ground.data.vertices) * 3, dtype=np.float32)
        ground.data.vertices.foreach_get("co", heights)
        half = float(ground.get("procgen_maps_world_size", 500.0)) / 2.0
        low, base = float(heights[2::3].min()) - 5.0, float(np.median(heights[2::3]))
    mesh = domain.data if domain is not None else bpy.data.meshes.new(DOMAIN_NAME)
    mesh.clear_geometry()
    verts, faces = box_corners((-half, -half, low), (half, half, base + DOMAIN_HEIGHT))
    mesh.from_pydata(verts, [], faces)
    mesh.update(calc_edges=True)
    if domain is None:
        mesh.materials.append(_get_or_create_material())
        domain = bpy.data.objects.new(DOMAIN_NAME, mesh)
        domain.display_type = 'BOUNDS'
        domain.hide_select = True
        stage.get_or_create_collection().objects.link(domain)
    nodes = _get_or_create_material().node_tree.nodes
    nodes[DENSITY_NODE_NAME].outputs[0].default_value = DENSITY_PER_STRENGTH * strength
    nodes[BASE_NODE_NAME].outputs[0].default_value = base

    eevee = getattr(scene, "eevee", None)
    for name, value in (("volumetric_start", 0.1), ("volumetric_end", 350.0), ("volumetric_tile_size", '4'),
                        ("volumetric_samples", 96), ("use_volumetric_shadows", True)):
        if hasattr(eevee, name):
            setattr(eevee, name, value)
    if hasattr(scene, "cycles"):
        # Ray marching with long steps: this fog has no detail finer than ~10 m.
        for name, value in (("volume_biased", True), ("volume_step_rate", 4.0), ("volume_max_steps", 64)):
            if hasattr(scene.cycles, name):
                setattr(scene.cycles, name, value)
    return domain
