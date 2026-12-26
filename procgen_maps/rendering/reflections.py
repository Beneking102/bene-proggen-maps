"""Planar reflections: EEVEE plane light probes on the river and, when it
rains, on the wet road in front of the camera.

A plane probe renders the scene once more, mirrored, so it shows what
screen-space tracing cannot: the far bank, the sky, the lamp above the
frame. It mirrors at one plane only, while this terrain rolls - hence
`fit_plane` (least squares over the actual surface vertices) and a few
short probes along the river instead of one long one. Each probe costs a
render pass, so only the ones near the camera exist; `update` moves them
when the camera has moved.

Cycles needs none of this: it traces the same glossy surfaces directly and
ignores the probes.
"""
import math

PROBE_PREFIX = "ProcgenMaps_PlanarProbe"
MAX_RIVER_PROBES = 3
RIVER_PIECE = 28.0          # meters of river per probe
ROAD_REACH = 28.0           # half size of the wet road probe
MAX_ROAD_LIFT = 0.45        # meters a road may rise above the plane before a mirror looks wrong
# A probe exactly on the surface it mirrors sees that surface's underside
# instead of the scene (measured in 5.2), so it hovers just above the
# highest point of its piece.
CLEARANCE = 0.02


def fit_plane(points):
    """Least-squares plane z = a x + b y + c through (n, 3) points:
    (centroid, unit normal, height of the highest point above the plane).
    Pure numpy."""
    import numpy as np

    points = np.asarray(points, dtype=np.float64)
    center = points.mean(axis=0)
    local = points - center
    (a, b), *_rest = np.linalg.lstsq(local[:, :2], local[:, 2], rcond=None)
    normal = np.array((-a, -b, 1.0))
    lift = float((local[:, 2] - local[:, :2] @ (a, b)).max())
    return center, normal / np.linalg.norm(normal), lift


def river_pieces(count: int, spacing: float, piece: float = RIVER_PIECE):
    """(first, last) ring index ranges cutting a strip of `count` rings
    `spacing` meters apart into pieces of about `piece` meters."""
    rings = max(1, round(piece / max(spacing, 1e-6)))
    return [(i, min(i + rings, count - 1)) for i in range(0, count - 1, rings)]


def _vertices(obj):
    import numpy as np

    coords = np.empty(len(obj.data.vertices) * 3, dtype=np.float32)
    obj.data.vertices.foreach_get("co", coords)
    return coords.reshape(-1, 3).astype(np.float64)


def _place(index, center, normal, direction, half_width, half_length, lift):
    """Create or move probe `index`: `lift` meters above `center`, its local
    z on `normal`, local y along `direction`."""
    import bpy
    import mathutils

    from . import stage

    name = f"{PROBE_PREFIX}_{index}"
    obj = bpy.data.objects.get(name)
    if obj is None:
        obj = bpy.data.objects.new(name, bpy.data.lightprobes.new(name, 'PLANE'))
        stage.get_or_create_collection().objects.link(obj)
    up = mathutils.Vector(normal)
    along = mathutils.Vector(direction)
    along = (along - up * along.dot(up)).normalized()
    side = along.cross(up)
    rotation = mathutils.Matrix((side, along, up)).transposed().to_4x4()
    # A plane probe spans -1..1, so its scale is the half extent.
    obj.matrix_world = mathutils.Matrix.LocRotScale(mathutils.Vector(center) + up * (lift + CLEARANCE), rotation.to_quaternion(),
                                                    mathutils.Vector((half_width, half_length, 1.0)))
    obj.data.influence_distance = 0.3 + 2.0 * lift      # reaches the lowest point of the piece, too
    return obj


def update(scene, enabled: bool, wetness: float = 0.0):
    """Lay out the probes for the scene camera (the map's center without
    one) and remove the ones no longer needed. Returns how many exist."""
    import bpy
    import numpy as np

    from ..generators.city.water import WATER_OBJECT_NAME
    from . import stage

    eye, ahead = np.zeros(3), np.array((0.0, 1.0, 0.0))
    if scene.camera is not None:
        matrix = scene.camera.matrix_world
        eye, ahead = np.array(matrix.translation), -np.array(matrix.col[2][:3])
    count = 0
    if enabled:
        water = bpy.data.objects.get(WATER_OBJECT_NAME)
        if water is not None and len(water.data.vertices) >= 4:
            rings = _vertices(water).reshape(-1, 2, 3)      # water.py: left and right bank per ring
            middle = rings.mean(axis=1)
            spacing = float(np.linalg.norm(np.diff(middle, axis=0), axis=1).mean())
            focus = eye + ahead * 20.0
            pieces = sorted(river_pieces(len(rings), spacing),
                            key=lambda p: float(np.linalg.norm(middle[p[0]:p[1] + 1].mean(axis=0) - focus)))
            for first, last in pieces[:MAX_RIVER_PROBES]:
                part = rings[first:last + 1]
                center, normal, lift = fit_plane(part.reshape(-1, 3))
                along = middle[last] - middle[first]
                _place(count, center, normal, along, float(np.linalg.norm(part[0, 0] - part[0, 1])) * 0.6,
                       float(np.linalg.norm(along)) / 2.0, lift)
                count += 1
        if wetness > 0.0:
            count += _road_probe(count, eye, ahead)
    eevee = getattr(scene, "eevee", None)
    if count and hasattr(eevee, "use_raytracing"):
        eevee.use_raytracing = True      # EEVEE ignores plane probes without it
    index = count
    while (obj := bpy.data.objects.get(f"{PROBE_PREFIX}_{index}")) is not None:
        stage.remove(obj)
        index += 1
    return count


def _road_probe(index, eye, ahead):
    import bpy
    import numpy as np

    from ..generators.city.streets import STREETS_PREFIX

    streets = [obj for obj in bpy.data.objects if obj.name.startswith(STREETS_PREFIX) and obj.type == 'MESH']
    if not streets:
        return 0
    points = np.vstack([_vertices(obj) for obj in streets])
    flat = ahead[:2] / (math.hypot(*ahead[:2]) or 1.0)
    # The rougher the ground, the smaller the piece that still passes for a plane.
    for reach in (ROAD_REACH, ROAD_REACH * 0.7, ROAD_REACH * 0.45):
        middle = eye[:2] + flat * reach * 0.8
        near = points[np.hypot(points[:, 0] - middle[0], points[:, 1] - middle[1]) < reach]
        if len(near) < 6:
            return 0
        center, normal, lift = fit_plane(near)
        if lift <= MAX_ROAD_LIFT:
            _place(index, center, normal, (flat[0], flat[1], 0.0), reach, reach, lift)
            return 1
    return 0
