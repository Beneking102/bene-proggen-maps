"""Shared, parametrized building-facade shader, plus the window-glass material.

`get_or_create_city_material` (mesh material slot 0, the walls) serves all 12
facade types (generators.city.buildings.FACADE_TYPES): an Attribute node reads
each building's `procgen_maps_material_index` custom property and drives a
12-stop ColorRamp for the base facade color, so material count stays flat
regardless of city size (see OPTIMIZATION.md). A second Attribute node reads
`procgen_maps_tint` (a per-building random 0..1 value) and multiplies it into
the facade color as a +-15% brightness variation, so buildings sharing the
same facade type don't look like identical copies.

`get_or_create_window_material` (slot 1) is assigned to the actual recessed
window-pane faces carved by generators.city.buildings._add_window_row, and
carries the emissive night-mode glow - since real geometric windows exist
now, the glow belongs on them rather than faked via noise on the wall
material. Both materials' NIGHT_MODE_NODE_NAME value node are toggled
together by `set_night_mode`, which ui/operators.py's night-mode toggle calls.

The wall material also mixes in a per-object noise-driven "grain" (using
Object-space coordinates, so the pattern is stable per building rather than
flickering with world position) for subtle concrete/panel variation on top
of the flat facade color, plus a matching Bump for micro-surface detail -
both pure shading tricks, no extra geometry or texture files needed.
"""

CITY_MATERIAL_NAME = "ProcgenMaps_CityFacade"
WINDOW_MATERIAL_NAME = "ProcgenMaps_CityWindow"
ROOF_MATERIAL_NAME = "ProcgenMaps_CityRoof"
TRIM_MATERIAL_NAME = "ProcgenMaps_CityTrim"
AWNING_MATERIAL_NAME = "ProcgenMaps_CityAwning"
STONE_MATERIAL_NAME = "ProcgenMaps_CityStone"
STONE_COLOR = (0.56, 0.54, 0.49, 1.0)
# Names of the per-face float attributes generators/city/buildings.py writes
# (kept in sync with its WINDOW_LIT_ATTRIBUTE / WINDOW_WARM_ATTRIBUTE).
WINDOW_LIT_ATTRIBUTE = "procgen_maps_window_lit"
WINDOW_WARM_ATTRIBUTE = "procgen_maps_window_warm"
WINDOW_LIGHT_WARM = (1.0, 0.76, 0.42, 1.0)   # incandescent apartment light
WINDOW_LIGHT_COOL = (0.72, 0.84, 1.0, 1.0)   # fluorescent office light
NIGHT_MODE_NODE_NAME = "ProcgenMaps_NightModeFactor"
NIGHT_PULSE_NODE_NAME = "ProcgenMaps_NightPulseTime"
_NIGHT_PULSE_SPEED = 0.045       # radians/frame fed into the pulse sine, independent of set_night_mode's own value
_NIGHT_PULSE_RANGE = (0.6, 1.4)  # emission multiplier range - dips and rises around the base strength, never off

_FACADE_COLORS = (
    (0.52, 0.60, 0.66, 1.0),  # glass_tower
    (0.65, 0.65, 0.68, 1.0),  # office_block
    (0.55, 0.35, 0.28, 1.0),  # brick_commercial
    (0.75, 0.72, 0.65, 1.0),  # apartment_slab
    (0.70, 0.68, 0.60, 1.0),  # apartment_tower
    (0.80, 0.60, 0.45, 1.0),  # townhouse
    (0.85, 0.75, 0.55, 1.0),  # cottage
    (0.90, 0.85, 0.30, 1.0),  # shopfront
    (0.50, 0.50, 0.45, 1.0),  # warehouse
    (0.45, 0.45, 0.42, 1.0),  # factory_hall
    (0.40, 0.40, 0.40, 1.0),  # industrial_tower
    (0.60, 0.55, 0.70, 1.0),  # mixed_use
    (0.85, 0.85, 0.90, 1.0),  # supermarket (neutral shell - the sign carries the branding color)
    (0.75, 0.78, 0.85, 1.0),  # police_station
    (0.92, 0.92, 0.90, 1.0),  # hospital
    (0.42, 0.20, 0.18, 1.0),  # fire_station
    (0.80, 0.72, 0.52, 1.0),  # school
    (0.86, 0.79, 0.66, 1.0),  # church
    (0.80, 0.62, 0.42, 1.0),  # town_hall
    # Other walls of the same facade types, see WALL_VARIANTS. The color ramp takes 32 in all.
    (0.90, 0.88, 0.82, 1.0),  # 19 cottage, white
    (0.66, 0.72, 0.58, 1.0),  # 20 cottage, sage
    (0.86, 0.62, 0.52, 1.0),  # 21 cottage, rose
    (0.56, 0.28, 0.22, 1.0),  # 22 townhouse, dark red brick
    (0.80, 0.68, 0.48, 1.0),  # 23 townhouse, buff brick
    (0.62, 0.72, 0.80, 1.0),  # 24 townhouse, pale blue plaster
    (0.86, 0.66, 0.34, 1.0),  # 25 mixed_use, ochre
    (0.76, 0.44, 0.32, 1.0),  # 26 mixed_use, terracotta
    (0.88, 0.80, 0.64, 1.0),  # 27 mixed_use, cream
    (0.50, 0.63, 0.60, 1.0),  # 28 shopfront, teal
    (0.80, 0.62, 0.48, 1.0),  # 29 apartment_slab, warm
    (0.42, 0.29, 0.24, 1.0),  # 30 brick_commercial, brown
    (0.64, 0.50, 0.44, 1.0),  # 31 apartment_tower, clay
)
# Facade material index -> the walls its buildings may have.
WALL_VARIANTS = {2: (2, 30), 3: (3, 3, 29), 4: (4, 4, 31), 5: (5, 22, 23, 24), 6: (6, 19, 20, 21), 7: (7, 28), 11: (11, 25, 26, 27)}


def wall_index(material_index: int, tint: float) -> int:
    """The row of _FACADE_COLORS for one building; `tint` is its random number between 0 and 1."""
    walls = WALL_VARIANTS.get(material_index, (material_index,))
    return walls[int(tint * 997.0) % len(walls)]


def get_or_create_city_material():
    """The shared facade material (created once; per-building colour/tint from object properties)."""
    import bpy

    from . import atmosphere

    existing = bpy.data.materials.get(CITY_MATERIAL_NAME)
    if existing is not None:
        return existing

    mat = bpy.data.materials.new(CITY_MATERIAL_NAME)
    mat.diffuse_color = (0.62, 0.60, 0.55, 1.0)
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    links = mat.node_tree.links
    nodes.clear()

    output = nodes.new("ShaderNodeOutputMaterial")
    output.location = (800, 0)
    bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (500, 0)
    bsdf.inputs["Roughness"].default_value = 0.75
    links.new(bsdf.outputs["BSDF"], output.inputs["Surface"])

    attribute = nodes.new("ShaderNodeAttribute")
    attribute.location = (-700, 250)
    attribute.attribute_type = 'OBJECT'
    attribute.attribute_name = "procgen_maps_material_index"

    divide = nodes.new("ShaderNodeMath")
    divide.location = (-500, 250)
    divide.operation = 'DIVIDE'
    divide.inputs[1].default_value = float(max(1, len(_FACADE_COLORS) - 1))
    links.new(attribute.outputs["Fac"], divide.inputs[0])

    color_ramp = nodes.new("ShaderNodeValToRGB")
    color_ramp.location = (-200, 250)
    color_ramp.color_ramp.interpolation = 'CONSTANT'
    _configure_facade_ramp(color_ramp)
    links.new(divide.outputs["Value"], color_ramp.inputs["Fac"])

    tint_attribute = nodes.new("ShaderNodeAttribute")
    tint_attribute.location = (-700, 450)
    tint_attribute.attribute_type = 'OBJECT'
    tint_attribute.attribute_name = "procgen_maps_tint"

    tint_remap = nodes.new("ShaderNodeMapRange")
    tint_remap.location = (-500, 450)
    tint_remap.inputs["To Min"].default_value = 0.85
    tint_remap.inputs["To Max"].default_value = 1.15
    links.new(tint_attribute.outputs["Fac"], tint_remap.inputs["Value"])

    tint_color = nodes.new("ShaderNodeCombineColor")
    tint_color.location = (-300, 450)
    links.new(tint_remap.outputs["Result"], tint_color.inputs[0])
    links.new(tint_remap.outputs["Result"], tint_color.inputs[1])
    links.new(tint_remap.outputs["Result"], tint_color.inputs[2])

    # ShaderNodeMix has separate hidden A/B/Result sockets per data_type - by
    # name, "A"/"B"/"Result" resolve to the first (Float) variant, not RGBA,
    # so the RGBA sockets must be addressed by index (6/7 in, 2 out).
    tint_mix = nodes.new("ShaderNodeMix")
    tint_mix.location = (0, 300)
    tint_mix.data_type = 'RGBA'
    tint_mix.blend_type = 'MULTIPLY'
    tint_mix.inputs[0].default_value = 1.0
    links.new(color_ramp.outputs["Color"], tint_mix.inputs[6])
    links.new(tint_color.outputs["Color"], tint_mix.inputs[7])

    tex_coord = nodes.new("ShaderNodeTexCoord")
    tex_coord.location = (-700, -150)

    grain_noise = nodes.new("ShaderNodeTexNoise")
    grain_noise.location = (-500, -150)
    grain_noise.inputs["Scale"].default_value = 25.0
    grain_noise.inputs["Detail"].default_value = 5.0
    links.new(tex_coord.outputs["Object"], grain_noise.inputs["Vector"])

    grain_remap = nodes.new("ShaderNodeMapRange")
    grain_remap.location = (-300, -150)
    grain_remap.inputs["To Min"].default_value = 0.9
    grain_remap.inputs["To Max"].default_value = 1.1
    links.new(grain_noise.outputs["Fac"], grain_remap.inputs["Value"])

    grain_color = nodes.new("ShaderNodeCombineColor")
    grain_color.location = (-100, -150)
    links.new(grain_remap.outputs["Result"], grain_color.inputs[0])
    links.new(grain_remap.outputs["Result"], grain_color.inputs[1])
    links.new(grain_remap.outputs["Result"], grain_color.inputs[2])

    grain_mix = nodes.new("ShaderNodeMix")
    grain_mix.location = (200, 150)
    grain_mix.data_type = 'RGBA'
    grain_mix.blend_type = 'MULTIPLY'
    grain_mix.inputs[0].default_value = 1.0
    links.new(tint_mix.outputs[2], grain_mix.inputs[6])
    links.new(grain_color.outputs["Color"], grain_mix.inputs[7])
    links.new(grain_mix.outputs[2], bsdf.inputs["Base Color"])

    bump = nodes.new("ShaderNodeBump")
    bump.location = (300, -150)
    bump.inputs["Strength"].default_value = 0.1
    bump.inputs["Distance"].default_value = 0.2
    links.new(grain_noise.outputs["Fac"], bump.inputs["Height"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])

    _add_weathering(mat, bsdf, grain_mix.outputs[2], grain_noise.outputs["Fac"])
    _add_facade_textures(mat, bsdf, attribute.outputs["Fac"])
    atmosphere.apply_haze(mat)
    return mat


# Which wall each facade type is built of; everything else is rendered plaster.
# Indices into _FACADE_COLORS.
BRICK_FACADES = (2, 5, 9, 15, 16, 22, 23, 30)  # brick_commercial, townhouse, factory_hall, fire_station, school
CONCRETE_FACADES = (0, 1, 8, 10, 12, 13)       # glass_tower, office_block, warehouse, industrial_tower, supermarket, police


def _add_facade_textures(mat, bsdf, index_socket):
    """Brick, concrete or plaster over the facade color, picked per building
    by facade type; courses lie level whichever way a wall faces."""
    from . import pbr
    from .node_builder import NodeBuilder

    tree = mat.node_tree
    nb = NodeBuilder(tree)
    color = bsdf.inputs["Base Color"].links[0].from_socket
    roughness = bsdf.inputs["Roughness"].links[0].from_socket
    normal = bsdf.inputs["Normal"].links[0].from_socket
    place = pbr.slope_coordinates(tree)

    def is_one_of(indices):
        total = 0.0
        for index in indices:
            total = nb.math('ADD', total, nb.band(index_socket, float(index), 0.5))
        return total

    def lerp(a, b, factor):
        return nb.math('ADD', nb.math('MULTIPLY', a, nb.math('SUBTRACT', 1.0, factor)), nb.math('MULTIPLY', b, factor))

    result = pbr.layer(tree, "plaster", color, roughness, place)
    for set_name, facades in (("concrete", CONCRETE_FACADES), ("brick", BRICK_FACADES)):
        mask = is_one_of(facades)
        other = pbr.layer(tree, set_name, color, roughness, place)
        result = (nb.mix_color(mask, result[0], other[0]), lerp(result[1], other[1], mask), lerp(result[2], other[2], mask))
    tree.links.new(result[0], bsdf.inputs["Base Color"])
    tree.links.new(result[1], bsdf.inputs["Roughness"])
    tree.links.new(pbr.bump(tree, result[2], normal, 0.8), bsdf.inputs["Normal"])


def _add_weathering(mat, bsdf, color_socket, grain_socket):
    """Weathering on top of the flat facade color, so buildings stop
    looking like freshly painted boxes:

    - a ground-level grime band (darker over the lowest ~3 m, read from
      the building's own `procgen_maps_base_z`, since object space equals
      world space for these meshes);
    - vertical rain streaks (a noise stretched 12:1 in Z);
    - a thin darker line at every floor slab (`procgen_maps_floor_height`),
      which gives towers a readable floor rhythm between the windows;
    - roughness that varies with the grain instead of one constant."""
    nodes = mat.node_tree.nodes
    links = mat.node_tree.links

    def new(bl_idname, x, y):
        node = nodes.new(bl_idname)
        node.location = (x, y)
        return node

    def math(op, a, b=0.0, x=0, y=0):
        node = new("ShaderNodeMath", x, y)
        node.operation = op
        for index, value in ((0, a), (1, b)):
            if isinstance(value, (int, float)):
                node.inputs[index].default_value = value
            else:
                links.new(value, node.inputs[index])
        return node.outputs[0]

    def attribute(name, x, y):
        node = new("ShaderNodeAttribute", x, y)
        node.attribute_type = 'OBJECT'
        node.attribute_name = name
        return node.outputs["Fac"]

    geometry = new("ShaderNodeNewGeometry", -1300, -700)
    position = new("ShaderNodeSeparateXYZ", -1100, -700)
    links.new(geometry.outputs["Position"], position.inputs["Vector"])
    height = math('SUBTRACT', position.outputs["Z"], attribute("procgen_maps_base_z", -1300, -900), x=-900, y=-800)

    grime = new("ShaderNodeMapRange", -700, -800)
    links.new(height, grime.inputs["Value"])
    grime.inputs["From Min"].default_value = 0.0
    grime.inputs["From Max"].default_value = 3.0
    grime.inputs["To Min"].default_value = 0.62
    grime.inputs["To Max"].default_value = 1.0

    stretch = new("ShaderNodeVectorMath", -1100, -1000)
    stretch.operation = 'MULTIPLY'
    stretch.inputs[1].default_value = (6.0, 6.0, 0.5)
    links.new(geometry.outputs["Position"], stretch.inputs[0])
    streak_noise = new("ShaderNodeTexNoise", -900, -1000)
    streak_noise.inputs["Scale"].default_value = 1.0
    streak_noise.inputs["Detail"].default_value = 3.0
    links.new(stretch.outputs["Vector"], streak_noise.inputs["Vector"])
    streaks = new("ShaderNodeMapRange", -700, -1000)
    links.new(streak_noise.outputs["Fac"], streaks.inputs["Value"])
    streaks.inputs["From Min"].default_value = 0.3
    streaks.inputs["From Max"].default_value = 0.7
    streaks.inputs["To Min"].default_value = 0.86
    streaks.inputs["To Max"].default_value = 1.04

    floor_height = math('MAXIMUM', attribute("procgen_maps_floor_height", -1300, -1200), 0.5, x=-1100, y=-1200)
    floor_phase = math('FRACT', math('DIVIDE', height, floor_height, x=-900, y=-1200), x=-700, y=-1200)
    slab_line = math('LESS_THAN', floor_phase, 0.035, x=-500, y=-1200)
    slab = math('SUBTRACT', 1.0, math('MULTIPLY', slab_line, 0.22, x=-300, y=-1200), x=-100, y=-1200)

    tone = math('MULTIPLY', math('MULTIPLY', grime.outputs["Result"], streaks.outputs["Result"], x=-300, y=-900),
                slab, x=100, y=-900)
    tone_rgb = new("ShaderNodeCombineColor", 300, -900)
    for index in range(3):
        links.new(tone, tone_rgb.inputs[index])

    weathered = new("ShaderNodeMix", 500, -500)
    weathered.data_type = 'RGBA'
    weathered.blend_type = 'MULTIPLY'
    weathered.inputs[0].default_value = 1.0
    links.new(color_socket, weathered.inputs[6])
    links.new(tone_rgb.outputs["Color"], weathered.inputs[7])
    # Re-route the base color through the weathering.
    for link in list(bsdf.inputs["Base Color"].links):
        links.remove(link)
    links.new(weathered.outputs[2], bsdf.inputs["Base Color"])

    roughness = new("ShaderNodeMapRange", 300, -300)
    links.new(grain_socket, roughness.inputs["Value"])
    roughness.inputs["From Min"].default_value = 0.0
    roughness.inputs["From Max"].default_value = 1.0
    roughness.inputs["To Min"].default_value = 0.55
    roughness.inputs["To Max"].default_value = 0.85
    links.new(roughness.outputs["Result"], bsdf.inputs["Roughness"])


_ROOF_COLORS = (
    (0.17, 0.17, 0.17, 1.0),   # 0: flat roof - dark gravel/bitumen
    (0.52, 0.22, 0.13, 1.0),   # 1: terracotta tiles
    (0.19, 0.21, 0.25, 1.0),   # 2: slate
    (0.30, 0.19, 0.11, 1.0),   # 3: dark brown shingles
)


def get_or_create_roof_material():
    """Mesh slot 2 on every building: roof faces. Color picked per building
    through `procgen_maps_roof_index` (0 = flat gravel, 1-3 = pitched-roof
    tile colors, see generators/city/buildings.py), with a coarse noise so
    gravel/tiles don't read as one flat paint. Previously roofs had no
    material of their own: the roof cap shared the wall slot - and, due to
    the window-column bug fixed in v0.10, was usually tagged as window
    glass, which is why every flat roof rendered as dark blue."""
    import bpy

    from . import atmosphere

    existing = bpy.data.materials.get(ROOF_MATERIAL_NAME)
    if existing is not None:
        return existing

    mat = bpy.data.materials.new(ROOF_MATERIAL_NAME)
    mat.diffuse_color = (0.2, 0.2, 0.2, 1.0)
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    links = mat.node_tree.links
    nodes.clear()

    output = nodes.new("ShaderNodeOutputMaterial")
    output.location = (600, 0)
    bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (300, 0)
    bsdf.inputs["Specular IOR Level"].default_value = 0.25
    links.new(bsdf.outputs["BSDF"], output.inputs["Surface"])

    attribute = nodes.new("ShaderNodeAttribute")
    attribute.location = (-700, 200)
    attribute.attribute_type = 'OBJECT'
    attribute.attribute_name = "procgen_maps_roof_index"
    divide = nodes.new("ShaderNodeMath")
    divide.location = (-500, 200)
    divide.operation = 'DIVIDE'
    divide.inputs[1].default_value = float(len(_ROOF_COLORS) - 1)
    links.new(attribute.outputs["Fac"], divide.inputs[0])
    ramp = nodes.new("ShaderNodeValToRGB")
    ramp.location = (-300, 200)
    ramp.color_ramp.interpolation = 'CONSTANT'
    elements = ramp.color_ramp.elements
    # A new ramp comes with a white stop at 1.0, exactly where the last roof
    # color goes: until v0.15 it won, and every brown roof was white.
    elements.remove(elements[1])
    elements[0].position = 0.0
    elements[0].color = _ROOF_COLORS[0]
    for index, color in enumerate(_ROOF_COLORS[1:], start=1):
        element = elements.new(index / (len(_ROOF_COLORS) - 1))
        element.color = color
    links.new(divide.outputs["Value"], ramp.inputs["Fac"])

    tex_coord = nodes.new("ShaderNodeTexCoord")
    tex_coord.location = (-700, -200)
    grain = nodes.new("ShaderNodeTexNoise")
    grain.location = (-500, -200)
    grain.inputs["Scale"].default_value = 3.0
    grain.inputs["Detail"].default_value = 5.0
    grain.inputs["Roughness"].default_value = 0.65
    links.new(tex_coord.outputs["Object"], grain.inputs["Vector"])
    grain_tone = nodes.new("ShaderNodeMapRange")
    grain_tone.location = (-300, -200)
    grain_tone.inputs["To Min"].default_value = 0.75
    grain_tone.inputs["To Max"].default_value = 1.2
    links.new(grain.outputs["Fac"], grain_tone.inputs["Value"])
    grain_rgb = nodes.new("ShaderNodeCombineColor")
    grain_rgb.location = (-100, -200)
    for index in range(3):
        links.new(grain_tone.outputs["Result"], grain_rgb.inputs[index])

    mix = nodes.new("ShaderNodeMix")
    mix.location = (100, 100)
    mix.data_type = 'RGBA'
    mix.blend_type = 'MULTIPLY'
    mix.inputs[0].default_value = 1.0
    links.new(ramp.outputs["Color"], mix.inputs[6])
    links.new(grain_rgb.outputs["Color"], mix.inputs[7])
    links.new(mix.outputs[2], bsdf.inputs["Base Color"])

    roughness = nodes.new("ShaderNodeMapRange")
    roughness.location = (-100, -400)
    roughness.inputs["To Min"].default_value = 0.7
    roughness.inputs["To Max"].default_value = 0.95
    links.new(grain.outputs["Fac"], roughness.inputs["Value"])
    links.new(roughness.outputs["Result"], bsdf.inputs["Roughness"])

    bump = nodes.new("ShaderNodeBump")
    bump.location = (100, -400)
    bump.inputs["Strength"].default_value = 0.3
    bump.inputs["Distance"].default_value = 0.05
    links.new(grain.outputs["Fac"], bump.inputs["Height"])

    # Clay tiles on pitched roofs (index 1-3), gravel on flat ones (0).
    from . import pbr
    from .node_builder import NodeBuilder

    nb = NodeBuilder(mat.node_tree)
    pitched = nb.math('GREATER_THAN', attribute.outputs["Fac"], 0.5)
    tiles = pbr.layer(mat.node_tree, "roof_tiles", mix.outputs[2], roughness.outputs["Result"],
                      pbr.slope_coordinates(mat.node_tree))
    gravel = pbr.layer(mat.node_tree, "gravel", mix.outputs[2], roughness.outputs["Result"], pbr.position(mat.node_tree))
    links.new(nb.mix_color(pitched, gravel[0], tiles[0]), bsdf.inputs["Base Color"])
    flat = nb.math('SUBTRACT', 1.0, pitched)
    rough, height = (nb.math('ADD', nb.math('MULTIPLY', gravel[i], flat), nb.math('MULTIPLY', tiles[i], pitched))
                     for i in (1, 2))
    links.new(rough, bsdf.inputs["Roughness"])
    links.new(pbr.bump(mat.node_tree, height, bump.outputs["Normal"], 0.8), bsdf.inputs["Normal"])

    atmosphere.apply_haze(mat)
    return mat


def get_or_create_window_material():
    """Mesh slot 1, every window pane: the night lighting is wired here, the
    look (frames, rooms, curtains) in window_mat.py. Ground-floor panes are
    see-through glass; EEVEE shows them as such only with
    scene.eevee.use_raytracing."""
    import bpy

    from . import atmosphere, window_mat

    existing = bpy.data.materials.get(WINDOW_MATERIAL_NAME)
    if existing is not None:
        return existing

    mat = bpy.data.materials.new(WINDOW_MATERIAL_NAME)
    mat.diffuse_color = (0.12, 0.18, 0.24, 1.0)
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    links = mat.node_tree.links
    nodes.clear()

    output = nodes.new("ShaderNodeOutputMaterial")
    output.location = (400, 0)
    bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (100, 0)
    bsdf.inputs["IOR"].default_value = 1.45
    links.new(bsdf.outputs["BSDF"], output.inputs["Surface"])

    night_value = nodes.new("ShaderNodeValue")
    night_value.location = (-700, -200)
    night_value.name = NIGHT_MODE_NODE_NAME
    night_value.label = "Night Mode"
    night_value.outputs[0].default_value = 0.0

    # A slow sine "pulse" multiplied into the night-mode emission strength,
    # so lit windows breathe gently rather than holding one flat glow.
    # Phase comes from each building's own procgen_maps_tint attribute
    # (already set per-object in buildings.py for the facade-color
    # variation above) purely as a convenient, already-existing per-object
    # random seed - so buildings pulse out of phase with each other using
    # one shared material and a single driver, not one driver per window.
    pulse_time = nodes.new("ShaderNodeValue")
    pulse_time.location = (-700, -350)
    pulse_time.name = NIGHT_PULSE_NODE_NAME
    pulse_time.label = "Night Pulse Time"
    fcurve = pulse_time.outputs[0].driver_add("default_value")
    fcurve.driver.type = 'SCRIPTED'
    fcurve.driver.expression = f"frame*{_NIGHT_PULSE_SPEED}"

    pulse_phase_attr = nodes.new("ShaderNodeAttribute")
    pulse_phase_attr.location = (-700, -500)
    pulse_phase_attr.attribute_type = 'OBJECT'
    pulse_phase_attr.attribute_name = "procgen_maps_tint"

    pulse_phase = nodes.new("ShaderNodeMath")
    pulse_phase.location = (-500, -500)
    pulse_phase.operation = 'MULTIPLY'
    pulse_phase.inputs[1].default_value = 6.2831853
    links.new(pulse_phase_attr.outputs["Fac"], pulse_phase.inputs[0])

    pulse_input = nodes.new("ShaderNodeMath")
    pulse_input.location = (-500, -350)
    pulse_input.operation = 'ADD'
    links.new(pulse_time.outputs["Value"], pulse_input.inputs[0])
    links.new(pulse_phase.outputs["Value"], pulse_input.inputs[1])

    pulse_sine = nodes.new("ShaderNodeMath")
    pulse_sine.location = (-300, -350)
    pulse_sine.operation = 'SINE'
    links.new(pulse_input.outputs["Value"], pulse_sine.inputs[0])

    pulse_factor = nodes.new("ShaderNodeMapRange")
    pulse_factor.location = (-100, -350)
    pulse_factor.inputs["From Min"].default_value = -1.0
    pulse_factor.inputs["From Max"].default_value = 1.0
    pulse_factor.inputs["To Min"].default_value = _NIGHT_PULSE_RANGE[0]
    pulse_factor.inputs["To Max"].default_value = _NIGHT_PULSE_RANGE[1]
    links.new(pulse_sine.outputs["Value"], pulse_factor.inputs["Value"])

    emission_strength = nodes.new("ShaderNodeMath")
    emission_strength.location = (100, -200)
    emission_strength.operation = 'MULTIPLY'
    links.new(night_value.outputs["Value"], emission_strength.inputs[0])
    links.new(pulse_factor.outputs["Result"], emission_strength.inputs[1])

    # Per-pane night lighting (v0.13): generators/city/buildings.py writes
    # two per-face float attributes on every building mesh - how brightly
    # a pane glows (0 = a dark flat, lit apartments/office bands are
    # contiguous runs of panes on one floor) and how warm its light is.
    # Panes without the attribute (older meshes) read 0 and stay dark.
    lit_attr = nodes.new("ShaderNodeAttribute")
    lit_attr.location = (-100, -650)
    lit_attr.attribute_type = 'GEOMETRY'
    lit_attr.attribute_name = WINDOW_LIT_ATTRIBUTE
    lit_strength = nodes.new("ShaderNodeMath")
    lit_strength.location = (300, -300)
    lit_strength.operation = 'MULTIPLY'
    links.new(emission_strength.outputs["Value"], lit_strength.inputs[0])
    links.new(lit_attr.outputs["Fac"], lit_strength.inputs[1])

    warm_attr = nodes.new("ShaderNodeAttribute")
    warm_attr.location = (-100, -800)
    warm_attr.attribute_type = 'GEOMETRY'
    warm_attr.attribute_name = WINDOW_WARM_ATTRIBUTE
    light_color = nodes.new("ShaderNodeMix")
    light_color.location = (100, -800)
    light_color.data_type = 'RGBA'
    light_color.inputs[6].default_value = WINDOW_LIGHT_COOL
    light_color.inputs[7].default_value = WINDOW_LIGHT_WARM
    links.new(warm_attr.outputs["Fac"], light_color.inputs[0])
    window_mat.build(mat.node_tree, lit_strength.outputs["Value"], light_color.outputs[2])

    atmosphere.apply_haze(mat)
    return mat


def get_or_create_trim_material():
    """Mesh slot 3 on every building: balcony railings, rooftop gear and
    other metal trim - one flat, light, slightly metallic grey shared by
    all (v0.13's near-black read as a solid dark band on every balcony,
    especially at night)."""
    import bpy

    from . import atmosphere

    existing = bpy.data.materials.get(TRIM_MATERIAL_NAME)
    if existing is not None:
        return existing
    mat = bpy.data.materials.new(TRIM_MATERIAL_NAME)
    mat.diffuse_color = (0.62, 0.63, 0.66, 1.0)
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    links = mat.node_tree.links
    nodes.clear()
    output = nodes.new("ShaderNodeOutputMaterial")
    output.location = (300, 0)
    bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Base Color"].default_value = (0.58, 0.59, 0.62, 1.0)
    bsdf.inputs["Roughness"].default_value = 0.4
    bsdf.inputs["Metallic"].default_value = 0.35
    links.new(bsdf.outputs["BSDF"], output.inputs["Surface"])
    atmosphere.apply_haze(mat)
    return mat


_AWNING_COLORS = (
    (0.75, 0.12, 0.10, 1.0),   # red
    (0.10, 0.35, 0.22, 1.0),   # green
    (0.12, 0.22, 0.55, 1.0),   # blue
    (0.85, 0.55, 0.10, 1.0),   # orange
    (0.55, 0.12, 0.40, 1.0),   # plum
    (0.90, 0.85, 0.70, 1.0),   # cream
)


def get_or_create_awning_material():
    """Mesh slot 4: shop awnings and sign boards. One material, a palette
    picked per building through Object Info > Random (buildings are
    separate objects), so a shopping street gets mixed colors for free."""
    import bpy

    from . import atmosphere

    existing = bpy.data.materials.get(AWNING_MATERIAL_NAME)
    if existing is not None:
        return existing
    mat = bpy.data.materials.new(AWNING_MATERIAL_NAME)
    mat.diffuse_color = _AWNING_COLORS[0]
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    links = mat.node_tree.links
    nodes.clear()
    output = nodes.new("ShaderNodeOutputMaterial")
    output.location = (400, 0)
    bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (100, 0)
    bsdf.inputs["Roughness"].default_value = 0.7
    links.new(bsdf.outputs["BSDF"], output.inputs["Surface"])
    info = nodes.new("ShaderNodeObjectInfo")
    info.location = (-500, 0)
    ramp = nodes.new("ShaderNodeValToRGB")
    ramp.location = (-300, 0)
    ramp.color_ramp.interpolation = 'CONSTANT'
    elements = ramp.color_ramp.elements
    elements[0].position = 0.0
    elements[0].color = _AWNING_COLORS[0]
    for index, color in enumerate(_AWNING_COLORS[1:], start=1):
        elements.new(index / len(_AWNING_COLORS)).color = color
    links.new(info.outputs["Random"], ramp.inputs["Fac"])
    links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    atmosphere.apply_haze(mat)
    return mat


def get_or_create_stone_material():
    """Mesh slot 5: plinths, sills, bands, cornices, copings and door
    surrounds - pale cast stone on every building."""
    import bpy

    from . import atmosphere, pbr

    existing = bpy.data.materials.get(STONE_MATERIAL_NAME)
    if existing is not None:
        return existing
    mat = bpy.data.materials.new(STONE_MATERIAL_NAME)
    mat.diffuse_color = STONE_COLOR
    mat.use_nodes = True
    bsdf = next(n for n in mat.node_tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled")
    bsdf.inputs["Base Color"].default_value = STONE_COLOR
    bsdf.inputs["Roughness"].default_value = 0.8
    pbr.texture_principled(mat, "concrete", 'BOX', world=True)
    atmosphere.apply_haze(mat)
    return mat


def _configure_facade_ramp(color_ramp):
    elements = color_ramp.color_ramp.elements
    elements.remove(elements[1])      # the default white stop at 1.0 would hide the last color (schools)
    elements[0].position = 0.0
    elements[0].color = _FACADE_COLORS[0]
    count = len(_FACADE_COLORS)
    for index, color in enumerate(_FACADE_COLORS[1:], start=1):
        element = elements.new((index - 0.5) / (count - 1))       # halfway: EEVEE samples the ramp in 256 steps
        element.color = color


def set_night_mode(enabled: bool, emission_strength: float = 0.25):
    """Toggle the window material's emissive glow on/off.

    `emission_strength` default stays modest (0.25, not 1.0): this
    material is shared by every window on every floor, including upper
    floors that have no modeled interior behind them, so it needs *some*
    emission for those to read as "lit" at night - but at full strength it
    blows out the transmission view of the real ground-floor interiors
    (generators/city/buildings.py's _build_ground_floor_interior), which
    then defeats the point of having built them. Now a tunable parameter
    (ui/panels.py's Lighting section) rather than a fixed constant, but the
    same reasoning still applies to whatever value is passed in."""
    import bpy

    mat = bpy.data.materials.get(WINDOW_MATERIAL_NAME)
    if mat is None or not mat.use_nodes:
        return
    node = mat.node_tree.nodes.get(NIGHT_MODE_NODE_NAME)
    if node is not None:
        node.outputs[0].default_value = emission_strength if enabled else 0.0
