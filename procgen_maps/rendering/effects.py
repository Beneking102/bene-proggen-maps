"""Moving air: chimney smoke, birds, rain and snowfall.

Everything is Geometry Nodes driven by the frame number: nothing is baked,
any frame can be rendered on its own, and an effect that is switched off has
no object at all. Rain and snow exist only in a box around the scene camera;
each drop falls straight through the box and enters it again on the other
side, so it stays put in the world while the camera moves.

The objects live in the stage collection (rendering/stage.py): exports skip
them. The game export writes an empty per smoking chimney instead, for the
engine's own particles.
"""
import math
import random
from contextlib import contextmanager

SMOKE_NAME = "ProcgenMaps_Smoke"
BIRDS_NAME = "ProcgenMaps_Birds"
RAIN_NAME = "ProcgenMaps_Rain"
SNOWFALL_NAME = "ProcgenMaps_Snowfall"
_SHAPE = "_Shape"                            # suffix of the hidden object an effect copies
WIND_DIRECTION = (0.93, 0.36)
PUFFS = 14                                   # per chimney
_SMOKE_SECONDS = 7.0                         # from the chimney to thin air
_FPS = 24.0
_BOX = (44.0, 44.0, 26.0)                    # meters of weather around the camera
_DROPS = {RAIN_NAME: 16000, SNOWFALL_NAME: 13000}


def world_vents():
    """[(x, y, z, size)] of every smoking chimney in the scene."""
    import mathutils

    import bpy

    found = []
    for obj in bpy.data.objects:
        values = obj.get("procgen_maps_vents")
        if values is None:
            continue
        place = mathutils.Matrix.LocRotScale(obj.location, obj.rotation_euler, None)
        for i in range(0, len(values), 4):
            found.append((*(place @ mathutils.Vector(values[i:i + 3])), values[i + 3]))
    return found


def flock_plan(center, radius: float, height: float, seed: int, flocks: int = 3, birds: int = 13):
    """[(x, y, z, circle radius, phase, speed)]: birds in loose groups, each group around its own point."""
    rng = random.Random(f"procgen_maps:birds:{seed}")
    result = []
    for _flock in range(flocks):
        turn, away = rng.uniform(0.0, math.tau), radius * rng.uniform(0.15, 0.6)
        x, y = center[0] + away * math.cos(turn), center[1] + away * math.sin(turn)
        circle, level, phase = rng.uniform(24.0, 55.0), height + rng.uniform(8.0, 30.0), rng.uniform(0.0, math.tau)
        speed = rng.choice((-1.0, 1.0)) * rng.uniform(8.0, 11.0) / circle / _FPS         # radians per frame
        for _bird in range(birds):
            result.append((x + rng.gauss(0.0, 1.5), y + rng.gauss(0.0, 1.5), level + rng.gauss(0.0, 1.8),
                           circle + rng.gauss(0.0, 3.0), phase + rng.gauss(0.0, 0.16), speed))
    return result


# --- Blender ------------------------------------------------------------------------------------

def update(scene, smoke=True, birds=True, weather="CLEAR", strength=0.6, wind=0.4, seed=0):
    """Create, retune or remove every effect."""
    _smoke(world_vents() if smoke else [], wind)
    _birds(birds, seed)
    _weather(RAIN_NAME, weather == "RAIN", strength, wind)
    _weather(SNOWFALL_NAME, weather == "SNOW", strength, wind)


@contextmanager
def weather_hidden():
    """Without rain and snow for a while: their box around the camera would also fill a room."""
    import bpy

    objects = [obj for obj in (bpy.data.objects.get(name) for name in (RAIN_NAME, SNOWFALL_NAME)) if obj is not None]
    before = [obj.hide_render for obj in objects]
    for obj in objects:
        obj.hide_render = True
    try:
        yield
    finally:
        for obj, hidden in zip(objects, before):
            obj.hide_render = hidden


def _points(name, columns, coords):
    """A mesh of loose points with float attributes."""
    import bpy
    import numpy as np

    mesh = bpy.data.meshes.new(name)
    mesh.vertices.add(len(coords))
    mesh.vertices.foreach_set("co", np.asarray(coords, dtype=np.float32).ravel())
    for label, values in columns.items():
        mesh.attributes.new(label, 'FLOAT', 'POINT').data.foreach_set("value", np.asarray(values, dtype=np.float32))
    mesh.update()
    return mesh


def _object(name, mesh, group, values):
    """The effect's object, created on first use; an old mesh is replaced."""
    import bpy

    from ..assets import scatter
    from . import stage

    obj = bpy.data.objects.get(name)
    if obj is None:
        obj = bpy.data.objects.new(name, mesh)
        obj.hide_select = True
        stage.get_or_create_collection().objects.link(obj)
    elif mesh is not None and obj.data is not mesh:
        old, obj.data = obj.data, mesh
        bpy.data.meshes.remove(old)
    scatter._set_modifier(obj, group, values)
    return obj


def _remove(name):
    """The effect's object with its node group and material."""
    import bpy

    from . import stage

    obj = bpy.data.objects.get(name)
    if obj is None:
        return
    stage.remove(obj)
    for blocks, block_name in ((bpy.data.node_groups, name), (bpy.data.materials, name),
                               (bpy.data.objects, name + _SHAPE), (bpy.data.meshes, name + _SHAPE)):
        block = blocks.get(block_name)
        if block is not None and block.users == 0:
            blocks.remove(block)


def _smoke(vents, wind):
    import bpy

    if not vents:
        _remove(SMOKE_NAME)
        return
    obj = bpy.data.objects.get(SMOKE_NAME)
    signature = f"{len(vents)}:{sum(sum(vent) for vent in vents):.2f}"
    mesh = None
    if obj is None or obj.get("procgen_maps_signature") != signature:
        rng = random.Random("procgen_maps:smoke")
        rows = []
        for x, y, z, size in vents:
            offset = rng.random()
            rows += [(x, y, z, size, (offset + (k + rng.uniform(-0.3, 0.3)) / PUFFS) % 1.0) for k in range(PUFFS)]
        columns = list(zip(*rows))
        mesh = _points(SMOKE_NAME, {"size": columns[3], "phase": columns[4]}, [row[:3] for row in rows])
    obj = _object(SMOKE_NAME, mesh, _smoke_group(), {"Wind": float(wind)})
    obj["procgen_maps_signature"] = signature
    obj.visible_shadow = False


def _birds(enabled, seed):
    import bpy

    from ..generators.city import CITY_ROOT_COLLECTION_NAME

    city = bpy.data.collections.get(CITY_ROOT_COLLECTION_NAME)
    walls = [obj for obj in city.all_objects if obj.get("procgen_maps_boxes") is not None] if city is not None and enabled else []
    if not walls:
        _remove(BIRDS_NAME)
        return
    tops = sorted(obj.location.z + max(list(obj["procgen_maps_boxes"])[5::6]) for obj in walls)
    reach = sorted(math.hypot(obj.location.x, obj.location.y) for obj in walls)[int(len(walls) * 0.7)]
    rows = flock_plan((0.0, 0.0), reach, tops[int(len(tops) * 0.92)], seed)
    columns = list(zip(*rows))
    mesh = _points(BIRDS_NAME, {"circle": columns[3], "phase": columns[4], "speed": columns[5]}, [row[:3] for row in rows])
    _object(BIRDS_NAME, mesh, _birds_group(), {})


def _weather(name, enabled, strength, wind):
    import bpy

    if not enabled or strength <= 0.0:
        _remove(name)
        return
    mesh = None
    if bpy.data.objects.get(name) is None:
        import numpy as np

        rng = np.random.default_rng(7)
        count = _DROPS[name]
        mesh = _points(name, {"share": np.arange(count) / count, "phase": rng.random(count)}, rng.random((count, 3)) * np.array(_BOX))
    obj = _object(name, mesh, _weather_group(name), {"Share": float(strength), "Wind": float(wind)})
    obj.visible_shadow = False


# --- node groups --------------------------------------------------------------------------------

def _tree(name, inputs):
    """(helper, True) for a new node group, (existing group, False) otherwise."""
    import bpy

    from ..assets import scatter

    existing = bpy.data.node_groups.get(name)
    return (existing, False) if existing is not None else (scatter._Tree(name, inputs), True)


def _frame(t):
    return t.new("GeometryNodeInputSceneTime").outputs["Frame"]


def _vector_math(t, operation, *values):
    node = t.new("ShaderNodeVectorMath", operation=operation)
    for value, socket in zip(values, node.inputs):
        t.plug(value, socket)
    return node.outputs["Vector"]


def _set_position(t, geometry, offset=None, position=None):
    node = t.new("GeometryNodeSetPosition")
    t.plug(geometry, node.inputs["Geometry"])
    if offset is not None:
        t.plug(offset, node.inputs["Offset"])
    if position is not None:
        t.plug(position, node.inputs["Position"])
    return node.outputs[0]


def _as_points(t):
    node = t.new("GeometryNodeMeshToPoints")
    t.plug(t.source["Geometry"], node.inputs["Mesh"])
    return node.outputs[0]


def _place(t, points, shape, scale, material, rotation=None, selection=None):
    """`shape` with `material` on every point."""
    dressed = t.new("GeometryNodeSetMaterial")
    t.plug(shape, dressed.inputs["Geometry"])
    dressed.inputs["Material"].default_value = material
    node = t.new("GeometryNodeInstanceOnPoints")
    t.plug(points, node.inputs["Points"])
    t.plug(dressed.outputs[0], node.inputs["Instance"])
    t.plug(scale, node.inputs["Scale"])
    if rotation is not None:
        t.plug(rotation, node.inputs["Rotation"])
    if selection is not None:
        t.plug(selection, node.inputs["Selection"])
    return node.outputs[0]


def _ball(t, subdivisions, radius):
    ball = t.new("GeometryNodeMeshIcoSphere")
    ball.inputs["Radius"].default_value, ball.inputs["Subdivisions"].default_value = radius, subdivisions
    smooth = t.new("GeometryNodeSetShadeSmooth")
    t.plug(ball.outputs["Mesh"], smooth.inputs[0])
    return smooth.outputs[0]


def _smoke_group():
    t, new = _tree(SMOKE_NAME, (("Wind", 'NodeSocketFloat', 0.4),))
    if not new:
        return t
    size, phase = t.attribute("size"), t.attribute("phase")
    age = t.math('FRACT', t.math('ADD', t.math('MULTIPLY', _frame(t), 1.0 / (_SMOKE_SECONDS * _FPS)), phase))
    slow = t.math('POWER', age, 0.8)
    rise = t.math('MULTIPLY', slow, t.math('ADD', 2.2, t.math('MULTIPLY', size, 11.0)))
    drift = t.math('MULTIPLY', t.math('POWER', age, 1.4),
                   t.math('MULTIPLY', t.math('ADD', 0.12, t.source["Wind"]), t.math('ADD', 5.0, t.math('MULTIPLY', size, 16.0))))
    curl = t.math('MULTIPLY', t.math('MULTIPLY', age, t.math('ADD', 0.25, size)), 0.9)

    def wobble(rate, shift):
        return t.math('MULTIPLY', curl, t.math('SINE', t.math('ADD', t.math('MULTIPLY', age, rate), t.math('MULTIPLY', phase, shift))))

    offset = t.rotation(t.math('ADD', t.math('MULTIPLY', drift, WIND_DIRECTION[0]), wobble(9.0, 50.0)),
                        t.math('ADD', t.math('MULTIPLY', drift, WIND_DIRECTION[1]), wobble(7.0, 90.0)), rise)
    points = _set_position(t, _as_points(t), offset=offset)
    store = t.new("GeometryNodeStoreNamedAttribute", data_type='FLOAT', domain='POINT')
    t.plug(points, store.inputs["Geometry"])
    store.inputs["Name"].default_value = "smoke_age"
    t.plug(age, next(s for s in store.inputs if s.name == "Value" and s.enabled))
    scale = t.math('MULTIPLY', t.math('ADD', 0.45, t.math('MULTIPLY', slow, 2.6)), t.math('ADD', 0.12, t.math('MULTIPLY', size, 0.95)))
    spin = t.rotation(t.math('MULTIPLY', phase, 40.0), t.math('MULTIPLY', phase, 70.0), t.math('MULTIPLY', age, 1.5))
    t.plug(_place(t, store.outputs[0], _ball(t, 3, 1.0), scale, _smoke_material(), rotation=spin), t.sink["Geometry"])
    return t.group


def _birds_group():
    t, new = _tree(BIRDS_NAME, ())
    if not new:
        return t
    frame, phase = _frame(t), t.attribute("phase")
    angle = t.math('ADD', t.math('MULTIPLY', frame, t.attribute("speed")), phase)
    circle = t.attribute("circle")
    offset = t.rotation(t.math('MULTIPLY', circle, t.math('COSINE', angle)), t.math('MULTIPLY', circle, t.math('SINE', angle)),
                        t.math('MULTIPLY', t.math('SINE', t.math('MULTIPLY', angle, 3.0)), 1.6))
    points = _set_position(t, _as_points(t), offset=offset)
    turning = t.math('SIGN', t.attribute("speed"))
    heading = t.math('ADD', angle, t.math('MULTIPLY', turning, math.pi / 2.0))
    bank = t.math('MULTIPLY', turning, -0.35)
    birds = _place(t, points, _bird_shape(t), (1.0, 1.0, 1.0), _bird_material(), rotation=t.rotation(bank, 0.0, heading))
    real = t.new("GeometryNodeRealizeInstances")
    t.plug(birds, real.inputs[0])
    # Beats and short glides, every bird in its own rhythm.
    beat = t.math('SINE', t.math('ADD', t.math('MULTIPLY', frame, 0.85), t.math('MULTIPLY', phase, 37.0)))
    active = t.math('GREATER_THAN', t.math('SINE', t.math('ADD', t.math('MULTIPLY', frame, 0.05), t.math('MULTIPLY', phase, 11.0))), -0.45)
    lift = t.math('MULTIPLY', t.attribute("wing"), t.math('ADD', 0.12, t.math('MULTIPLY', t.math('MULTIPLY', beat, active), 0.62)))
    t.plug(_set_position(t, real.outputs[0], offset=t.rotation(0.0, 0.0, lift)), t.sink["Geometry"])
    return t.group


def _bird_shape(t):
    """Body and two wings (0.9 m across), flying toward +x; "wing" = meters from the body."""
    points = ((0.24, 0.0, 0.0), (-0.22, 0.0, 0.0), (0.0, 0.045, 0.02), (0.0, -0.045, 0.02),
              (0.10, 0.22, 0.02), (-0.08, 0.20, 0.02), (-0.06, 0.46, 0.02), (0.10, -0.22, 0.02), (-0.08, -0.20, 0.02), (-0.06, -0.46, 0.02),
              (-0.34, 0.06, 0.0), (-0.34, -0.06, 0.0))
    faces = ((0, 2, 3), (1, 3, 2), (2, 0, 4, 5), (5, 4, 6), (3, 8, 7, 0), (8, 9, 7), (1, 10, 11))
    import bpy

    mesh = bpy.data.meshes.new(BIRDS_NAME + _SHAPE)
    mesh.from_pydata(points, [], faces)
    mesh.attributes.new("wing", 'FLOAT', 'POINT').data.foreach_set("value", [abs(p[1]) if abs(p[1]) > 0.1 and p[0] > -0.3 else 0.0 for p in points])
    mesh.update()
    holder = bpy.data.objects.new(BIRDS_NAME + _SHAPE, mesh)
    info = t.new("GeometryNodeObjectInfo", transform_space='ORIGINAL')
    info.inputs["Object"].default_value = holder
    return info.outputs["Geometry"]


def _weather_group(name):
    t, new = _tree(name, (("Share", 'NodeSocketFloat', 0.6), ("Wind", 'NodeSocketFloat', 0.4)))
    if not new:
        return t
    rain = name == RAIN_NAME
    fall, blow = (-10.5, 5.0) if rain else (-1.15, 2.6)                # m/s straight down, m/s sideways at full wind
    frame, phase = _frame(t), t.attribute("phase")
    seconds = t.math('MULTIPLY', frame, 1.0 / _FPS)
    pace = t.math('ADD', 0.8, t.math('MULTIPLY', phase, 0.4))
    side = t.math('MULTIPLY', t.source["Wind"], blow)
    velocity = t.rotation(t.math('MULTIPLY', side, WIND_DIRECTION[0]), t.math('MULTIPLY', side, WIND_DIRECTION[1]), t.math('MULTIPLY', pace, fall))
    way = t.new("ShaderNodeVectorMath", operation='SCALE')
    t.plug(velocity, way.inputs[0])
    t.plug(seconds, way.inputs["Scale"])
    place = _vector_math(t, 'ADD', t.new("GeometryNodeInputPosition").outputs[0], way.outputs["Vector"])
    if not rain:
        def sway(rate, shift):
            return t.math('MULTIPLY', t.math('SINE', t.math('ADD', t.math('MULTIPLY', seconds, rate), t.math('MULTIPLY', phase, shift))), 0.35)

        place = _vector_math(t, 'ADD', place, t.rotation(sway(1.3, 60.0), sway(1.1, 90.0), 0.0))
    # The box stands in front of the camera; positions wrap around inside it.
    eye, ahead = t.camera_place()
    half = tuple(size / 2.0 for size in _BOX)
    reach = t.new("ShaderNodeVectorMath", operation='SCALE')
    t.plug(ahead, reach.inputs[0])
    reach.inputs["Scale"].default_value = _BOX[0] * 0.42
    corner = _vector_math(t, 'SUBTRACT', _vector_math(t, 'ADD', eye, reach.outputs["Vector"]), half)
    inside = _vector_math(t, 'WRAP', _vector_math(t, 'SUBTRACT', place, corner), _BOX, (0.0, 0.0, 0.0))
    points = _set_position(t, _as_points(t), position=_vector_math(t, 'ADD', corner, inside))
    # Not right in front of the lens, where one drop would cross the whole picture.
    gap = t.new("ShaderNodeVectorMath", operation='DISTANCE')
    t.plug(t.new("GeometryNodeInputPosition").outputs[0], gap.inputs[0])
    t.plug(eye, gap.inputs[1])
    chosen = t.math('MULTIPLY', t.compare(t.attribute("share"), '<', t.source["Share"]), t.compare(gap.outputs["Value"], '>', 1.6))
    if rain:
        drop = t.new("GeometryNodeMeshCube")
        drop.inputs["Size"].default_value = (0.0075, 0.0075, 0.55)
        lean = t.math('ARCTAN2', side, -fall)
        tilt = t.rotation(t.math('MULTIPLY', lean, WIND_DIRECTION[1]), t.math('MULTIPLY', lean, -WIND_DIRECTION[0]), 0.0)
        made = _place(t, points, drop.outputs["Mesh"], t.math('ADD', 0.6, t.math('MULTIPLY', phase, 0.6)), _drop_material(name, 0.20),
                      rotation=tilt, selection=chosen)
    else:
        made = _place(t, points, _ball(t, 1, 0.017), t.math('ADD', 0.55, t.math('MULTIPLY', phase, 0.9)), _drop_material(name, 0.9), selection=chosen)
    t.plug(made, t.sink["Geometry"])
    return t.group


# --- materials ----------------------------------------------------------------------------------

def _transparent_mix(mat, shader, alpha):
    tree = mat.node_tree
    output = next(n for n in tree.nodes if n.bl_idname == "ShaderNodeOutputMaterial")
    mix, clear = tree.nodes.new("ShaderNodeMixShader"), tree.nodes.new("ShaderNodeBsdfTransparent")
    if hasattr(alpha, "links"):
        tree.links.new(alpha, mix.inputs["Fac"])
    else:
        mix.inputs["Fac"].default_value = alpha
    tree.links.new(clear.outputs[0], mix.inputs[1])
    tree.links.new(shader, mix.inputs[2])
    tree.links.new(mix.outputs[0], output.inputs["Surface"])
    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = 'BLENDED'
    return mat


def _smoke_material():
    import bpy

    from ..materials.node_builder import NodeBuilder

    existing = bpy.data.materials.get(SMOKE_NAME)
    if existing is not None:
        return existing
    mat = bpy.data.materials.new(SMOKE_NAME)
    mat.use_nodes = True
    nb, links = NodeBuilder(mat.node_tree), mat.node_tree.links
    mat.node_tree.nodes.remove(next(n for n in mat.node_tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled"))
    info = nb.new("ShaderNodeAttribute")
    info.attribute_type, info.attribute_name = 'INSTANCER', "smoke_age"
    age = info.outputs["Fac"]
    # Opaque in the middle of a puff, nothing at its rim; torn by noise as it ages.
    rim = nb.new("ShaderNodeLayerWeight")
    rim.inputs["Blend"].default_value = 0.5
    core = nb.math('POWER', nb.math('SUBTRACT', 1.0, rim.outputs["Facing"]), 1.6)
    torn = nb.map_range(nb.noise(nb.new("ShaderNodeTexCoord").outputs["Object"], 1.7, detail=3.0), 0.30, 0.68, 0.0, 1.0)
    fade = nb.math('MULTIPLY', nb.math('POWER', nb.math('SUBTRACT', 1.0, age), 1.5), nb.map_range(age, 0.0, 0.07, 0.0, 1.0))
    front = nb.math('SUBTRACT', 1.0, nb.new("ShaderNodeNewGeometry").outputs["Backfacing"])
    alpha = nb.math('MULTIPLY', nb.math('MULTIPLY', nb.math('MULTIPLY', core, torn), nb.math('MULTIPLY', fade, front)), 0.55)
    soot = nb.new("ShaderNodeBsdfDiffuse")
    soot.inputs["Color"].default_value = (0.62, 0.62, 0.64, 1.0)
    glow = nb.new("ShaderNodeBsdfTranslucent")
    glow.inputs["Color"].default_value = (0.62, 0.62, 0.64, 1.0)
    both = nb.new("ShaderNodeMixShader")
    links.new(soot.outputs[0], both.inputs[1])
    links.new(glow.outputs[0], both.inputs[2])
    _transparent_mix(mat, both.outputs[0], alpha)
    return mat


def _bird_material():
    import bpy

    mat = bpy.data.materials.get(BIRDS_NAME)
    if mat is None:
        mat = bpy.data.materials.new(BIRDS_NAME)
        mat.use_nodes = True
        bsdf = next(n for n in mat.node_tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled")
        bsdf.inputs["Base Color"].default_value, bsdf.inputs["Roughness"].default_value = (0.035, 0.035, 0.040, 1.0), 0.8
    return mat


def _drop_material(name, alpha):
    import bpy

    mat = bpy.data.materials.get(name)
    if mat is None:
        mat = bpy.data.materials.new(name)
        mat.use_nodes = True
        nodes = mat.node_tree.nodes
        nodes.remove(next(n for n in nodes if n.bl_idname == "ShaderNodeBsdfPrincipled"))
        # Lit from all sides, like water and ice crystals are.
        front, back, both = nodes.new("ShaderNodeBsdfDiffuse"), nodes.new("ShaderNodeBsdfTranslucent"), nodes.new("ShaderNodeAddShader")
        front.inputs["Color"].default_value = back.inputs["Color"].default_value = (0.92, 0.94, 0.97, 1.0)
        mat.node_tree.links.new(front.outputs[0], both.inputs[0])
        mat.node_tree.links.new(back.outputs[0], both.inputs[1])
        _transparent_mix(mat, both.outputs[0], alpha)
    return mat
