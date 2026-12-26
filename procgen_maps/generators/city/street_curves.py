"""Streets as Blender curves: drawn by hand, or taken from a generated city
to be edited.

Every curve object in the collection `ProcgenMaps_StreetCurves` is a street
of the 'custom' layout (layout.network_from_curves joins them up). What
kind of street it is stands in the object's `procgen_maps_street_class`
property or, for a curve drawn by hand, in its name: "main..." or
"arterial..." is a main street, "river..." the river, everything else a
side street.
"""
import math
from typing import List, Tuple

from ...utils import polygon as poly

CURVES_COLLECTION_NAME = "ProcgenMaps_StreetCurves"
CLASS_COLORS = {"arterial": (1.0, 0.55, 0.1, 1.0), "local": (0.95, 0.9, 0.3, 1.0), "river": (0.2, 0.55, 1.0, 1.0)}
_RIVER_HALF_WIDTH = 7.0
_STEP = 7.0                      # meters between two points of a bent street
_SHOWN_LIFT = 1.0                # meters above the ground, so the lines stay visible


def class_of(name: str, stored=None) -> str:
    """'arterial', 'local' or 'river' from the stored value or the object's name. Pure Python."""
    if stored in CLASS_COLORS:
        return stored
    name = name.lower()
    if name.startswith(("main", "arterial", "haupt")):
        return "arterial"
    return "river" if name.startswith(("river", "fluss")) else "local"


def resample(points, step=_STEP, closed=False) -> List[Tuple[float, float]]:
    """The polyline with its bends kept and at most `step` meters between two points. Pure Python."""
    points = [tuple(p[:2]) for p in points]
    if closed and math.dist(points[0], points[-1]) > 1e-6:
        points.append(points[0])
    result = points[:1]
    for a, b in zip(points, points[1:]):
        count = max(1, math.ceil(math.dist(a, b) / step - 1e-6))
        result += [(a[0] + (b[0] - a[0]) * k / count, a[1] + (b[1] - a[1]) * k / count) for k in range(1, count + 1)]
    return [p for i, p in enumerate(result) if i == 0 or math.dist(p, result[i - 1]) > 1e-4]


def read(collection=None) -> List[Tuple]:
    """[(points, street class)] - for the river (points, 'river', half width) -
    of every curve in the collection, in map coordinates."""
    import bpy
    from mathutils.geometry import interpolate_bezier

    collection = collection or bpy.data.collections.get(CURVES_COLLECTION_NAME)
    curves = []
    for obj in sorted(collection.all_objects, key=lambda o: o.name) if collection is not None else ():
        if obj.type != 'CURVE':
            continue
        street_class = class_of(obj.name, obj.get("procgen_maps_street_class"))
        for spline in obj.data.splines:
            closed = spline.use_cyclic_u
            if spline.type == 'BEZIER':
                knots = list(spline.bezier_points)
                points = []
                for a, b in zip(knots, knots[1:] + knots[:1] if closed else knots[1:]):
                    count = max(2, int((b.co - a.co).length / _STEP) + 2)
                    points += interpolate_bezier(a.co, a.handle_right, b.handle_left, b.co, count)[:-1]
                if not closed and knots:
                    points.append(knots[-1].co)
            else:
                points = [p.co.to_3d() for p in spline.points]
            if len(points) < 2:
                continue
            line = resample([obj.matrix_world @ p for p in points], closed=closed)
            line = poly.simplify_path(line, 0.15)
            curves.append((line, street_class, float(obj.get("procgen_maps_half_width", _RIVER_HALF_WIDTH)))
                          if street_class == "river" else (line, street_class))
    return curves


def write(layout, graph, height=None, parent=None):
    """Replace the collection's curves by the streets (and river) of a
    planned city: one curve per street between two junctions. The country
    road is left out, it is added to every city."""
    import bpy

    collection = clear()
    parent = parent or bpy.context.scene.collection
    if collection.name not in parent.children:
        parent.children.link(collection)
    lines = [(graph.path(street), street.street_class, 0.0) for street in graph.streets if street.street_class != "country"]
    if layout.river is not None:
        lines.append((layout.river.points, "river", layout.river.half_width))
    names = {"arterial": "Main Street", "local": "Side Street", "river": "River"}
    for index, (points, street_class, half_width) in enumerate(lines, start=1):
        curve = bpy.data.curves.new(f"{names[street_class]} {index:03d}", 'CURVE')
        curve.dimensions = '3D'
        points = poly.simplify_path([tuple(p) for p in points], 0.1)
        closed = math.dist(points[0], points[-1]) < 0.01 and len(points) > 3
        points = points[:-1] if closed else points
        spline = curve.splines.new('POLY')
        spline.points.add(len(points) - 1)
        for point, (x, y) in zip(spline.points, points):
            point.co = (x, y, (height(x, y) if height is not None else 0.0) + _SHOWN_LIFT, 1.0)
        spline.use_cyclic_u = closed
        obj = bpy.data.objects.new(curve.name, curve)
        obj["procgen_maps_street_class"] = street_class
        if half_width:
            obj["procgen_maps_half_width"] = half_width
        obj.color = CLASS_COLORS[street_class]
        obj.show_in_front = True
        obj.hide_render = True
        collection.objects.link(obj)
    return collection


def clear():
    """Empty the curves collection (created if missing) and return it."""
    import bpy

    collection = bpy.data.collections.get(CURVES_COLLECTION_NAME) or bpy.data.collections.new(CURVES_COLLECTION_NAME)
    objects = [obj for obj in collection.objects if obj.type == 'CURVE']
    curves = [obj.data for obj in objects]
    bpy.data.batch_remove(objects)
    bpy.data.batch_remove([curve for curve in curves if curve.users == 0])
    return collection
