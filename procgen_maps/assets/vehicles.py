"""Vehicles: car bodies lofted through cross sections.

A body is a row of stations along its length. Each station says how wide
the car is there and how high its sill, belt line and roof are; the loft
connects them. Stations around the wheels lift the sill along a circle,
which gives real wheel arches, and pillars are simply short stretches of
body color between two stretches of glass.

`vehicle_geometry` is pure Python; `build_mesh` turns it into a mesh.
"""
import math
from typing import Dict, List, NamedTuple, Tuple

BODY, GLASS, TYRE, LIGHT, TAILLIGHT, RIM, TRIM, PLATE, BEAM = range(9)
MATERIALS = ("car", "car_glass", "car_tyre", "car_light", "car_taillight", "car_rim", "car_trim", "sign_board")
DRIVING_MATERIALS = ("car", "car_glass", "car_tyre", "car_light_on", "car_taillight_on", "car_rim", "car_trim", "sign_board", "car_beam")
_SHARP_ANGLE = math.radians(38.0)


class Station(NamedTuple):
    """One cross section, and what lies between it and the next one."""
    x: float               # along the car, front = +
    half: float            # half width at the doors
    belt: float            # height of the belt line (hood, window sill)
    top: float             # height of the roof here; <= belt + 0.12 means open hood
    roof_half: float       # half width of the roof
    panel: str = "body"    # to the next station: 'body' | 'window' (glass at the side) | 'screen' (glass across)


class Shape(NamedTuple):
    """A kind of vehicle."""
    stations: Tuple[Station, ...]      # rear to front
    wheels: Tuple[float, ...]          # x of the axles
    wheel_radius: float
    sill: float                        # ground clearance


SHAPES: Dict[str, Shape] = {
    "sedan": Shape((
        Station(-2.22, 0.78, 0.86, 0.86, 0.60), Station(-2.10, 0.88, 0.98, 0.98, 0.62), Station(-1.52, 0.90, 1.00, 1.00, 0.62, "screen"),
        Station(-0.92, 0.90, 0.98, 1.40, 0.62), Station(-0.82, 0.90, 0.98, 1.42, 0.62, "window"),
        Station(-0.06, 0.90, 0.96, 1.45, 0.63), Station(0.04, 0.90, 0.96, 1.45, 0.63, "window"),
        Station(0.52, 0.90, 0.95, 1.40, 0.61, "screen"), Station(1.16, 0.90, 0.92, 0.92, 0.62),
        Station(1.95, 0.88, 0.80, 0.80, 0.62), Station(2.18, 0.76, 0.66, 0.66, 0.55)), (-1.36, 1.36), 0.33, 0.20),
    "compact": Shape((
        Station(-1.92, 0.76, 0.90, 0.90, 0.58), Station(-1.84, 0.85, 1.00, 1.00, 0.60, "screen"),
        Station(-1.50, 0.86, 1.00, 1.46, 0.60), Station(-1.38, 0.86, 1.00, 1.49, 0.61, "window"),
        Station(-0.42, 0.87, 0.98, 1.53, 0.63), Station(-0.32, 0.87, 0.98, 1.53, 0.63, "window"),
        Station(0.44, 0.87, 0.97, 1.47, 0.61, "screen"), Station(1.12, 0.87, 0.95, 0.95, 0.60),
        Station(1.74, 0.84, 0.84, 0.84, 0.58), Station(1.92, 0.72, 0.68, 0.68, 0.52)), (-1.22, 1.24), 0.31, 0.20),
    "estate": Shape((
        Station(-2.30, 0.80, 0.92, 0.92, 0.62), Station(-2.22, 0.92, 1.06, 1.06, 0.68, "screen"),
        Station(-1.98, 0.93, 1.06, 1.60, 0.68), Station(-1.86, 0.93, 1.06, 1.64, 0.68, "window"),
        Station(-0.98, 0.93, 1.05, 1.68, 0.69), Station(-0.88, 0.93, 1.05, 1.68, 0.69, "window"),
        Station(-0.02, 0.93, 1.04, 1.67, 0.69), Station(0.08, 0.93, 1.04, 1.67, 0.69, "window"),
        Station(0.56, 0.93, 1.03, 1.60, 0.66, "screen"), Station(1.22, 0.93, 1.02, 1.02, 0.66),
        Station(2.06, 0.91, 0.94, 0.94, 0.66), Station(2.28, 0.80, 0.76, 0.76, 0.58)), (-1.38, 1.40), 0.37, 0.24),
    "van": Shape((
        Station(-2.70, 0.96, 1.10, 2.16, 0.84), Station(-2.62, 0.99, 1.10, 2.26, 0.88),
        Station(0.42, 0.99, 1.10, 2.28, 0.88), Station(0.52, 0.99, 1.10, 2.28, 0.88, "window"),
        Station(1.22, 0.99, 1.10, 2.16, 0.84, "screen"), Station(1.96, 0.98, 1.12, 1.12, 0.78),
        Station(2.48, 0.96, 0.98, 0.98, 0.74), Station(2.66, 0.86, 0.80, 0.80, 0.66)), (-1.72, 1.72), 0.36, 0.26),
    "bus": Shape((
        Station(-5.60, 1.18, 1.30, 2.86, 1.10), Station(-5.52, 1.24, 1.30, 2.94, 1.14)) + tuple(
        Station(x, 1.25, 1.28, 2.98, 1.16, panel) for k in range(6) for x, panel in ((-5.0 + 1.62 * k, "window"), (-3.50 + 1.62 * k, "body"))) + (
        Station(4.72, 1.25, 1.28, 2.98, 1.16, "window"), Station(5.34, 1.24, 1.20, 2.94, 1.14, "screen"),
        Station(5.56, 1.20, 1.10, 1.30, 1.06), Station(5.62, 1.16, 0.90, 0.92, 1.02)), (-3.10, 3.30), 0.48, 0.30),
}


def size_of(kind: str) -> Tuple[float, float]:
    """(length, width) in meters, without the mirrors."""
    stations = SHAPES[kind].stations
    return stations[-1].x - stations[0].x, 2.0 * max(station.half for station in stations)


def vehicle_geometry(kind: str, detailed: bool = True, beam: bool = False):
    """(verts, faces, slots) of a vehicle standing on z = 0, front toward +x.
    `beam` adds the pool of light its headlights throw on the road: one flat quad."""
    shape = SHAPES[kind]
    verts: List[Tuple[float, float, float]] = []
    faces: List[Tuple[int, ...]] = []
    slots: List[int] = []

    def add(points, polygons, slot):
        base = len(verts)
        verts.extend(points)
        faces.extend(tuple(base + i for i in polygon) for polygon in polygons)
        slots.extend([slot] * len(polygons))

    def box(x0, x1, y0, y1, z0, z1, slot):
        add([(x, y, z) for z in (z0, z1) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))],
            [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)], slot)

    _loft(shape, detailed, add)
    arch_faces = 14 if detailed else 8
    for x in shape.wheels:
        for side in (-1.0, 1.0):
            outer = max(s.half for s in shape.stations) * side
            _wheel(add, x, outer - side * 0.02, side, shape.wheel_radius, arch_faces, detailed)
    front, rear = shape.stations[-1], shape.stations[0]
    nose, second = shape.stations[-1], shape.stations[-2]
    high = kind in ("van", "bus")
    light_z = (nose.belt + second.belt) / 2.0 - 0.13
    tail_z = rear.belt - (0.12 if not high else 0.25)
    for side in (-1.0, 1.0):
        a, b = side * (front.half - 0.30), side * (front.half - 0.02)
        box(front.x - 0.16, front.x + 0.012, min(a, b), max(a, b), light_z - 0.07, light_z + 0.05, LIGHT)
        a, b = side * (rear.half - 0.26), side * (rear.half + 0.005)
        box(rear.x - 0.012, rear.x + 0.12, min(a, b), max(a, b), tail_z - 0.08, tail_z + (0.05 if not high else 0.30), TAILLIGHT)
    if detailed:
        middle = front.half - 0.36
        box(front.x - 0.10, front.x + 0.010, -middle, middle, light_z - 0.16, light_z + 0.01, TRIM)                       # grille
        box(front.x - 0.10, front.x + 0.014, -front.half + 0.10, front.half - 0.10, shape.sill + 0.03, shape.sill + 0.16, TRIM)
        box(rear.x - 0.014, rear.x + 0.10, -rear.half + 0.10, rear.half - 0.10, shape.sill + 0.03, shape.sill + 0.17, TRIM)
        plate_z = (shape.sill + rear.belt) / 2.0 + (0.02 if not high else -0.15)
        box(rear.x - 0.022, rear.x + 0.05, -0.27, 0.27, plate_z - 0.06, plate_z + 0.06, PLATE)
        box(front.x - 0.05, front.x + 0.022, -0.27, 0.27, shape.sill + 0.05, shape.sill + 0.16, PLATE)
        screen = max((s for s in shape.stations if s.panel == "screen"), key=lambda s: s.x)
        for side in (-1.0, 1.0):                                                                                       # mirrors
            a, b = side * (screen.half + 0.01), side * (screen.half + 0.19)
            z = screen.belt + (0.10 if not high else 0.45)
            box(screen.x + 0.10, screen.x + 0.20, min(a, b), max(a, b), z, z + 0.14, BODY)
    if beam:                        # last, see build_mesh
        start = front.x + 0.4
        add([(start, -3.2, 0.05), (start + 13.0, -3.2, 0.05), (start + 13.0, 3.2, 0.05), (start, 3.2, 0.05)], [(0, 1, 2, 3)], BEAM)
    return verts, faces, slots


def _arch(shape: Shape, x: float) -> float:
    """Height of the body's lower edge at x: the sill, or the wheel arch."""
    reach = shape.wheel_radius + 0.07
    for wheel in shape.wheels:
        offset = abs(x - wheel)
        if offset < reach:
            return max(shape.sill, shape.wheel_radius + math.sqrt(reach * reach - offset * offset) * 0.98)
    return shape.sill


def _at(shape: Shape, x: float) -> Station:
    """The cross section at any x, blended between the two stations around it."""
    stations = shape.stations
    for a, b in zip(stations, stations[1:]):
        if x <= b.x or b is stations[-1]:
            t = (x - a.x) / (b.x - a.x)
            return Station(x, *(p + (q - p) * t for p, q in zip(a[1:5], b[1:5])), a.panel)
    return stations[-1]


def _loft(shape, detailed, add):
    xs = {s.x for s in shape.stations}
    reach = shape.wheel_radius + 0.07
    steps = (-1.0, -0.96, -0.80, -0.55, -0.2, 0.2, 0.55, 0.80, 0.96, 1.0) if detailed else (-1.0, -0.75, 0.0, 0.75, 1.0)
    low, high = shape.stations[0].x, shape.stations[-1].x
    for wheel in shape.wheels:
        xs |= {wheel + reach * step for step in steps if low < wheel + reach * step < high}
    ordered = sorted(xs)
    xs = [x for i, x in enumerate(ordered) if i == 0 or x - ordered[i - 1] > 0.012 or any(x == s.x for s in shape.stations)]
    sections = [next((s for s in shape.stations if s.x == x), None) or _at(shape, x) for x in xs]
    half = [_profile(s, _arch(shape, s.x)) for s in sections]
    count = len(half[0])
    points = []
    for x, profile in zip(xs, half):
        points += [(x, -y, z) for y, z in profile] + [(x, y, z) for y, z in reversed(profile[:-1])]
    ring = 2 * count - 1
    panels = {BODY: [], GLASS: [], TRIM: []}
    for i in range(len(xs) - 1):
        for k in range(ring - 1):
            row = min(k, ring - 2 - k)                       # 0 sill ... 3 side window, 4 roof edge, 5 roof
            glass = sections[i].panel == "window" and row == 3 or sections[i].panel == "screen" and row >= 4
            a = i * ring + k
            panels[GLASS if glass else BODY].append((a, a + ring, a + ring + 1, a + 1)[::-1])
        panels[TRIM].append((i * ring, (i + 1) * ring, (i + 1) * ring + ring - 1, i * ring + ring - 1))       # floor
    last = (len(xs) - 1) * ring
    panels[BODY] += [tuple(range(ring))[::-1], tuple(last + k for k in range(ring))]
    # One shared set of points, so shading runs smoothly across panels.
    base_faces = [(face, slot) for slot, found in panels.items() for face in found]
    for slot in (BODY, GLASS, TRIM):
        faces = [face for face, s in base_faces if s == slot]
        used = sorted({v for face in faces for v in face})
        renumber = {v: i for i, v in enumerate(used)}
        add([points[v] for v in used], [tuple(renumber[v] for v in face) for face in faces], slot)


def _profile(s: Station, sill: float):
    """(y, z) from the sill over the shoulder to the middle of the roof or hood: 7 points."""
    door = min(sill + 0.10, s.belt - 0.16)
    lower = [(s.half * 0.95, min(sill, s.belt - 0.20)), (s.half, max(door, min(sill, s.belt - 0.20) + 0.01)), (s.half, s.belt - 0.10),
             (s.half * 0.965, s.belt)]
    if s.top > s.belt + 0.12:
        return lower + [(s.roof_half + 0.03, s.top - 0.07), (s.roof_half - 0.08, s.top), (0.0, s.top + 0.025)]
    return lower + [(s.half * 0.86, s.belt + 0.03), (s.half * 0.55, s.belt + 0.05), (0.0, s.belt + 0.06)]


def _wheel(add, x, y, side, radius, segments, detailed):
    """A tyre with a rim, its outer face at y."""
    inner = y - side * 0.21
    turn = [math.tau * k / segments for k in range(segments)]

    def ring(r, at):
        return [(x + r * math.cos(a), at, radius + r * math.sin(a)) for a in turn]

    def band(n, m, flip):
        quads = [(n + k, n + (k + 1) % segments, m + (k + 1) % segments, m + k) for k in range(segments)]
        return [q[::-1] for q in quads] if flip else quads

    flip = side < 0.0
    rings = ring(radius * 0.62, y) + ring(radius * 0.94, y) + ring(radius, y - side * 0.03) + ring(radius, inner)
    faces = band(0, segments, not flip) + band(segments, 2 * segments, not flip) + band(2 * segments, 3 * segments, not flip)
    add(rings, faces, TYRE)
    hub = ring(radius * 0.62, y - side * 0.015) + [(x, y - side * (0.05 if detailed else 0.0), radius)]
    add(hub, [((k + 1) % segments, k, segments)[::1 if flip else -1] for k in range(segments)], RIM)


def build_mesh(name: str, params: dict):
    """The vehicle `params["body"]` as a mesh with its material slots."""
    import bpy

    from ..materials import prop_mat

    detailed, driving = params["segments"] > 4, params["driving"]
    beam = driving and params["segments"] > 6
    verts, faces, slots = vehicle_geometry(params["body"], detailed, beam)
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    mesh.update(calc_edges=True)
    mesh.polygons.foreach_set("material_index", slots)
    mesh.shade_smooth()
    mesh.set_sharp_from_angle(angle=_SHARP_ANGLE)
    if beam:                       # the shader fades the light out from these: 0 at the car ... 1 far ahead, -1 ... 1 across
        layer = mesh.uv_layers.new(name="ProcgenMaps_Beam")
        first = len(mesh.loops) - 4
        for corner, uv in enumerate(((0.0, -1.0), (1.0, -1.0), (1.0, 1.0), (0.0, 1.0))):
            layer.data[first + corner].uv = uv
    for key in (DRIVING_MATERIALS if beam else DRIVING_MATERIALS[:-1]) if driving else MATERIALS:
        mesh.materials.append(prop_mat.get_or_create_prop_material(key))
    return mesh
