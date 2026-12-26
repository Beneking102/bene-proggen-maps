"""PBR texture layers for the addon's shaders.

`materials/pbr_textures.py` computes the maps; this module turns them into
packed Blender images and wraps every set in one shared node group,
`ProcgenMaps_PBR_<set>_<projection>`:

    Color, Roughness, Vector (meters)  ->  Color, Roughness, Height (meters)

The group *modulates* the color it is given (texture / texture average x
input), so every palette in the addon - facade colors, field tones, car
paint - keeps its tone and only gains surface detail. Coordinates are in
meters, so a brick is a brick on every building without any UV unwrapping.

All groups share one strength (the Graphics panel's *PBR Detail* slider):
0 gives back the flat pre-0.16 look, 1 the full texture.

Images hold two maps per set: `Color` (albedo, sRGB) and `Surface`
(R height, G roughness, B ambient occlusion, non-color).
"""
from . import pbr_textures

GROUP_PREFIX = "ProcgenMaps_PBR_"
IMAGE_PREFIX = "ProcgenMaps_Tex_"
# Strongly colored sets that also go on surfaces of another color (gray
# slate roofs): only their brightness is used, or a red/orange pattern
# relative to its own average turns gray into patches of green.
_TINT_ONLY = ("roof_tiles",)
STRENGTH_NODE_NAME = "ProcgenMaps_PBRStrength"
AO_WEIGHT = 0.8              # how much of the AO map darkens the color
DEFAULT_RESOLUTION = 1024

FACTS_PROPERTY = "procgen_maps_texture"
SIZE_PROPERTY = "procgen_maps_size"         # asking image.size would decode it
_pending = {}                # (set, size) -> future of a _compute() not turned into images yet
# What a city uses, first the ones its ground asks for; the rest belongs to dungeons and is computed on demand.
CITY_SETS = ("grass", "gravel", "rock", "asphalt", "concrete", "paving", "plaster", "brick", "carpet", "ceiling_tiles", "roof_tiles",
             "bark", "metal", "wood")

_state = {"resolution": DEFAULT_RESOLUTION, "strength": 1.0}


def _image_name(set_name, kind):
    return f"{IMAGE_PREFIX}{set_name}_{kind}"


def _compute(set_name, size):
    """(color PNG, surface PNG, facts) of a set. numpy only, so it
    may run in a thread. `facts` = average albedo r, g, b, meters, depth."""
    import numpy as np

    maps = pbr_textures.build(set_name, size)
    color, surface = (np.ones((size, size, 4), dtype=np.float32) for _ in range(2))
    color[..., :3] = pbr_textures.linear_to_srgb(maps.albedo)
    surface[..., 0], surface[..., 1], surface[..., 2] = maps.height, maps.roughness, maps.ao
    return pbr_textures.png_bytes(color), pbr_textures.png_bytes(surface), [*(float(c) for c in maps.mean_albedo), maps.meters, maps.depth]


def prepare(set_names):
    """Start computing the missing sets on the other cores (numpy and zlib
    release the GIL) and return at once; get_or_create_images waits for the
    one it needs, everything else goes on meanwhile."""
    import os
    from concurrent.futures import ThreadPoolExecutor

    import bpy

    size = _state["resolution"]
    missing = []
    for set_name in set_names:
        image = bpy.data.images.get(_image_name(set_name, "Surface"))
        if (image is None or image.get(SIZE_PROPERTY) != size) and (set_name, size) not in _pending:
            missing.append(set_name)
    if not missing:
        return
    pool = ThreadPoolExecutor(max_workers=max(1, min(8, (os.cpu_count() or 2) - 1)))
    for set_name in missing:
        _pending[(set_name, size)] = pool.submit(_compute, set_name, size)
    pool.shutdown(wait=False)


def get_or_create_images(set_name: str):
    """(color image, surface image) of a texture set at the current
    resolution, packed into the .blend."""
    import bpy

    size = _state["resolution"]
    names = (_image_name(set_name, "Color"), _image_name(set_name, "Surface"))
    images = [bpy.data.images.get(name) for name in names]
    if all(image is not None and image.get(SIZE_PROPERTY) == size for image in images):
        return tuple(images)

    running = _pending.pop((set_name, size), None)
    color, surface, facts = running.result() if running is not None else _compute(set_name, size)
    result = []
    for name, old, colorspace, png in zip(names, images, ("sRGB", "Non-Color"), (color, surface)):
        image = bpy.data.images.new(name, size, size, alpha=False, float_buffer=False)
        image.colorspace_settings.name = colorspace
        image[FACTS_PROPERTY], image[SIZE_PROPERTY] = facts, size
        image.pack(data=png, data_len=len(png))
        image.source = 'FILE'                     # Blender decodes it when something shows it
        if old is not None:
            old.user_remap(image)
            bpy.data.images.remove(old)
            image.name = name
        result.append(image)
    return tuple(result)


def set_resolution(size: int):
    """Switch every texture already in the file (and later ones) to `size` pixels."""
    import bpy

    _state["resolution"] = int(size)
    for key in [key for key in _pending if key[1] != int(size)]:
        del _pending[key]
    present = [name for name in pbr_textures.TEXTURE_SETS if bpy.data.images.get(_image_name(name, "Color")) is not None]
    prepare(present)
    for set_name in present:
        get_or_create_images(set_name)


def set_strength(strength: float):
    """Retune the shared PBR strength (0 = flat colors, 1 = full detail)."""
    import bpy

    _state["strength"] = float(strength)
    for group in bpy.data.node_groups:
        if group.name.startswith(GROUP_PREFIX):
            node = group.nodes.get(STRENGTH_NODE_NAME)
            if node is not None:
                node.outputs[0].default_value = float(strength)


def get_or_create_group(set_name: str, projection: str = "FLAT"):
    """The shared node group of a texture set. `projection` is the image
    nodes' own: 'FLAT' maps the vector's x/y, 'BOX' blends three planes."""
    import bpy

    from .node_builder import NodeBuilder

    name = f"{GROUP_PREFIX}{set_name}_{projection.lower()}"
    existing = bpy.data.node_groups.get(name)
    if existing is not None:
        return existing

    color_image, surface_image = get_or_create_images(set_name)
    *mean, meters, depth = color_image[FACTS_PROPERTY]

    group = bpy.data.node_groups.new(name, "ShaderNodeTree")
    for socket, kind, direction in (("Color", "NodeSocketColor", 'INPUT'), ("Roughness", "NodeSocketFloat", 'INPUT'),
                                    ("Vector", "NodeSocketVector", 'INPUT'), ("Color", "NodeSocketColor", 'OUTPUT'),
                                    ("Roughness", "NodeSocketFloat", 'OUTPUT'), ("Height", "NodeSocketFloat", 'OUTPUT')):
        group.interface.new_socket(socket, in_out=direction, socket_type=kind)
    nb = NodeBuilder(group)
    links = group.links
    group_in, group_out = nb.new("NodeGroupInput"), nb.new("NodeGroupOutput")
    strength = nb.new("ShaderNodeValue")
    strength.name = STRENGTH_NODE_NAME
    strength.label = "PBR Detail"
    strength.outputs[0].default_value = _state["strength"]

    scaled = nb.new("ShaderNodeVectorMath")
    scaled.operation = 'SCALE'
    scaled.inputs["Scale"].default_value = 1.0 / meters
    links.new(group_in.outputs["Vector"], scaled.inputs[0])

    def texture(image):
        node = nb.new("ShaderNodeTexImage")
        node.image = image
        node.projection = projection
        if projection == 'BOX':
            node.projection_blend = 0.25
        links.new(scaled.outputs["Vector"], node.inputs["Vector"])
        return node.outputs["Color"]

    channels = nb.new("ShaderNodeSeparateColor")
    links.new(texture(surface_image), channels.inputs["Color"])
    height, roughness, ao = channels.outputs[0], channels.outputs[1], channels.outputs[2]

    detail = nb.new("ShaderNodeVectorMath")
    detail.operation = 'MULTIPLY'
    color = texture(color_image)
    if set_name in _TINT_ONLY:
        gray = nb.new("ShaderNodeRGBToBW")
        links.new(color, gray.inputs[0])
        color = gray.outputs[0]
        mean = [0.2126 * mean[0] + 0.7152 * mean[1] + 0.0722 * mean[2]] * 3
    links.new(color, detail.inputs[0])
    detail.inputs[1].default_value = tuple(1.0 / max(c, 0.01) for c in mean)
    occluded = nb.new("ShaderNodeVectorMath")
    occluded.operation = 'SCALE'
    links.new(detail.outputs["Vector"], occluded.inputs[0])
    links.new(nb.map_range(ao, 0.0, 1.0, 1.0 - AO_WEIGHT, 1.0), occluded.inputs["Scale"])
    textured = nb.new("ShaderNodeVectorMath")
    textured.operation = 'MULTIPLY'
    links.new(group_in.outputs["Color"], textured.inputs[0])
    links.new(occluded.outputs["Vector"], textured.inputs[1])

    links.new(nb.mix_color(strength.outputs[0], group_in.outputs["Color"], textured.outputs["Vector"]),
              group_out.inputs["Color"])
    keep = nb.math('SUBTRACT', 1.0, strength.outputs[0])
    links.new(nb.math('ADD', nb.math('MULTIPLY', group_in.outputs["Roughness"], keep),
                      nb.math('MULTIPLY', roughness, strength.outputs[0])), group_out.inputs["Roughness"])
    links.new(nb.math('MULTIPLY', nb.math('MULTIPLY', height, depth), strength.outputs[0]), group_out.inputs["Height"])
    return group


def layer(tree, set_name: str, color, roughness, vector, projection: str = "FLAT"):
    """Insert a texture set into `tree`. `color` / `roughness` are sockets
    or constants, `vector` a socket in meters. Returns the (color,
    roughness, height) output sockets."""
    node = tree.nodes.new("ShaderNodeGroup")
    node.node_tree = get_or_create_group(set_name, projection)
    for name, value in (("Color", color), ("Roughness", roughness), ("Vector", vector)):
        if isinstance(value, (int, float, tuple)):
            node.inputs[name].default_value = value
        else:
            tree.links.new(value, node.inputs[name])
    return node.outputs["Color"], node.outputs["Roughness"], node.outputs["Height"]


def bump(tree, height, normal=None, strength: float = 0.8):
    """A Bump node for a height socket in meters, chained onto `normal`."""
    node = tree.nodes.new("ShaderNodeBump")
    node.inputs["Strength"].default_value = strength
    node.inputs["Distance"].default_value = 1.0
    tree.links.new(height, node.inputs["Height"])
    if normal is not None:
        tree.links.new(normal, node.inputs["Normal"])
    return node.outputs["Normal"]


def position(tree):
    """World position in meters."""
    return tree.nodes.new("ShaderNodeNewGeometry").outputs["Position"]


def object_position(tree):
    """Object-space position (meters at scale 1): follows an instance's rotation."""
    return tree.nodes.new("ShaderNodeTexCoord").outputs["Object"]


def slope_coordinates(tree):
    """(along, up) in meters on a wall or roof plane, whatever direction it
    faces: `along` runs horizontally in the surface, `up` along its slope.
    Courses of bricks and tiles therefore always lie level. (Undefined on
    exactly horizontal faces - use world position there.)"""
    nodes, links = tree.nodes, tree.links
    geometry = nodes.new("ShaderNodeNewGeometry")

    def vector(operation, a, b=None):
        node = nodes.new("ShaderNodeVectorMath")
        node.operation = operation
        for index, value in ((0, a), (1, b)):
            if isinstance(value, tuple):
                node.inputs[index].default_value = value
            elif value is not None:
                links.new(value, node.inputs[index])
        return node

    normal, place = geometry.outputs["True Normal"], geometry.outputs["Position"]
    along = vector('NORMALIZE', vector('CROSS_PRODUCT', (0.0, 0.0, 1.0), normal).outputs["Vector"]).outputs["Vector"]
    up = vector('CROSS_PRODUCT', normal, along).outputs["Vector"]
    combine = nodes.new("ShaderNodeCombineXYZ")
    links.new(vector('DOT_PRODUCT', place, along).outputs["Value"], combine.inputs["X"])
    links.new(vector('DOT_PRODUCT', place, up).outputs["Value"], combine.inputs["Y"])
    return combine.outputs["Vector"]


def texture_principled(material, set_name: str, projection: str = "BOX", world: bool = False, strength: float = 0.8):
    """Add a texture set to an existing Principled material in place: its
    current base color and roughness (constant or linked) become the
    layer's inputs."""
    tree = material.node_tree
    bsdf = next((n for n in tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled"), None)
    if bsdf is None:
        return material

    def current(name):
        socket = bsdf.inputs[name]
        if socket.is_linked:
            return socket.links[0].from_socket
        value = socket.default_value
        return value if isinstance(value, float) else tuple(value)

    color, roughness, height = layer(tree, set_name, current("Base Color"), current("Roughness"),
                                     position(tree) if world else object_position(tree), projection)
    normal_in = bsdf.inputs["Normal"]
    normal = normal_in.links[0].from_socket if normal_in.is_linked else None
    tree.links.new(color, bsdf.inputs["Base Color"])
    tree.links.new(roughness, bsdf.inputs["Roughness"])
    tree.links.new(bump(tree, height, normal, strength), normal_in)
    return material
