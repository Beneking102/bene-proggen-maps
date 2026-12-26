"""Flat materials for placeholder prop primitives (trees, lamp, bench, car,
sign). Assigned once per shared master mesh in assets/factory.py's instance
source collections, so every Instance-Collection Empty shows the same
material at zero extra cost.

Each material sets `diffuse_color` in addition to a Principled BSDF node
setup: Blender's Solid viewport shading mode reads `diffuse_color` (a flat,
non-node RGBA field) for its "Material" color option, ignoring the node
graph entirely - without it, props render as flat mid-gray in Solid mode
even though Material Preview/Rendered would show the right color.
"""

_COLORS = {
    "tree_trunk": (0.25, 0.16, 0.08, 1.0),
    "tree_canopy": (0.070, 0.165, 0.035, 1.0),
    "lamp_pole": (0.15, 0.15, 0.17, 1.0),
    "lamp_head": (0.85, 0.80, 0.55, 1.0),
    "bench": (0.32, 0.20, 0.10, 1.0),
    "car": (0.32, 0.42, 0.55, 1.0),
    "car_glass": (0.015, 0.02, 0.025, 1.0),
    "car_tyre": (0.018, 0.018, 0.018, 1.0),
    "car_light": (0.80, 0.82, 0.85, 1.0),
    "car_taillight": (0.35, 0.01, 0.01, 1.0),
    "bush_leaf": (0.045, 0.120, 0.030, 1.0),
    "street_metal": (0.030, 0.055, 0.045, 1.0),
    "hydrant_red": (0.48, 0.03, 0.02, 1.0),
    "bike_blue": (0.03, 0.14, 0.40, 1.0),
    "cover_grass": (0.060, 0.170, 0.030, 1.0),
    "cover_fern": (0.030, 0.105, 0.022, 1.0),
    "cover_flower_white": (0.80, 0.80, 0.76, 1.0),
    "cover_flower_yellow": (0.80, 0.55, 0.03, 1.0),
    "cover_stone": (0.24, 0.23, 0.21, 1.0),
    "car_rim": (0.45, 0.46, 0.48, 1.0),
    "car_trim": (0.018, 0.018, 0.02, 1.0),
    "car_light_on": (0.95, 0.93, 0.85, 1.0),
    "car_taillight_on": (0.55, 0.02, 0.02, 1.0),
    "car_beam": (0.0, 0.0, 0.0, 1.0),
    "tree_needles": (0.030, 0.105, 0.040, 1.0),
    "sign_pole": (0.20, 0.20, 0.20, 1.0),
    "sign_board": (0.90, 0.90, 0.85, 1.0),
    "rooftop_unit": (0.55, 0.55, 0.58, 1.0),
    "rooftop_tank": (0.45, 0.30, 0.18, 1.0),
    "park_path": (0.62, 0.58, 0.50, 1.0),
    "water": (0.018, 0.070, 0.085, 1.0),
    "bridge": (0.40, 0.40, 0.42, 1.0),
    "furniture_wood": (0.45, 0.30, 0.18, 1.0),
    "furniture_soft": (0.55, 0.20, 0.22, 1.0),
    "furniture_metal": (0.5, 0.5, 0.52, 1.0),
    "furniture_crate": (0.62, 0.48, 0.30, 1.0),
    "interior_floor": (0.55, 0.48, 0.40, 1.0),
    "interior_ceiling": (0.85, 0.84, 0.80, 1.0),
    "fountain_stone": (0.62, 0.60, 0.55, 1.0),
    "fountain_water": (0.16, 0.42, 0.52, 1.0),
    "parking_asphalt": (0.08, 0.08, 0.09, 1.0),
    "parking_line": (0.85, 0.85, 0.78, 1.0),
}

_ROUGHNESS_OVERRIDES = {
    "car": 0.35,
    "car_glass": 0.05,
    "street_metal": 0.45,
    "hydrant_red": 0.4,
    "bike_blue": 0.3,
    "car_tyre": 0.9,
    "car_light": 0.1,
    "car_light_on": 0.1,
    "car_taillight_on": 0.15,
    "car_rim": 0.3,
    "car_trim": 0.5,
    "car_taillight": 0.15,
    "lamp_head": 0.4,
    "furniture_metal": 0.3,
    "interior_floor": 0.6,
    "fountain_water": 0.12,
    "parking_asphalt": 0.9,
    "parking_line": 0.6,
    "water": 0.04,
    "rooftop_tank": 0.55,
}


# Keys whose color is varied per *instance* through Object Info > Random
# (Cycles gives every collection instance its own random value), so a
# street of identical tree/car meshes doesn't read as copy-paste: (hue
# shift range, value/brightness range).
_PER_INSTANCE_VARIATION = {
    "tree_canopy": (0.045, (0.7, 1.35)),
    "tree_needles": (0.02, (0.7, 1.3)),
    "bush_leaf": (0.03, (0.75, 1.3)),
    "cover_fern": (0.03, (0.7, 1.3)),
    "cover_stone": (0.02, (0.6, 1.4)),
    "tree_trunk": (0.02, (0.8, 1.2)),
    "bench": (0.02, (0.8, 1.15)),
}

# Parked cars: a palette picked per instance instead of one blue for all.
_CAR_PALETTE = (
    (0.80, 0.80, 0.82, 1.0),   # silver
    (0.08, 0.08, 0.09, 1.0),   # black
    (0.55, 0.08, 0.06, 1.0),   # red
    (0.12, 0.20, 0.45, 1.0),   # blue
    (0.85, 0.85, 0.85, 1.0),   # white
    (0.25, 0.26, 0.28, 1.0),   # graphite
)


# Texture set per key (materials/pbr_textures.py): (set, world space?, bump
# strength). World space for big static ground pieces, object space for
# anything that is instanced and rotated.
_TEXTURES = {
    "tree_trunk": ("bark", False, 0.9),
    "bench": ("wood", False, 0.6),
    "rooftop_unit": ("metal", False, 0.4),
    "rooftop_tank": ("wood", False, 0.6),
    "park_path": ("paving", True, 0.8),
    "bridge": ("concrete", True, 0.7),
    "furniture_wood": ("wood", False, 0.6),
    "furniture_soft": ("carpet", False, 0.6),
    "furniture_metal": ("metal", False, 0.4),
    "furniture_crate": ("wood", False, 0.7),
    "interior_floor": ("wood", True, 0.5),
    "interior_ceiling": ("ceiling_tiles", True, 0.6),
    "fountain_stone": ("concrete", False, 0.7),
    "parking_asphalt": ("asphalt", True, 0.8),
    "cover_stone": ("rock", False, 0.6),
}
_WET_KEYS = ("park_path", "parking_asphalt", "parking_line", "bridge")
_LEAF_KEYS = ("tree_canopy", "tree_needles", "bush_leaf", "cover_grass", "cover_fern", "cover_flower_white", "cover_flower_yellow")

AUTUMN_NODE_NAME = "ProcgenMaps_Autumn"
_AUTUMN_PALETTE = ((0.30, 0.035, 0.012, 1.0), (0.46, 0.13, 0.015, 1.0), (0.52, 0.25, 0.025, 1.0), (0.50, 0.36, 0.05, 1.0),
                   (0.20, 0.20, 0.035, 1.0))

LAMP_GLOW_NODE_NAME = "ProcgenMaps_LampGlow"
LAMP_GLOW_COLOR = (1.0, 0.72, 0.36, 1.0)
LAMP_GLOW_PER_WATT = 0.03     # emission of a lamp head per watt of its light


CAR_LIGHTS = {"car_light_on": ((1.0, 0.90, 0.72, 1.0), 1.2, 30.0), "car_taillight_on": ((1.0, 0.03, 0.02, 1.0), 0.8, 9.0),
              "car_beam": ((1.0, 0.90, 0.74, 1.0), 0.0, 0.16)}   # color, by day, by night


def set_lamp_glow(strength: float):
    """Emission strength of every street lamp head (0 = off, by day)."""
    _set_glow("lamp_head", strength)


def set_car_lights(night: bool):
    """Head and tail lights of the driving cars."""
    for key, (_color, day, dark) in CAR_LIGHTS.items():
        _set_glow(key, dark if night else day)


def _set_glow(key, strength):
    import bpy

    mat = bpy.data.materials.get(f"ProcgenMaps_Prop_{key}")
    node = mat.node_tree.nodes.get(LAMP_GLOW_NODE_NAME) if mat is not None and mat.use_nodes else None
    if node is not None:
        node.outputs[0].default_value = float(strength)


def _shape_beam(mat):
    """The pool of light in front of a car: added to what lies below, fading out ahead and to the sides."""
    from .node_builder import NodeBuilder

    nb, links = NodeBuilder(mat.node_tree), mat.node_tree.links
    strength = mat.node_tree.nodes[LAMP_GLOW_NODE_NAME].outputs[0]
    along, across = nb.uv("ProcgenMaps_Beam")
    reach = nb.math('MULTIPLY', nb.map_range(along, 0.0, 0.16, 0.0, 1.0), nb.math('POWER', nb.math('SUBTRACT', 1.0, along), 1.7))
    spread = nb.math('ADD', 0.30, nb.math('MULTIPLY', along, 0.70))
    side = nb.math('DIVIDE', across, spread)
    fall = nb.math('EXPONENT', nb.math('MULTIPLY', nb.math('MULTIPLY', side, side), -3.2))
    light = nb.new("ShaderNodeEmission")
    light.inputs["Color"].default_value = CAR_LIGHTS["car_beam"][0]
    links.new(nb.math('MULTIPLY', nb.math('MULTIPLY', reach, fall), strength), light.inputs["Strength"])
    both = nb.new("ShaderNodeAddShader")
    links.new(nb.new("ShaderNodeBsdfTransparent").outputs[0], both.inputs[0])
    links.new(light.outputs[0], both.inputs[1])
    output = next(n for n in mat.node_tree.nodes if n.bl_idname == "ShaderNodeOutputMaterial")
    links.new(both.outputs[0], output.inputs["Surface"])
    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = 'BLENDED'


def _add_glow(mat, bsdf, color, strength=0.0):
    glow = mat.node_tree.nodes.new("ShaderNodeValue")
    glow.name = LAMP_GLOW_NODE_NAME
    glow.outputs[0].default_value = strength
    bsdf.inputs["Emission Color"].default_value = color
    mat.node_tree.links.new(glow.outputs[0], bsdf.inputs["Emission Strength"])


def get_or_create_prop_material(key: str):
    """The shared prop material for `category` (created once; per-instance variation via Object Info)."""
    import bpy

    from . import atmosphere, pbr, wetness

    name = f"ProcgenMaps_Prop_{key}"
    existing = bpy.data.materials.get(name)
    if existing is not None:
        return existing

    color = _COLORS[key]
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = color
    mat.use_nodes = True
    bsdf = next((n for n in mat.node_tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled"), None)
    if bsdf is not None:
        bsdf.inputs["Base Color"].default_value = color
        bsdf.inputs["Roughness"].default_value = _ROUGHNESS_OVERRIDES.get(key, 0.75)
        if key == "car":
            _add_car_palette(mat, bsdf)
        elif key == "car_rim":
            bsdf.inputs["Metallic"].default_value = 0.9
        elif key in _PER_INSTANCE_VARIATION:
            _add_instance_variation(mat, bsdf, color, *_PER_INSTANCE_VARIATION[key])
        elif key == "cover_grass":
            _add_grass_shading(mat, bsdf)
        elif key == "lamp_head":
            _add_glow(mat, bsdf, LAMP_GLOW_COLOR)
        elif key in CAR_LIGHTS:
            _add_glow(mat, bsdf, *CAR_LIGHTS[key][:2])
            if key == "car_beam":
                _shape_beam(mat)
        elif key == "water":
            _add_ripples(mat, bsdf)
        if key in _TEXTURES:
            set_name, world, strength = _TEXTURES[key]
            pbr.texture_principled(mat, set_name, world=world, strength=strength)
            if set_name == "metal":
                bsdf.inputs["Metallic"].default_value = 0.8
        if key in _WET_KEYS:
            wetness.apply(mat)
        if key in _LEAF_KEYS:
            _add_translucency(mat, bsdf)
    if key != "car_beam":
        atmosphere.apply_haze(mat)
    return mat


def _add_translucency(mat, bsdf, amount=0.35):
    """Let light through leaves and blades: a backlit crown glows instead
    of turning black."""
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    output = next(n for n in nodes if n.bl_idname == "ShaderNodeOutputMaterial")
    translucent = nodes.new("ShaderNodeBsdfTranslucent")
    base = bsdf.inputs["Base Color"]
    if base.is_linked:
        links.new(base.links[0].from_socket, translucent.inputs["Color"])
    else:
        translucent.inputs["Color"].default_value = base.default_value
    mix = nodes.new("ShaderNodeMixShader")
    mix.inputs["Fac"].default_value = amount
    links.new(bsdf.outputs["BSDF"], mix.inputs[1])
    links.new(translucent.outputs["BSDF"], mix.inputs[2])
    # Leaves carry normals that point out of the whole crown (blades: up).
    # Renderers flip them on faces seen from behind, which blackens every
    # second leaf - flip those back.
    geometry = nodes.new("ShaderNodeNewGeometry")
    side = nodes.new("ShaderNodeMapRange")
    side.inputs["To Min"].default_value, side.inputs["To Max"].default_value = 1.0, -1.0
    links.new(geometry.outputs["Backfacing"], side.inputs["Value"])
    outward = nodes.new("ShaderNodeVectorMath")
    outward.operation = 'SCALE'
    links.new(geometry.outputs["Normal"], outward.inputs[0])
    links.new(side.outputs["Result"], outward.inputs["Scale"])
    for shader in (bsdf, translucent):
        links.new(outward.outputs["Vector"], shader.inputs["Normal"])
    links.new(mix.outputs["Shader"], output.inputs["Surface"])
    bsdf.inputs["Specular IOR Level"].default_value = 0.25


def _add_grass_shading(mat, bsdf):
    """Grass takes the tone of the field it grows in (the terrain's own
    attributes reach the instances through the scatter nodes), darker at
    the root, with a little variation per tuft."""
    from . import terrain_mat
    from .node_builder import NodeBuilder

    nb = NodeBuilder(mat.node_tree)
    links = mat.node_tree.links

    def instance_attribute(name):
        node = nb.new("ShaderNodeAttribute")
        node.attribute_type = 'INSTANCER'
        node.attribute_name = name
        return node.outputs["Fac"]

    ramp = nb.new("ShaderNodeValToRGB")
    terrain_mat.configure_field_ramp(ramp.color_ramp)
    links.new(instance_attribute("procgen_maps_field_tone"), ramp.inputs["Fac"])
    lawn = nb.mix_color(0.65, terrain_mat.GRASS_DARK, terrain_mat.GRASS_LIGHT)
    tone = nb.mix_color(instance_attribute("procgen_maps_field"), lawn, ramp.outputs["Color"])
    height = nb.new("ShaderNodeSeparateXYZ")
    links.new(nb.new("ShaderNodeTexCoord").outputs["Object"], height.inputs["Vector"])
    vary = nb.map_range(nb.new("ShaderNodeObjectInfo").outputs["Random"], 0.0, 1.0, 0.85, 1.5)
    scaled = nb.new("ShaderNodeVectorMath")
    scaled.operation = 'SCALE'
    links.new(tone, scaled.inputs[0])
    links.new(nb.math('MULTIPLY', nb.map_range(height.outputs["Z"], 0.0, 0.16, 0.45, 1.35), vary), scaled.inputs["Scale"])
    links.new(scaled.outputs["Vector"], bsdf.inputs["Base Color"])


def _add_ripples(mat, bsdf):
    """Small wind ripples: enough to break up the reflection, not enough to lose it."""
    from . import pbr
    from .node_builder import NodeBuilder, drive_by_frame

    nb = NodeBuilder(mat.node_tree)
    place = pbr.position(mat.node_tree)

    def swell(scale, detail, speed):
        node = nb.new("ShaderNodeTexNoise")
        node.noise_dimensions = '4D'
        node.inputs["Scale"].default_value, node.inputs["Detail"].default_value = scale, detail
        mat.node_tree.links.new(place, node.inputs["Vector"])
        drive_by_frame(node.inputs["W"], f"frame * {speed}")
        return node.outputs["Fac"]

    waves = nb.math('ADD', nb.math('MULTIPLY', swell(0.9, 2.0, 0.012), 0.05), nb.math('MULTIPLY', swell(5.0, 3.0, 0.030), 0.008))
    mat.node_tree.links.new(pbr.bump(mat.node_tree, waves, strength=0.5), bsdf.inputs["Normal"])
    bsdf.inputs["IOR"].default_value = 1.33


def _add_instance_variation(mat, bsdf, color, hue_range, value_range):
    nodes = mat.node_tree.nodes
    links = mat.node_tree.links
    info = nodes.new("ShaderNodeObjectInfo")
    info.location = (-700, -200)
    hue = nodes.new("ShaderNodeMapRange")
    hue.location = (-500, -100)
    hue.inputs["To Min"].default_value = 0.5 - hue_range
    hue.inputs["To Max"].default_value = 0.5 + hue_range
    links.new(info.outputs["Random"], hue.inputs["Value"])
    # A second, decorrelated random from the same value for brightness.
    second = nodes.new("ShaderNodeMath")
    second.location = (-500, -300)
    second.operation = 'FRACT'
    scaled = nodes.new("ShaderNodeMath")
    scaled.location = (-650, -400)
    scaled.operation = 'MULTIPLY'
    scaled.inputs[1].default_value = 7.31
    links.new(info.outputs["Random"], scaled.inputs[0])
    links.new(scaled.outputs[0], second.inputs[0])
    value = nodes.new("ShaderNodeMapRange")
    value.location = (-300, -300)
    value.inputs["To Min"].default_value = value_range[0]
    value.inputs["To Max"].default_value = value_range[1]
    links.new(second.outputs[0], value.inputs["Value"])
    hsv = nodes.new("ShaderNodeHueSaturation")
    hsv.location = (-100, 0)
    hsv.inputs["Color"].default_value = color
    links.new(hue.outputs["Result"], hsv.inputs["Hue"])
    links.new(value.outputs["Result"], hsv.inputs["Value"])
    links.new(hsv.outputs["Color"], bsdf.inputs["Base Color"])
    if mat.name.endswith("tree_canopy"):
        autumn = nodes.new("ShaderNodeValue")
        autumn.name = AUTUMN_NODE_NAME
        autumn.outputs[0].default_value = 0.0
        palette = nodes.new("ShaderNodeValToRGB")
        stops = palette.color_ramp.elements
        stops[0].position, stops[0].color = 0.0, _AUTUMN_PALETTE[0]
        stops[1].position, stops[1].color = 1.0, _AUTUMN_PALETTE[-1]
        for index, tone in enumerate(_AUTUMN_PALETTE[1:-1], start=1):
            stops.new(index / (len(_AUTUMN_PALETTE) - 1)).color = tone
        links.new(second.outputs[0], palette.inputs["Fac"])
        turn = nodes.new("ShaderNodeMix")
        turn.data_type = 'RGBA'
        links.new(autumn.outputs[0], turn.inputs[0])
        links.new(hsv.outputs["Color"], turn.inputs[6])
        links.new(palette.outputs["Color"], turn.inputs[7])
        links.new(turn.outputs[2], bsdf.inputs["Base Color"])


def set_autumn(factor: float):
    """How far the broad-leaved trees have turned: 0 summer green ... 1 full autumn."""
    import bpy

    mat = bpy.data.materials.get("ProcgenMaps_Prop_tree_canopy")
    node = mat.node_tree.nodes.get(AUTUMN_NODE_NAME) if mat is not None and mat.use_nodes else None
    if node is not None:
        node.outputs[0].default_value = float(factor)


def _add_car_palette(mat, bsdf):
    nodes = mat.node_tree.nodes
    links = mat.node_tree.links
    info = nodes.new("ShaderNodeObjectInfo")
    info.location = (-500, -200)
    ramp = nodes.new("ShaderNodeValToRGB")
    ramp.location = (-300, 0)
    ramp.color_ramp.interpolation = 'CONSTANT'
    elements = ramp.color_ramp.elements
    elements[0].position = 0.0
    elements[0].color = _CAR_PALETTE[0]
    for index, color in enumerate(_CAR_PALETTE[1:], start=1):
        element = elements.new(index / len(_CAR_PALETTE))
        element.color = color
    links.new(info.outputs["Random"], ramp.inputs["Fac"])
    links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = 0.3
    try:
        bsdf.inputs["Coat Weight"].default_value = 0.6   # clear-coat car paint
    except KeyError:
        pass
