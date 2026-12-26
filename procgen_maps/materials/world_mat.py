"""Procedural sky environment.

A Nishita sky texture gives every render a realistic gradient sky + sun
without needing an HDRI image file - set once when terrain is generated
(see ui/operators.py's PROCGEN_OT_generate_terrain), so users get decent
default lighting/reflections without having to build a world shader
themselves.
"""

import math

WORLD_NAME = "ProcgenMaps_Sky"
CLOUD_COVER_NODE_NAME = "ProcgenMaps_CloudCover"
CLOUD_LIT_NODE_NAME = "ProcgenMaps_CloudLit"
CLOUD_SHADE_NODE_NAME = "ProcgenMaps_CloudShade"
CLOUD_SUN_NODE_NAME = "ProcgenMaps_CloudSun"
HORIZON_NODE_NAME = "ProcgenMaps_Horizon"
_LIGHT_NEUTRAL = 0.6                     # share of the sky's light that arrives without its blue
_GROUND_LIGHT = 0.12                     # light from below, as a share of the horizon's
_BOUNCE_TINT = (1.12, 1.0, 0.86, 1.0)    # ... and what color it has instead


def get_or_create_sky_world(sun_elevation=0.6, sun_rotation=2.4, sun_energy=1.0):
    """The shared procedural sky world (created once; see set_sun_position
    / set_sun_energy for the live retuning the Lighting panel does)."""
    import bpy

    from . import atmosphere

    existing = bpy.data.worlds.get(WORLD_NAME)
    if existing is not None:
        return existing

    world = bpy.data.worlds.new(WORLD_NAME)
    world.use_nodes = True
    nodes = world.node_tree.nodes
    links = world.node_tree.links
    nodes.clear()

    output = nodes.new("ShaderNodeOutputWorld")
    output.location = (300, 0)

    background = nodes.new("ShaderNodeBackground")
    background.location = (0, 0)
    background.inputs["Strength"].default_value = sun_energy
    links.new(background.outputs["Background"], output.inputs["Surface"])

    # The sun itself is a light (rendering/sun.py), so the sky that lights
    # the scene has no sun disc; only the camera still sees one.
    skies = []
    for with_disc in (False, True):
        sky = nodes.new("ShaderNodeTexSky")
        sky.location = (-900, 250 if with_disc else 0)
        _set_physical_sky_model(sky)
        sky.sun_elevation = sun_elevation
        sky.sun_rotation = sun_rotation
        sky.sun_disc = with_disc
        if hasattr(sky, "ground_albedo"):
            # Below the horizon the physical sky is black; a grassy albedo
            # gives it the faint bounce glow a real landscape horizon has.
            sky.ground_albedo = 0.3
        # Extra dust/aerosol gives a paler, hazier sky dome than the deep
        # ultramarine the physical model produces at the exposure the addon
        # uses. dust_density is Blender 4.x's Nishita name,
        # aerosol_density the 5.x multiple-scattering model's.
        if hasattr(sky, "air_density"):
            sky.air_density = 1.0
        for prop_name in ("dust_density", "aerosol_density"):
            if hasattr(sky, prop_name):
                setattr(sky, prop_name, 2.5)
        skies.append(sky)
    seen = nodes.new("ShaderNodeMix")
    seen.location = (-600, 0)
    seen.data_type = 'RGBA'
    links.new(nodes.new("ShaderNodeLightPath").outputs["Is Camera Ray"], seen.inputs[0])
    links.new(skies[0].outputs["Color"], seen.inputs[6])
    links.new(skies[1].outputs["Color"], seen.inputs[7])

    # Zenith lift: at the exposures the daytime presets need, the physical
    # sky's zenith is ~10x darker than its horizon and renders near-black.
    # Adding a small constant (before the Background strength, so night
    # mode's 0.05 strength scales it down too) keeps it a deep blue and
    # doubles as a little ambient fill in the shadows.
    lift = nodes.new("ShaderNodeMix")
    lift.location = (-300, 0)
    lift.data_type = 'RGBA'
    lift.blend_type = 'ADD'
    lift.inputs[0].default_value = 1.0
    lift.inputs[7].default_value = (0.35, 0.5, 0.8, 1.0)
    links.new(seen.outputs[2], lift.inputs[6])

    sky_color = _add_clouds(world.node_tree, lift.outputs[2])

    # What lights the scene is less blue than what the camera sees: real
    # shade also gets warm light bounced off ground and walls, which EEVEE
    # does not compute; with the pure sky every shaded wall turned blue.
    light_path = next(n for n in nodes if n.bl_idname == "ShaderNodeLightPath")
    share = nodes.new("ShaderNodeMapRange")
    share.location = (-500, 250)
    share.inputs["To Min"].default_value, share.inputs["To Max"].default_value = _LIGHT_NEUTRAL, 0.0
    links.new(light_path.outputs["Is Camera Ray"], share.inputs["Value"])
    grey = nodes.new("ShaderNodeRGBToBW")
    grey.location = (-300, 250)
    links.new(sky_color, grey.inputs[0])
    warm = nodes.new("ShaderNodeMix")
    warm.location = (-150, 400)
    warm.data_type, warm.blend_type = 'RGBA', 'MULTIPLY'
    warm.inputs[0].default_value = 1.0
    links.new(grey.outputs[0], warm.inputs[6])
    warm.inputs[7].default_value = _BOUNCE_TINT
    lighting = nodes.new("ShaderNodeMix")
    lighting.location = (-150, 150)
    lighting.data_type = 'RGBA'
    links.new(share.outputs["Result"], lighting.inputs[0])
    links.new(sky_color, lighting.inputs[6])
    links.new(warm.outputs[2], lighting.inputs[7])

    # Below the horizon (view direction z < 0) the physical sky is a flat
    # dark disc; where a low camera looks past the terrain edge that read
    # as a black sea. Blend to a pale hazy ground tone there instead - it
    # only matters for that band and for reflections.
    tex_coord = nodes.new("ShaderNodeTexCoord")
    tex_coord.location = (-900, -300)
    direction = nodes.new("ShaderNodeSeparateXYZ")
    direction.location = (-700, -300)
    links.new(tex_coord.outputs["Generated"], direction.inputs["Vector"])
    below = nodes.new("ShaderNodeMapRange")
    below.location = (-500, -300)
    below.inputs["From Min"].default_value = 0.0            # complete before the black begins, or it shows as a dark line
    below.inputs["From Max"].default_value = 0.02
    below.inputs["To Min"].default_value = 1.0
    below.inputs["To Max"].default_value = 0.0
    links.new(direction.outputs["Z"], below.inputs["Value"])
    ground = nodes.new("ShaderNodeMix")
    ground.location = (-150, -200)
    ground.data_type = 'RGBA'
    ground.blend_type = 'MIX'
    # ... the same radiance the aerial perspective fades distant ground to
    # (atmosphere.haze_color_for_sun, see set_clouds), so
    # the horizon skirt, the haze and the sky's own below-horizon band meet
    # in one tone instead of a grey step.
    horizon = nodes.new("ShaderNodeRGB")
    horizon.name = HORIZON_NODE_NAME
    horizon.location = (-350, -350)
    horizon.outputs[0].default_value = atmosphere.DEFAULT_HAZE_COLOR
    # Only the camera sees that bright veil. What lights and mirrors from
    # below is ground: far darker, or shaded walls would glow.
    veil = nodes.new("ShaderNodeMix")
    veil.location = (-250, -450)
    veil.data_type, veil.blend_type = 'RGBA', 'MULTIPLY'
    veil.inputs[0].default_value = 1.0
    links.new(horizon.outputs[0], veil.inputs[6])
    tone = nodes.new("ShaderNodeMapRange")
    tone.location = (-450, -550)
    tone.inputs["To Min"].default_value = _GROUND_LIGHT
    links.new(light_path.outputs["Is Camera Ray"], tone.inputs["Value"])
    links.new(tone.outputs["Result"], veil.inputs[7])
    links.new(veil.outputs[2], ground.inputs[7])
    links.new(below.outputs["Result"], ground.inputs[0])
    links.new(lighting.outputs[2], ground.inputs[6])
    links.new(ground.outputs[2], background.inputs["Color"])

    return world


def _add_clouds(tree, sky):
    """A drifting cloud layer over the color socket `sky`; returns the result.

    The view direction is projected onto a flat ceiling, noise decides where
    a cloud is, and the same noise read a little closer to the sun tells the
    lit side from the shaded one. Water and windows reflect them, too."""
    from .node_builder import NodeBuilder, drive_by_frame

    nb, links = NodeBuilder(tree), tree.links

    def named(kind, name, value):
        node = nb.new(kind)
        node.name = name
        node.outputs[0].default_value = value
        return node.outputs[0]

    cover = named("ShaderNodeValue", CLOUD_COVER_NODE_NAME, 0.0)
    lit = named("ShaderNodeRGB", CLOUD_LIT_NODE_NAME, (20.0, 20.0, 20.0, 1.0))
    shade = named("ShaderNodeRGB", CLOUD_SHADE_NODE_NAME, (8.0, 8.0, 8.0, 1.0))
    toward_sun = nb.new("ShaderNodeCombineXYZ")
    toward_sun.name = CLOUD_SUN_NODE_NAME
    split = nb.new("ShaderNodeSeparateXYZ")
    links.new(nb.new("ShaderNodeTexCoord").outputs["Generated"], split.inputs["Vector"])
    up = nb.math('MAXIMUM', split.outputs["Z"], 0.0)
    ceiling = nb.math('ADD', up, 0.10)
    drift = nb.new("ShaderNodeValue").outputs[0]
    drive_by_frame(drift, "frame * 0.0006")
    place = nb.new("ShaderNodeCombineXYZ")
    links.new(nb.math('ADD', nb.math('DIVIDE', split.outputs["X"], ceiling), drift), place.inputs["X"])
    links.new(nb.math('ADD', nb.math('DIVIDE', split.outputs["Y"], ceiling), nb.math('MULTIPLY', drift, 0.4)), place.inputs["Y"])
    links.new(nb.math('MULTIPLY', drift, 0.35), place.inputs["Z"])
    here = nb.noise(place.outputs["Vector"], 0.85, detail=7.0, roughness=0.56)
    shifted = nb.new("ShaderNodeVectorMath")
    shifted.operation = 'ADD'
    links.new(place.outputs["Vector"], shifted.inputs[0])
    links.new(toward_sun.outputs["Vector"], shifted.inputs[1])
    there = nb.noise(shifted.outputs["Vector"], 0.85, detail=3.0, roughness=0.5)
    edge = nb.math('SUBTRACT', 0.70, nb.math('MULTIPLY', cover, 0.62))
    body = nb.math('MULTIPLY', nb.math('SUBTRACT', here, edge), 7.0)
    body = nb.math('MINIMUM', nb.math('MAXIMUM', body, 0.0), 1.0)
    # Far clouds dissolve in the haze above the horizon, unless the whole sky is covered.
    near = nb.math('MAXIMUM', nb.map_range(up, 0.015, 0.16, 0.0, 1.0), nb.map_range(cover, 0.7, 1.0, 0.0, 1.0))
    body = nb.math('MULTIPLY', nb.math('MULTIPLY', body, near), nb.math('MINIMUM', nb.math('MULTIPLY', cover, 12.0), 1.0))
    light = nb.map_range(nb.math('SUBTRACT', here, there), -0.10, 0.16, 0.0, 1.0)
    thick = nb.map_range(nb.math('SUBTRACT', here, edge), 0.05, 0.35, 1.0, 0.45)
    color = nb.mix_color(nb.math('MULTIPLY', light, thick), shade, lit)
    return nb.mix_color(body, sky, color)


def overcast_radiance(sun_elevation: float):
    """Radiance (r, g, b) of a closed cloud deck: about an eighth of what the sun alone puts on the ground."""
    from ..rendering.sun import irradiance

    light = sum(irradiance(max(sun_elevation, 0.05))) / 3.0
    return tuple(light / 8.0 / math.pi * 1.25 * tint for tint in (0.96, 1.0, 1.07))


def overcast(cover: float) -> float:
    """0 while the sun shines between the clouds ... 1 under a closed deck."""
    t = max(0.0, min(1.0, (cover - 0.55) / 0.4))
    return t * t * (3.0 - 2.0 * t)


def set_clouds(world, cover: float, sun_elevation: float, sun_rotation: float, horizon):
    """Retune the clouds to the sun and the ground's edge to the haze (`horizon`: RGBA radiance)."""
    from ..rendering.sun import direction, irradiance

    if world is None or not world.use_nodes or world.name != WORLD_NAME:
        return
    nodes = world.node_tree.nodes
    if nodes.get(CLOUD_COVER_NODE_NAME) is None:
        return                       # a world from an older version of the add-on
    nodes[CLOUD_COVER_NODE_NAME].outputs[0].default_value = max(0.0, min(1.0, cover))
    nodes[HORIZON_NODE_NAME].outputs[0].default_value = horizon
    gray, closed = overcast_radiance(sun_elevation), overcast(cover)
    sun = irradiance(sun_elevation)
    bright = tuple(c / math.pi * 0.62 + 1.5 for c in sun)
    dark = tuple(b * 0.33 + g * 0.35 for b, g in zip(bright, gray))
    if sun_elevation <= 0.0:                  # the city's own light on the clouds
        bright, dark, gray, closed = (2.9, 2.3, 2.0), (1.7, 1.45, 1.4), (0.0, 0.0, 0.0), 0.0
    for name, clear, deck in ((CLOUD_LIT_NODE_NAME, bright, 1.12), (CLOUD_SHADE_NODE_NAME, dark, 0.80)):
        nodes[name].outputs[0].default_value = tuple(c + (g * deck - c) * closed for c, g in zip(clear, gray)) + (1.0,)
    x, y, _z = direction(max(sun_elevation, 0.05), sun_rotation)
    nodes[CLOUD_SUN_NODE_NAME].inputs["X"].default_value, nodes[CLOUD_SUN_NODE_NAME].inputs["Y"].default_value = 0.16 * x, 0.16 * y


def _set_physical_sky_model(sky_node):
    """Blender 4.x calls the physically based sky model 'NISHITA'; Blender
    5.0 replaced it with 'MULTIPLE_SCATTERING' (plus 'SINGLE_SCATTERING')
    and dropped the old identifier entirely, so assigning 'NISHITA' there
    raises TypeError and broke Generate Terrain outright. Both models share
    the same sun_elevation/sun_rotation/air/dust inputs, so everything else
    in this module is version-agnostic."""
    valid = {item.identifier for item in sky_node.bl_rna.properties["sky_type"].enum_items}
    for candidate in ("NISHITA", "MULTIPLE_SCATTERING"):
        if candidate in valid:
            sky_node.sky_type = candidate
            return


def set_sun_position(world, sun_elevation, sun_rotation):
    """Reuse the same sky texture for night mode by dipping the sun below
    the horizon rather than swapping to a separate flat-color world.

    Only ever touches the addon's own `ProcgenMaps_Sky` world (checked by
    name), not whatever World happens to be assigned to the scene - the
    Lighting panel's sun fields (ui/panels.py) live-update on every drag,
    including before "Generate Terrain" has ever run, when
    `context.scene.world` is still Blender's own default World (or some
    other scene's World); without this check a drag would silently mutate
    that unrelated World's nodes instead of safely no-op'ing."""
    if world is None or not world.use_nodes or world.name != WORLD_NAME:
        return
    for sky in world.node_tree.nodes:
        if sky.bl_idname == "ShaderNodeTexSky":
            sky.sun_elevation = sun_elevation
            sky.sun_rotation = sun_rotation


def set_sun_energy(world, energy):
    """Mirrors set_sun_position but targets the Background node's Strength
    input rather than the sky texture's sun angle. The sun light
    (rendering/sun.py) is scaled by the same value.

    Same by-name guard as set_sun_position, and even more important here:
    a Background node (unlike a Sky Texture node) exists on almost any
    node-enabled World, so without the name check this would silently
    overwrite an unrelated World's Strength far more often."""
    if world is None or not world.use_nodes or world.name != WORLD_NAME:
        return
    background = next((n for n in world.node_tree.nodes if n.bl_idname == "ShaderNodeBackground"), None)
    if background is not None:
        background.inputs["Strength"].default_value = energy
