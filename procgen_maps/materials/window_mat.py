"""The window shader: frames, mullions, curtains, and a room behind the glass.

Upper floors have no modeled interior. The shader traces the view ray
into a virtual box behind the pane instead ("interior mapping"): walls,
floor, ceiling and a piece of furniture shift with the viewpoint as in a
real room, at the cost of a few multiplications and without any geometry
or refraction rays. Ground-floor panes stay clear glass, because there is
a furnished room behind them.

Everything is driven by what generators/city/facade.py stores per pane:
the distances to its four edges (two UV maps, in meters), how it is lit,
whether a room is painted, and a random number that picks wall color,
furniture, curtains and blinds.
"""
from .node_builder import NodeBuilder

FRAME_WIDTH = 0.06           # meters
MULLION_PITCH = 1.25         # a wider pane is divided
ROOM_GLOW = 3.2              # keeps a painted room about as bright as the flat glow it replaced

ROOM_WALLS = ((0.62, 0.55, 0.44, 1.0), (0.48, 0.56, 0.60, 1.0))
ROOM_CEILING = (0.80, 0.79, 0.76, 1.0)
ROOM_FLOOR = (0.26, 0.17, 0.10, 1.0)
ROOM_FURNITURE = (0.17, 0.11, 0.07, 1.0)
CURTAIN = (0.78, 0.74, 0.66, 1.0)
BLIND = (0.62, 0.64, 0.66, 1.0)
FRAME_DARK, FRAME_WHITE = (0.045, 0.048, 0.055, 1.0), (0.80, 0.79, 0.76, 1.0)
CLEAR_GLASS = (0.45, 0.58, 0.62, 1.0)


class _Builder(NodeBuilder):
    def vector(self, operation, a, b=None, scale=None):
        node = self.new("ShaderNodeVectorMath")
        node.operation = operation
        for index, value in ((0, a), (1, b)):
            if isinstance(value, tuple):
                node.inputs[index].default_value = value
            elif value is not None:
                self.links.new(value, node.inputs[index])
        if scale is not None:
            self._plug(node.inputs["Scale"], scale)
        return node.outputs["Value" if operation in ('DOT_PRODUCT', 'LENGTH') else "Vector"]

    def lerp(self, a, b, factor):
        return self.math('ADD', self.math('MULTIPLY', a, self.math('SUBTRACT', 1.0, factor)), self.math('MULTIPLY', b, factor))

    def less(self, a, b):
        return self.math('LESS_THAN', a, b)

    def both(self, a, b):
        return self.math('MULTIPLY', a, b)

    def fract(self, value, factor=1.0):
        return self.math('FRACT', self.math('MULTIPLY', value, factor))

    def object_value(self, name):
        node = self.new("ShaderNodeAttribute")
        node.attribute_type, node.attribute_name = 'OBJECT', name
        return node.outputs["Fac"]


def _frame_mask(nb, left, low, right, high):
    width, height = nb.math('ADD', left, right), nb.math('ADD', low, high)
    edge = nb.math('MINIMUM', nb.math('MINIMUM', left, right), nb.math('MINIMUM', low, high))
    count = nb.math('MAXIMUM', nb.math('ROUND', nb.math('DIVIDE', width, MULLION_PITCH)), 1.0)
    pitch = nb.math('MAXIMUM', nb.math('DIVIDE', width, count), 0.01)
    phase = nb.math('ABSOLUTE', nb.math('SUBTRACT', nb.math('FRACT', nb.math('DIVIDE', left, pitch)), 0.5))
    mullion = nb.less(nb.math('MULTIPLY', nb.math('SUBTRACT', 0.5, phase), pitch), 0.028)
    transom = nb.both(nb.band(low, nb.math('MULTIPLY', height, 0.74), 0.024), nb.math('GREATER_THAN', height, 1.9))
    return nb.math('MAXIMUM', nb.less(edge, FRAME_WIDTH), nb.math('MAXIMUM', mullion, transom)), width, height


def _room(nb, tree, left, low, right, high, width, height, seed, seed2):
    """(surface color, daylight, lamp light) where the view ray hits the virtual room."""
    geometry = nb.new("ShaderNodeNewGeometry")
    normal = geometry.outputs["True Normal"]
    along = nb.vector('NORMALIZE', nb.vector('CROSS_PRODUCT', (0.0, 0.0, 1.0), normal))
    incoming = geometry.outputs["Incoming"]              # points back to the viewer
    ray_x = nb.math('MULTIPLY', nb.vector('DOT_PRODUCT', incoming, along), -1.0)
    ray_z = nb.math('MULTIPLY', nb.vector('DOT_PRODUCT', incoming, (0.0, 0.0, 1.0)), -1.0)
    ray_in = nb.math('MAXIMUM', nb.vector('DOT_PRODUCT', incoming, normal), 1e-3)

    depth = nb.math('ADD', 3.2, nb.math('MULTIPLY', seed2, 2.2))
    room_width, room_height = nb.math('ADD', width, 1.0), nb.math('ADD', height, 1.15)
    start_x, start_z = nb.math('ADD', left, 0.5), nb.math('ADD', low, 0.80)

    def reach(start, size, direction):
        forward = nb.math('GREATER_THAN', direction, 0.0)
        distance = nb.lerp(start, nb.math('SUBTRACT', size, start), forward)
        return nb.math('DIVIDE', distance, nb.math('MAXIMUM', nb.math('ABSOLUTE', direction), 1e-4))

    to_side, to_level = reach(start_x, room_width, ray_x), reach(start_z, room_height, ray_z)
    to_back = nb.math('DIVIDE', depth, ray_in)
    hit = nb.math('MINIMUM', nb.math('MINIMUM', to_side, to_level), to_back)
    x = nb.math('ADD', start_x, nb.math('MULTIPLY', ray_x, hit))
    z = nb.math('ADD', start_z, nb.math('MULTIPLY', ray_z, hit))
    inside = nb.math('MULTIPLY', ray_in, hit)

    on_back = nb.math('COMPARE', hit, to_back, 1e-3)
    on_level = nb.both(nb.math('COMPARE', hit, to_level, 1e-3), nb.math('SUBTRACT', 1.0, on_back))
    wall = nb.mix_color(nb.math('GREATER_THAN', seed, 0.5), *ROOM_WALLS)
    cupboard = nb.both(nb.band(x, nb.math('MULTIPLY', room_width, nb.math('ADD', 0.25, nb.math('MULTIPLY', seed2, 0.5))),
                               nb.math('ADD', 0.35, nb.math('MULTIPLY', seed, 0.45))),
                       nb.less(z, nb.math('ADD', 1.0, nb.math('MULTIPLY', seed2, 1.0))))
    color = nb.mix_color(nb.both(on_back, cupboard), wall, ROOM_FURNITURE)
    level = nb.mix_color(nb.math('GREATER_THAN', ray_z, 0.0), ROOM_FLOOR, ROOM_CEILING)
    color = nb.mix_color(on_level, color, level)

    daylight = nb.map_range(nb.math('DIVIDE', inside, depth), 0.0, 1.0, 0.42, 0.10)
    # One lamp under the middle of the ceiling.
    dx = nb.math('SUBTRACT', x, nb.math('MULTIPLY', room_width, 0.5))
    dy = nb.math('SUBTRACT', inside, nb.math('MULTIPLY', depth, 0.45))
    dz = nb.math('SUBTRACT', z, nb.math('SUBTRACT', room_height, 0.4))
    squared = nb.math('ADD', nb.math('ADD', nb.math('MULTIPLY', dx, dx), nb.math('MULTIPLY', dy, dy)), nb.math('MULTIPLY', dz, dz))
    lamp = nb.math('DIVIDE', 1.0, nb.math('ADD', 0.55, nb.math('MULTIPLY', squared, 0.22)))
    return color, daylight, lamp


def _dressing(nb, left, right, high, width, height, seed, seed2, homely):
    """(mask, color) of curtains in homes and blinds in offices."""
    span = nb.math('MULTIPLY', width, nb.math('ADD', 0.07, nb.math('MULTIPLY', seed2, 0.17)))
    curtain = nb.both(nb.both(nb.less(nb.math('MINIMUM', left, right), span), nb.math('GREATER_THAN', seed, 0.30)), homely)
    pleats = nb.map_range(nb.math('SINE', nb.math('MULTIPLY', left, 55.0)), -1.0, 1.0, 0.70, 1.0)
    drop = nb.math('MULTIPLY', height, nb.map_range(seed2, 0.45, 1.0, 0.0, 0.85))
    blind = nb.both(nb.less(high, drop), nb.math('SUBTRACT', 1.0, homely))
    slats = nb.map_range(nb.fract(high, 1.0 / 0.07), 0.0, 1.0, 0.55, 1.0)
    shade = nb.lerp(slats, pleats, curtain)
    tone = nb.new("ShaderNodeCombineColor")
    for index in range(3):
        nb.links.new(shade, tone.inputs[index])
    return nb.math('MAXIMUM', curtain, blind), _multiply(nb, nb.mix_color(curtain, BLIND, CURTAIN), tone.outputs["Color"])


def _multiply(nb, color, other):
    """color x color, or color x number."""
    node = nb.new("ShaderNodeMix")
    node.data_type, node.blend_type = 'RGBA', 'MULTIPLY'
    node.inputs[0].default_value = 1.0
    nb.links.new(color, node.inputs[6])
    nb.links.new(other, node.inputs[7])
    return node.outputs[2]


def build(tree, night_strength, light_color):
    """Fill `tree` around its Principled node. `night_strength` is the glow
    of a pane (0 by day), `light_color` the color of its light."""
    from ..generators.city import buildings

    nb = _Builder(tree)
    bsdf = next(n for n in tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled")
    left, low = nb.uv(buildings.PANE_LOW_UV)
    right, high = nb.uv(buildings.PANE_HIGH_UV)
    seed = nb.attribute(buildings.WINDOW_SEED_ATTRIBUTE)
    painted = nb.attribute(buildings.WINDOW_ROOM_ATTRIBUTE)
    seed2 = nb.fract(seed, 17.31)
    homely = nb.object_value("procgen_maps_frame")

    frame, width, height = _frame_mask(nb, left, low, right, high)
    room, daylight, lamp = _room(nb, tree, left, low, right, high, width, height, seed, seed2)
    dressed, cloth = _dressing(nb, left, right, high, width, height, seed, seed2, homely)
    dressed = nb.both(dressed, painted)
    glass = nb.math('SUBTRACT', 1.0, frame)

    surface = nb.mix_color(dressed, room, cloth)
    day = nb.new("ShaderNodeCombineColor")
    for index in range(3):
        nb.links.new(nb.lerp(daylight, 0.62, dressed), day.inputs[index])
    behind = nb.mix_color(painted, CLEAR_GLASS, _multiply(nb, surface, day.outputs["Color"]))
    nb.links.new(nb.mix_color(frame, behind, nb.mix_color(homely, FRAME_DARK, FRAME_WHITE)), bsdf.inputs["Base Color"])
    nb.links.new(nb.lerp(0.04, 0.45, frame), bsdf.inputs["Roughness"])
    nb.links.new(nb.lerp(1.0, 0.4, frame), bsdf.inputs["Specular IOR Level"])
    nb.links.new(nb.both(nb.math('MULTIPLY', glass, 0.92), nb.math('SUBTRACT', 1.0, painted)), bsdf.inputs["Transmission Weight"])

    glow = nb.mix_color(painted, light_color, _multiply(nb, surface, light_color))
    shape = nb.lerp(1.0, nb.math('MULTIPLY', nb.lerp(lamp, 0.45, dressed), ROOM_GLOW), painted)
    nb.links.new(glow, bsdf.inputs["Emission Color"])
    nb.links.new(nb.both(nb.math('MULTIPLY', night_strength, shape), glass), bsdf.inputs["Emission Strength"])

    # No two panes hang exactly alike: each mirrors a slightly different piece of sky.
    geometry = nb.new("ShaderNodeNewGeometry")
    tilt = nb.new("ShaderNodeCombineXYZ")
    for socket, value in (("X", seed), ("Y", seed2), ("Z", nb.fract(seed, 5.77))):
        nb.links.new(nb.math('MULTIPLY', nb.math('SUBTRACT', value, 0.5), 0.022), tilt.inputs[socket])
    nb.links.new(nb.vector('NORMALIZE', nb.vector('ADD', geometry.outputs["Normal"], tilt.outputs["Vector"])), bsdf.inputs["Normal"])
