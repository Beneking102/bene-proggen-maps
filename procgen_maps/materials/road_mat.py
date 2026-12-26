"""Road asphalt (with repairs, cracks and manholes), road paint and
sidewalk/curb concrete materials.

Asphalt and sidewalk are single shared materials driven entirely by per-mesh data that
generators/city/streets.py writes while building each road strip - no
texture files, no per-object material copies:

- UV map ROAD_UV_NAME: `u` = meters along the strip, `v` = signed meters
  across it (0 at the centerline). Repair patches, tar seams, manholes
  and drains are pure functions of (u, v).
- UV map ROAD_END_UV_NAME: `u`/`v` = distance (meters) from this point to
  the strip's start/end node, already minus the intersection fan radius,
  or a large sentinel for ends that are not intersections; keeps the
  patches and covers off the crosswalks.
- Per-face float attributes `procgen_maps_road_width` (meters) and
  `procgen_maps_road_lanes` (1 = local, 2 = arterial), read with Attribute
  nodes in GEOMETRY mode (the whole network is one mesh object).

Lane markings and crosswalks are geometry of their own
(streets.marking_quads) with one white and one yellow paint material;
the distances below are shared by both modules.

Sidewalk faces (same mesh, slot 1) reuse ROAD_UV_NAME's meter-scaled
coordinates for a paving-slab grid.
"""

ROAD_MATERIAL_NAME = "ProcgenMaps_RoadAsphalt"
SIDEWALK_MATERIAL_NAME = "ProcgenMaps_Sidewalk"
ROAD_UV_NAME = "ProcgenMaps_Road"
ROAD_END_UV_NAME = "ProcgenMaps_RoadEnds"
ROAD_END_SENTINEL = 1000.0   # "no crosswalk at this end" (not an intersection)
NO_MARKINGS_V = 1000.0       # across-coordinate used by intersection fans: outside every marking band

DASH_PERIOD = 6.0            # meters; 3 m painted, 3 m gap
CROSSWALK_START = 0.4        # meters past the fan edge
CROSSWALK_END = 3.2

from . import atmosphere, pbr, wetness  # noqa: E402  (pure modules, no bpy at import time)
from .node_builder import NodeBuilder  # noqa: E402


def get_or_create_road_material():
    """The shared asphalt material (created once)."""
    import bpy

    existing = bpy.data.materials.get(ROAD_MATERIAL_NAME)
    if existing is not None:
        return existing

    mat = bpy.data.materials.new(ROAD_MATERIAL_NAME)
    mat.diffuse_color = (0.05, 0.05, 0.055, 1.0)
    mat.use_nodes = True
    tree = mat.node_tree
    tree.nodes.clear()
    nb = NodeBuilder(tree)

    output = tree.nodes.new("ShaderNodeOutputMaterial")
    output.location = (600, 0)
    bsdf = tree.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (300, 0)
    bsdf.inputs["Specular IOR Level"].default_value = 0.35
    tree.links.new(bsdf.outputs["BSDF"], output.inputs["Surface"])

    u, v = nb.uv(ROAD_UV_NAME)
    end_a, end_b = nb.uv(ROAD_END_UV_NAME)
    width = nb.attribute("procgen_maps_road_width")
    abs_v = nb.math('ABSOLUTE', v)
    half_width = nb.math('MULTIPLY', width, 0.5)
    end_distance = nb.math('MINIMUM', end_a, end_b)
    tex_coord = nb.new("ShaderNodeTexCoord")

    # Asphalt: fine aggregate grain + broad patchiness, slightly darker
    # where tires run (two bands either side of the center line). Lane
    # markings are real geometry (ROAD_MARKINGS_MATERIAL_NAME), not shaded here.
    grain = nb.noise(tex_coord.outputs["Object"], 4.0, detail=6.0, roughness=0.7)
    patches = nb.noise(tex_coord.outputs["Object"], 0.12, detail=2.0)
    tone = nb.math('MULTIPLY', nb.map_range(grain, 0.0, 1.0, 0.75, 1.25), nb.map_range(patches, 0.0, 1.0, 0.8, 1.2))
    tire_distance = nb.math('ABSOLUTE', nb.math('SUBTRACT', abs_v, nb.math('MULTIPLY', width, 0.28)))
    tire = nb.map_range(tire_distance, 0.15, 0.95, 0.20, 0.0)
    tone = nb.math('MULTIPLY', tone, nb.math('SUBTRACT', 1.0, tire))
    asphalt_color = nb.mix_color(nb.map_range(tone, 0.5, 1.5, 0.0, 1.0),
                                 (0.030, 0.030, 0.033, 1.0), (0.085, 0.085, 0.09, 1.0))

    repair, seam, iron, relief = _street_details(nb, u, v, abs_v, half_width, end_distance, tex_coord.outputs["Object"])
    asphalt_color = nb.mix_color(nb.math('MULTIPLY', repair, 0.55), asphalt_color, (0.022, 0.022, 0.024, 1.0))
    asphalt_color = nb.mix_color(nb.math('MULTIPLY', seam, 0.8), asphalt_color, (0.008, 0.008, 0.009, 1.0))
    base_color = nb.mix_color(iron, asphalt_color, (0.045, 0.043, 0.040, 1.0))

    # Tar and worn iron are smoother than aggregate.
    asphalt_roughness = nb.map_range(grain, 0.0, 1.0, 0.68, 0.9)
    roughness = nb.math('SUBTRACT', asphalt_roughness, nb.math('MULTIPLY', nb.math('MAXIMUM', seam, iron), 0.32))
    color, roughness, height = pbr.layer(tree, "asphalt", base_color, roughness, pbr.position(tree))
    tree.links.new(color, bsdf.inputs["Base Color"])
    tree.links.new(roughness, bsdf.inputs["Roughness"])

    bump = nb.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.12
    bump.inputs["Distance"].default_value = 0.02
    tree.links.new(nb.math('ADD', grain, nb.math('MULTIPLY', relief, 6.0)), bump.inputs["Height"])
    tree.links.new(pbr.bump(tree, height, bump.outputs["Normal"], 0.7), bsdf.inputs["Normal"])
    wetness.apply(mat)
    atmosphere.apply_haze(mat)
    return mat


def _street_details(nb, u, v, abs_v, half_width, end_distance, position):
    """What years of use leave on a street, as masks from the road's own
    coordinates: (repair patches, tar seams, iron covers, their relief)."""
    def cell(period, offset=0.0):
        """(position within the cell in meters, two random numbers per cell)."""
        shifted = nb.math('ADD', u, offset)
        index = nb.math('FLOOR', nb.math('DIVIDE', shifted, period))
        noise = nb.new("ShaderNodeTexWhiteNoise")
        noise.noise_dimensions = '2D'
        combine = nb.new("ShaderNodeCombineXYZ")
        nb.links.new(index, combine.inputs[0])
        nb.links.new(nb.math('MULTIPLY', half_width, 3.7 + offset), combine.inputs[1])
        nb.links.new(combine.outputs[0], noise.inputs["Vector"])
        split = nb.new("ShaderNodeSeparateColor")
        nb.links.new(noise.outputs["Color"], split.inputs[0])
        return nb.math('SUBTRACT', shifted, nb.math('MULTIPLY', index, period)), split.outputs[0], split.outputs[1]

    def within(value, limit):
        return nb.math('LESS_THAN', value, limit)

    def both(a, b):
        return nb.math('MULTIPLY', a, b)

    on_strip = both(nb.math('GREATER_THAN', end_distance, CROSSWALK_END + 0.8), within(abs_v, 100.0))

    # Repairs: a darker rectangle in one lane of every other stretch, edged with tar.
    along, chance, spot = cell(19.0)
    length = nb.math('ADD', 1.0, nb.math('MULTIPLY', spot, 2.6))
    from_middle = nb.math('ABSOLUTE', nb.math('SUBTRACT', along, nb.math('ADD', 5.0, nb.math('MULTIPLY', spot, 8.0))))
    lane = nb.math('MULTIPLY', half_width, nb.math('SUBTRACT', nb.math('MULTIPLY', nb.math('GREATER_THAN', spot, 0.5), 1.0), 0.5))
    across = nb.math('ABSOLUTE', nb.math('SUBTRACT', v, lane))
    edge = nb.math('MAXIMUM', nb.math('SUBTRACT', from_middle, length), nb.math('SUBTRACT', across, nb.math('MULTIPLY', half_width, 0.36)))
    there = both(on_strip, within(chance, 0.45))
    repair = both(there, within(edge, 0.0))
    joint = both(there, within(nb.math('ABSOLUTE', edge), 0.035))

    # Cracks sealed with tar: the edges of large, warped cells, in some places only.
    warp = nb.new("ShaderNodeTexNoise")
    warp.inputs["Scale"].default_value, warp.inputs["Detail"].default_value = 0.9, 4.0
    nb.links.new(position, warp.inputs["Vector"])
    bend = nb.new("ShaderNodeVectorMath")
    bend.operation = 'MULTIPLY_ADD'
    nb.links.new(warp.outputs["Color"], bend.inputs[0])
    bend.inputs[1].default_value = (2.6, 2.6, 0.0)
    nb.links.new(position, bend.inputs[2])
    cells = nb.new("ShaderNodeTexVoronoi")
    cells.voronoi_dimensions, cells.feature = '2D', 'DISTANCE_TO_EDGE'
    cells.inputs["Scale"].default_value = 0.13
    nb.links.new(bend.outputs["Vector"], cells.inputs["Vector"])
    line = within(cells.outputs["Distance"], 0.0032)
    where = both(nb.math('GREATER_THAN', nb.noise(position, 0.035, detail=1.0), 0.50), nb.math('GREATER_THAN', nb.noise(position, 0.22, detail=1.0), 0.47))
    seam = nb.math('MAXIMUM', joint, both(both(line, where), within(abs_v, 100.0)))

    # Manhole covers in a lane, slotted drains along the curb.
    along, chance, spot = cell(31.0, 7.0)
    lane = nb.math('MULTIPLY', half_width, nb.math('SUBTRACT', nb.math('MULTIPLY', nb.math('GREATER_THAN', spot, 0.5), 0.9), 0.45))
    du, dv = nb.math('SUBTRACT', along, 15.0), nb.math('SUBTRACT', v, lane)
    radius = nb.math('SQRT', nb.math('ADD', both(du, du), both(dv, dv)))
    manhole = both(both(on_strip, within(chance, 0.7)), within(radius, 0.36))
    studs = both(nb.math('GREATER_THAN', nb.math('SINE', nb.math('MULTIPLY', du, 58.0)), 0.0),
                 nb.math('GREATER_THAN', nb.math('SINE', nb.math('MULTIPLY', dv, 58.0)), 0.0))
    ring = nb.band(radius, 0.315, 0.018)
    along, _chance, _spot = cell(24.0, 3.0)
    drain = both(both(on_strip, within(nb.math('ABSOLUTE', nb.math('SUBTRACT', along, 12.0)), 0.28)),
                 within(nb.math('ABSOLUTE', nb.math('SUBTRACT', abs_v, nb.math('SUBTRACT', half_width, 0.19))), 0.17))
    slots = nb.math('GREATER_THAN', nb.math('SINE', nb.math('MULTIPLY', along, 78.0)), 0.1)
    relief = nb.math('SUBTRACT', both(manhole, nb.math('SUBTRACT', studs, nb.math('MULTIPLY', ring, 2.0))),
                     nb.math('MULTIPLY', both(drain, slots), 3.0))
    return repair, seam, nb.math('MAXIMUM', manhole, drain), relief


ROAD_MARKINGS_MATERIAL_NAME = "ProcgenMaps_RoadMarkings"
YELLOW_MARKINGS_MATERIAL_NAME = "ProcgenMaps_RoadMarkingsYellow"
WHITE_PAINT = (0.80, 0.80, 0.74, 1.0)
YELLOW_PAINT = (0.85, 0.62, 0.12, 1.0)


def get_or_create_road_markings_material(yellow=False):
    """The shared white or yellow paint for lane markings and crosswalks -
    real geometry (streets._build_markings), not a shader pattern, so it
    survives into glTF/FBX exports. Two materials instead of vertex colors:
    game engines' standard shaders ignore those."""
    import bpy

    name = YELLOW_MARKINGS_MATERIAL_NAME if yellow else ROAD_MARKINGS_MATERIAL_NAME
    existing = bpy.data.materials.get(name)
    if existing is not None:
        return existing

    color = YELLOW_PAINT if yellow else WHITE_PAINT
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = color
    mat.use_nodes = True
    tree = mat.node_tree
    nb = NodeBuilder(tree)
    bsdf = next(n for n in tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled")
    bsdf.inputs["Roughness"].default_value = 0.6
    # Worn by traffic: chips where the asphalt's grain sticks out, more of them in some places.
    position = nb.new("ShaderNodeTexCoord").outputs["Object"]
    chips = nb.noise(position, 9.0, detail=5.0, roughness=0.75)
    age = nb.map_range(nb.noise(position, 0.25, detail=2.0), 0.35, 0.65, 0.66, 0.54)
    worn = nb.map_range(nb.math('SUBTRACT', chips, age), 0.0, 0.05, 0.0, 0.85)
    faded = nb.mix_color(nb.math('MULTIPLY', nb.noise(position, 1.3, detail=3.0), 0.35), color,
                         tuple(c * 0.55 for c in color[:3]) + (1.0,))
    tree.links.new(nb.mix_color(worn, faded, (0.055, 0.055, 0.058, 1.0)), bsdf.inputs["Base Color"])
    wetness.apply(mat)
    atmosphere.apply_haze(mat)
    return mat


def get_or_create_sidewalk_material():
    """The shared sidewalk concrete material (created once)."""
    import bpy

    existing = bpy.data.materials.get(SIDEWALK_MATERIAL_NAME)
    if existing is not None:
        return existing

    mat = bpy.data.materials.new(SIDEWALK_MATERIAL_NAME)
    mat.diffuse_color = (0.55, 0.54, 0.52, 1.0)
    mat.use_nodes = True
    tree = mat.node_tree
    tree.nodes.clear()
    nb = NodeBuilder(tree)

    output = tree.nodes.new("ShaderNodeOutputMaterial")
    output.location = (600, 0)
    bsdf = tree.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (300, 0)
    bsdf.inputs["Specular IOR Level"].default_value = 0.3
    tree.links.new(bsdf.outputs["BSDF"], output.inputs["Surface"])

    u, v = nb.uv(ROAD_UV_NAME)
    slab = 1.5
    joint_u = nb.math('LESS_THAN', nb.math('FRACT', nb.math('DIVIDE', u, slab)), 0.03)
    joint_v = nb.math('LESS_THAN', nb.math('FRACT', nb.math('DIVIDE', nb.math('ADD', v, 500.0), slab)), 0.045)
    joints = nb.math('MAXIMUM', joint_u, joint_v)

    tex_coord = nb.new("ShaderNodeTexCoord")
    grain = nb.noise(tex_coord.outputs["Object"], 3.0, detail=5.0, roughness=0.6)
    patches = nb.noise(tex_coord.outputs["Object"], 0.15, detail=2.0)
    tone = nb.math('MULTIPLY', nb.map_range(grain, 0.0, 1.0, 0.85, 1.15), nb.map_range(patches, 0.0, 1.0, 0.8, 1.15))
    tone = nb.math('MULTIPLY', tone, nb.math('SUBTRACT', 1.0, nb.math('MULTIPLY', joints, 0.45)))
    color = nb.mix_color(nb.map_range(tone, 0.6, 1.3, 0.0, 1.0), (0.26, 0.25, 0.24, 1.0), (0.58, 0.57, 0.54, 1.0))
    color, roughness, height = pbr.layer(tree, "concrete", color, nb.map_range(grain, 0.0, 1.0, 0.75, 0.95),
                                         pbr.position(tree), 'BOX')
    tree.links.new(color, bsdf.inputs["Base Color"])
    tree.links.new(roughness, bsdf.inputs["Roughness"])

    bump = nb.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.2
    bump.inputs["Distance"].default_value = 0.02
    tree.links.new(nb.math('SUBTRACT', grain, joints), bump.inputs["Height"])
    tree.links.new(pbr.bump(tree, height, bump.outputs["Normal"], 0.6), bsdf.inputs["Normal"])
    wetness.apply(mat)
    atmosphere.apply_haze(mat)
    return mat
