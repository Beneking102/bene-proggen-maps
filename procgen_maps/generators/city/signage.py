"""Street signage: stop signs, speed-limit signs, street-name signs, and
traffic lights - placed by deterministic, rule-based logic driven by the
street graph's intersection degree (reusing streets.py's own >=3 "real
intersection" gate via graph.node_degree) and street_class hierarchy
(arterial/local), the same way zones.py is rule-based classification
rather than props.py's density-driven scatter.

At every real intersection, the pair of incident edges most nearly
opposite each other (see through_pair) is treated as the priority
"through" route and never gets a stop sign, mirroring how a real minor
junction works - only the non-through local approaches stop. Any
intersection with 2+ arterial approaches gets a traffic light instead
(a decorative red/yellow/green head, no simulation) rather than nothing,
since a real arterial-arterial crossing is normally signaled, not
stop-sign controlled. Every street still gets speed-limit repeater signs
at a class-dependent interval, and every arterial approach at a real
intersection gets a street-name sign (one name drawn per edge, from a
small deterministic word bank, so both ends of the same edge agree).

All three sign types are built as bespoke mesh/FONT objects directly in
this module's build step (mirroring special_buildings.py's _build_sign
idiom) instead of through assets/factory.py's Instance-Collection
pipeline: that pipeline shares one master mesh per asset_id across every
instance, which cannot vary per-instance text - needed here for
speed-limit numbers and street names - so bespoke construction keeps this
feature self-contained in one new module rather than touching the shared
assets/factory.py used by every other prop type.

Known pre-existing limitation (not introduced here): stop signs and
street-name signs only ever appear at a real intersection (graph.
node_degree[node] >= 3, the same gate streets.py's own intersection-fan
decoration already uses). Raster-mode presets (Metropole, Industrial)
currently never produce such a node at all - every node in their street
graph has degree 1 - because generators/city/layout.py's
_raster_street_segments computes each block's street-exit point per
neighbor pair from that pair's own center-to-center direction; a block
touching 3+ neighbors gets a different, non-coincident exit point for
each one, so build_street_graph's endpoint-snapping never merges them
into one shared junction node. Grid-mode presets (Kleinstadt, Dorf) are
unaffected. Speed-limit signs still place normally everywhere (they're
purely per-edge, not intersection-driven). Fixing the underlying raster
street topology is out of scope here - it would require deriving each
shared block-to-block boundary's actual midpoint from the raster grid's
adjacency rather than a centerline ray, a larger, separate change.
"""
import math
import random
from collections import defaultdict
from dataclasses import dataclass
from typing import Dict, List, Tuple

from ...utils.polygon import BoxIndex
from ...utils.spatial import SpatialHashGrid
from .buildings import BuildingPlan
from .layout import street_width
from .props import PropPlacement, walk_streets
from .setback import Roads
from .streets import StreetGraph

SIGNAGE_PREFIX = "ProcgenMaps_Signage"

SPEED_LIMIT_KMH = {"arterial": 50, "local": 30, "country": 100}
_SPEED_SIGN_INTERVAL = {"arterial": 140.0, "local": 200.0, "country": 400.0}
_SPEED_SIGN_MIN_EDGE_LENGTH = 15.0

_STREET_NAME_WORDS = ("Oak", "Maple", "Elm", "Birch", "Cedar", "Willow", "Pine", "Ash",
                      "Chestnut", "Linden", "Poplar", "Alder", "Hazel", "Rowan", "Larch", "Beech")
_STREET_NAME_SUFFIXES = ("Street", "Avenue", "Boulevard", "Lane", "Road", "Way", "Drive")
_SIGNAGE_SEED_OFFSET = 51829  # decorrelates this module's rng stream from special_buildings.py's (+9973)

# A pair of incident edges at a node is treated as one continuous priority
# "through" route (see through_pair) when their outward directions
# are within this far of exactly opposite (dot product of the two unit
# direction vectors below this threshold). -1.0 is perfectly opposite;
# -0.5 allows roughly +-60 degrees of slack for jittered grid geometry.
_THROUGH_ROUTE_DOT_THRESHOLD = -0.5

_SIGN_FOOTPRINT_RADIUS = {"stop": 0.4, "speed_limit": 0.35, "street_name": 0.45, "traffic_light": 0.3}

_POLE_HALF_WIDTH = 0.03
_SPEED_SIGN_POLE_HEIGHT = 2.0
_SPEED_SIGN_BOARD_WIDTH = 0.6
_SPEED_SIGN_BOARD_THICKNESS = 0.03
_NAME_SIGN_POLE_HEIGHT = 2.4
_NAME_SIGN_BOARD_WIDTH = 1.1
_NAME_SIGN_BOARD_HEIGHT = 0.3
_NAME_SIGN_BOARD_THICKNESS = 0.03
_STOP_SIGN_POLE_HEIGHT = 2.3
_STOP_SIGN_BOARD_RADIUS = 0.35
_STOP_SIGN_BOARD_THICKNESS = 0.03
_TRAFFIC_LIGHT_POLE_HEIGHT = 4.0
_TRAFFIC_LIGHT_HEAD_WIDTH = 0.28
_TRAFFIC_LIGHT_HEAD_DEPTH = 0.18
_TRAFFIC_LIGHT_HEAD_HEIGHT = 0.8
_TRAFFIC_LIGHT_LENS_SIZE = 0.16
_TRAFFIC_LIGHT_LENS_THICKNESS = 0.02


@dataclass
class SignPlacement:
    """One placed sign: kind, text, location, heading."""
    kind: str                              # 'stop' | 'speed_limit' | 'street_name'
    location: Tuple[float, float, float]   # (x, y, z) - z already sampled from terrain, like PropPlacement
    rotation_z: float = 0.0
    text: str = ""                         # "" for stop; "30"/"50" for speed_limit; "<Word> <Suffix>" for street_name


def _facing_to_rotation_z(fx: float, fy: float) -> float:
    """Yaw about world Z so a sign's -Y-default-facing readable side (the
    same convention special_buildings.py's _build_sign establishes: a
    fresh Font object's front points world -Y at rotation_euler=(pi/2, 0,
    0), see that function's own comment) points toward the horizontal unit
    direction (fx, fy) instead. Derivation: Blender's default 'XYZ' euler
    composes as Rz(rz) @ Ry(ry) @ Rx(rx); with rx=pi/2 fixed, Rx alone
    sends local +Z to world -Y (the base case), then Rz(theta) sends that
    to world (sin(theta), -cos(theta)) - solving (fx, fy) = (sin(theta),
    -cos(theta)) for theta gives atan2(fx, -fy)."""
    return math.atan2(fx, -fy)


@dataclass
class _Approach:
    """One street as seen from one of its two junctions."""
    street: int                     # index into graph.streets
    street_class: str
    direction: Tuple[float, float]  # unit vector from the junction into the street
    length: float
    at: object                      # (meters from the junction, meters to the right of a driver arriving there) -> (x, y)


def junction_approaches(graph: StreetGraph, preset) -> Dict[int, List[_Approach]]:
    """Every street end that meets a junction, per junction node."""
    result = defaultdict(list)
    for index, (ribbon, _width, _a, _b, street) in enumerate(walk_streets(graph, preset, country=True)):
        (ax, ay), (bx, by) = ribbon.direction(0.0), ribbon.direction(ribbon.length)
        # Arriving at the end of the ribbon its right side is right; arriving at its start it is the left one.
        for node, direction, at in (
                (street.nodes[0], (ax, ay), lambda back, right, r=ribbon: r.point(back, right)),
                (street.nodes[-1], (-bx, -by), lambda back, right, r=ribbon: r.point(r.length - back, -right))):
            if graph.node_degree.get(node, 0) >= 3:
                result[node].append(_Approach(index, street.street_class, direction, ribbon.length, at))
    return result


def through_pair(directions) -> Tuple[int, int]:
    """Indices of the two streets that leave a junction closest to opposite
    directions: one priority route that just goes on. () if none does."""
    best, best_dot = (), _THROUGH_ROUTE_DOT_THRESHOLD
    for i in range(len(directions)):
        for j in range(i + 1, len(directions)):
            dot = directions[i][0] * directions[j][0] + directions[i][1] * directions[j][1]
            if dot < best_dot:
                best, best_dot = (i, j), dot
    return best


def name_streets(graph: StreetGraph, approaches, rng) -> Dict[int, str]:
    """One name per arterial street, kept across every junction it runs straight through."""
    parent = {i: i for i, street in enumerate(graph.streets) if street.street_class == "arterial"}

    def root(i):
        while parent[i] != i:
            i = parent[i]
        return i

    for found in approaches.values():
        pair = [found[k].street for k in through_pair([a.direction for a in found])]
        if len(pair) == 2 and all(i in parent for i in pair):
            parent[max(root(pair[0]), root(pair[1]))] = min(root(pair[0]), root(pair[1]))
    names = {i: f"{rng.choice(_STREET_NAME_WORDS)} {rng.choice(_STREET_NAME_SUFFIXES)}" for i in parent if parent[i] == i}
    return {i: names[root(i)] for i in parent}


def plan_signage(graph: StreetGraph, preset, seed=None, terrain_params=None,
                  building_plans: List[BuildingPlan] = None,
                  prop_placements: List[PropPlacement] = None) -> List[SignPlacement]:
    """Compute collision-free stop/speed-limit/street-name sign placements.

    Driven entirely by the street graph's own streets/node_degree - no
    block/zone input, unlike plan_props, since none of the three sign
    types are zone-driven. `building_plans`/`prop_placements` are only
    used so a sign never lands on top of a building or an already-planned
    prop."""
    from .. import terrain as terrain_gen
    from ...assets import library

    rng = random.Random((preset.seed if seed is None else seed) + _SIGNAGE_SEED_OFFSET)
    grid = SpatialHashGrid(cell_size=5.0)
    placements: List[SignPlacement] = []

    roads = Roads(graph, preset)
    buildings = BoxIndex([box for plan in building_plans or [] for box in plan.boxes])

    for index, placement in enumerate(prop_placements or []):
        px, py, _pz = placement.location
        radius = library.get_asset(placement.asset_id).footprint_radius
        grid.insert(f"prop_{index}", px, py, radius)

    def height_at(x, y):
        if terrain_params is None:
            return 0.0
        # +0.02: a sign post's flat bottom cap sits exactly at ground
        # height otherwise, coplanar with the terrain surface there and
        # prone to the same z-fighting streets.py's own +0.05 road-strip
        # epsilon avoids (smaller here since posts are near-vertical, not
        # a flat strip lying full-face against the terrain).
        return terrain_gen.sample_world_height(x, y, terrain_params) + 0.02

    def try_place(kind, x, y, rotation_z, text=""):
        radius = _SIGN_FOOTPRINT_RADIUS[kind]
        if grid.has_collision(x, y, radius) or buildings.hits(x, y, radius):
            return False
        if roads.clearance(x, y) < 0.15:
            return False                       # where streets meet at a sharp angle, one's sidewalk is the other's asphalt
        grid.insert(f"{kind}_{len(placements)}", x, y, radius)
        placements.append(SignPlacement(kind, (x, y, height_at(x, y)), rotation_z, text))
        return True

    approaches = junction_approaches(graph, preset)
    corner = max(preset.street_width_arterial, preset.street_width_local) / 2.0 + 1.5     # behind the crossing street's curb

    for found in approaches.values():
        through = through_pair([approach.direction for approach in found])
        # Stop signs: every local approach at a real intersection, except the
        # two streets that form the priority route - that route never stops,
        # matching how a real minor junction works.
        for index, approach in enumerate(found):
            if index in through or approach.street_class != "local":
                continue
            half = street_width(preset, approach.street_class) / 2.0
            x, y = approach.at(min(corner, approach.length * 0.6), half + 1.0)
            try_place("stop", x, y, _facing_to_rotation_z(*approach.direction))       # faces the oncoming driver

    # Traffic lights: any intersection with 2+ arterial streets - real
    # crossings like this are normally signaled.
    for found in approaches.values():
        arterial = [approach for approach in found if approach.street_class == "arterial"]
        if len(arterial) < 2:
            continue
        approach = arterial[0]
        x, y = approach.at(min(corner, approach.length * 0.4), preset.street_width_arterial / 2.0 + 1.0)
        try_place("traffic_light", x, y, _facing_to_rotation_z(*approach.direction))

    # Speed-limit repeater signs: per street, independent of prop_density
    # (a traffic-logic rule, not a decorative-density knob).
    for ribbon, width, _a, _b, street in walk_streets(graph, preset, country=True):
        if ribbon.length < _SPEED_SIGN_MIN_EDGE_LENGTH:
            continue
        n_signs = max(1, int(ribbon.length / _SPEED_SIGN_INTERVAL[street.street_class]))
        for i in range(n_signs):
            along = ribbon.length * (i + 0.5) / n_signs
            # On the right, facing the traffic that arrives from the street's start.
            dx, dy = ribbon.direction(along)
            try_place("speed_limit", *ribbon.point(along, -(width / 2.0 + 1.0)), _facing_to_rotation_z(-dx, -dy),
                      text=str(SPEED_LIMIT_KMH[street.street_class]))

    # Street-name signs at every junction an arterial street touches, on the
    # curb opposite the stop-sign slot and facing across the road.
    names = name_streets(graph, approaches, rng)
    for found in approaches.values():
        for approach in found:
            if approach.street not in names:
                continue
            x, y = approach.at(min(corner, approach.length * 0.4), -(preset.street_width_arterial / 2.0 + 1.0))
            dx, dy = approach.direction
            try_place("street_name", x, y, _facing_to_rotation_z(-dy, dx), text=names[approach.street])

    return placements


def _get_or_create_signage_material(key, color, emission_strength=0.0):
    import bpy

    name = f"ProcgenMaps_Signage_{key}"
    existing = bpy.data.materials.get(name)
    if existing is not None:
        return existing

    from ...materials import atmosphere

    mat = bpy.data.materials.new(name)
    mat.diffuse_color = color
    mat.use_nodes = True
    bsdf = next((n for n in mat.node_tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled"), None)
    if bsdf is not None:
        bsdf.inputs["Base Color"].default_value = color
        if emission_strength > 0.0:
            bsdf.inputs["Emission Color"].default_value = color
            bsdf.inputs["Emission Strength"].default_value = emission_strength
    atmosphere.apply_haze(mat)
    return mat


def _assign_material_slots(mesh, pole_mat, board_mat, board_face_start):
    mesh.materials.append(pole_mat)
    mesh.materials.append(board_mat)
    # Only the readable side is colored; the back and the rim stay bare metal.
    mesh.polygons.foreach_set("material_index", [1 if index == board_face_start else 0 for index in range(len(mesh.polygons))])


def _post_mesh_data(pole_height):
    hp = _POLE_HALF_WIDTH
    verts = [
        (-hp, -hp, 0.0), (hp, -hp, 0.0), (hp, hp, 0.0), (-hp, hp, 0.0),
        (-hp, -hp, pole_height), (hp, -hp, pole_height), (hp, hp, pole_height), (-hp, hp, pole_height),
    ]
    faces = [(0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7), (0, 3, 2, 1), (4, 5, 6, 7)]
    return verts, faces


def _rect_prism_data(width, depth, height, x_offset=0.0, y_offset=0.0, z0=0.0):
    """(verts, faces) for an axis-aligned box: width along local X, depth
    along local Y, height along local Z, bottom at z0, centered at
    (x_offset, y_offset) in XY. Used for the traffic light's head and lens
    insets, where several differently-sized/positioned boxes need to be
    combined into one mesh (unlike the single-board signs' fixed layout)."""
    hw, hd = width / 2.0, depth / 2.0
    z1 = z0 + height
    verts = [
        (x_offset - hw, y_offset - hd, z0), (x_offset + hw, y_offset - hd, z0),
        (x_offset + hw, y_offset + hd, z0), (x_offset - hw, y_offset + hd, z0),
        (x_offset - hw, y_offset - hd, z1), (x_offset + hw, y_offset - hd, z1),
        (x_offset + hw, y_offset + hd, z1), (x_offset - hw, y_offset + hd, z1),
    ]
    faces = [(0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7), (0, 3, 2, 1), (4, 5, 6, 7)]
    return verts, faces


def _build_post_and_rect_board_mesh(name, pole_height, board_width, board_height, board_thickness):
    """Post + a flat rectangular board, front (readable) face at local
    y = -board_thickness/2 - the -Y-default side per _facing_to_rotation_z's
    convention. Combined into one mesh: material slot 0 = post (polygons
    0-5), slot 1 = board (polygons 6+)."""
    import bpy

    verts_post, faces_post = _post_mesh_data(pole_height)

    bw2, bt2 = board_width / 2.0, board_thickness / 2.0
    z0, z1 = pole_height, pole_height + board_height
    verts_board = [
        (-bw2, -bt2, z0), (bw2, -bt2, z0), (bw2, bt2, z0), (-bw2, bt2, z0),
        (-bw2, -bt2, z1), (bw2, -bt2, z1), (bw2, bt2, z1), (-bw2, bt2, z1),
    ]
    faces_board = [(0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7), (0, 3, 2, 1), (4, 5, 6, 7)]

    verts = verts_post + verts_board
    faces = faces_post + [tuple(i + 8 for i in f) for f in faces_board]

    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    mesh.update(calc_edges=True)
    return mesh


def _build_octagon_post_and_board_mesh(name, pole_height, board_radius, board_thickness, sides=8, inner=0.0):
    """Post + a flat, upright octagonal board (the stop-sign shape), front
    face at local y = -board_thickness/2, same -Y-default convention.
    With `inner`, the last face is a smaller disc in front of the board
    (`inner` = its share of the radius): the field inside a colored ring.
    Returns (mesh, board_center_z)."""
    import bpy

    verts_post, faces_post = _post_mesh_data(pole_height)

    board_center_z = pole_height + board_radius
    bt2 = board_thickness / 2.0
    ring_front, ring_back = [], []
    for i in range(sides):
        angle = -math.pi / 2.0 + i * (2 * math.pi / sides)
        vx = board_radius * math.cos(angle)
        vz = board_center_z + board_radius * math.sin(angle)
        ring_front.append((vx, -bt2, vz))
        ring_back.append((vx, bt2, vz))
    verts_board = ring_front + ring_back
    faces_board = [tuple(range(sides)), tuple(reversed(range(sides, 2 * sides)))]
    for i in range(sides):
        j = (i + 1) % sides
        faces_board.append((i, j, sides + j, sides + i))
    if inner:
        verts_board += [(x * inner, y - 0.004, board_center_z + (z - board_center_z) * inner) for x, y, z in ring_front]
        faces_board.append(tuple(range(2 * sides, 3 * sides)))

    verts = verts_post + verts_board
    faces = faces_post + [tuple(i + 8 for i in f) for f in faces_board]

    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    mesh.update(calc_edges=True)
    return mesh, board_center_z


def _build_sign_text(name, placement: SignPlacement, text, material_key, color,
                      board_center_z, front_offset, size_cap, board_width, min_chars, emission_strength=0.6):
    """A FONT object mounted just proud of a board's front (-Y-default)
    face, offset and rotated to match the board's own world position/yaw -
    mirrors special_buildings.py's _build_sign idiom, generalized to an
    arbitrary yaw instead of a fixed -Y facing."""
    import bpy

    x, y, z = placement.location
    rotation_z = placement.rotation_z
    cos_r, sin_r = math.cos(rotation_z), math.sin(rotation_z)
    local_x, local_y = 0.0, -front_offset
    world_dx = local_x * cos_r - local_y * sin_r
    world_dy = local_x * sin_r + local_y * cos_r

    curve = bpy.data.curves.new(name, type='FONT')
    curve.body = text
    curve.size = min(size_cap, board_width * 0.8 / max(min_chars, len(text)))
    curve.align_x = 'CENTER'
    curve.align_y = 'CENTER'
    curve.extrude = 0.02
    curve.materials.append(_get_or_create_signage_material(material_key, color, emission_strength))

    obj = bpy.data.objects.new(name, curve)
    obj.location = (x + world_dx, y + world_dy, z + board_center_z)
    obj.rotation_euler = (math.pi / 2.0, 0.0, rotation_z)
    obj["procgen_maps_sign_kind"] = material_key
    return obj


def _build_stop_sign(name, placement: SignPlacement):
    import bpy

    mesh, board_center_z = _build_octagon_post_and_board_mesh(
        name, _STOP_SIGN_POLE_HEIGHT, _STOP_SIGN_BOARD_RADIUS, _STOP_SIGN_BOARD_THICKNESS)
    pole_mat = _get_or_create_signage_material("pole", (0.25, 0.25, 0.25, 1.0))
    board_mat = _get_or_create_signage_material("stop_board", (0.75, 0.05, 0.05, 1.0))
    _assign_material_slots(mesh, pole_mat, board_mat, board_face_start=6)

    obj = bpy.data.objects.new(name, mesh)
    obj.location = placement.location
    obj.rotation_euler = (0.0, 0.0, placement.rotation_z)
    obj["procgen_maps_sign_kind"] = "stop"

    text_obj = _build_sign_text(f"{name}_Text", placement, "STOP", "stop_text", (0.95, 0.95, 0.95, 1.0),
                                 board_center_z=board_center_z,
                                 front_offset=_STOP_SIGN_BOARD_THICKNESS / 2.0 + 0.02,
                                 size_cap=0.32, board_width=_STOP_SIGN_BOARD_RADIUS * 1.6, min_chars=4)
    return [obj, text_obj]


def _build_speed_limit_sign(name, placement: SignPlacement):
    import bpy

    mesh, board_center_z = _build_octagon_post_and_board_mesh(
        name, _SPEED_SIGN_POLE_HEIGHT, _SPEED_SIGN_BOARD_WIDTH / 2.0, _SPEED_SIGN_BOARD_THICKNESS, sides=20, inner=0.78)
    pole_mat = _get_or_create_signage_material("pole", (0.25, 0.25, 0.25, 1.0))
    board_mat = _get_or_create_signage_material("speed_limit_board", (0.95, 0.95, 0.95, 1.0))
    _assign_material_slots(mesh, pole_mat, _get_or_create_signage_material("stop_board", (0.75, 0.05, 0.05, 1.0)),
                           board_face_start=6)
    mesh.materials.append(board_mat)
    mesh.polygons[len(mesh.polygons) - 1].material_index = 2      # the white disc inside the red ring

    obj = bpy.data.objects.new(name, mesh)
    obj.location = placement.location
    obj.rotation_euler = (0.0, 0.0, placement.rotation_z)
    obj["procgen_maps_sign_kind"] = "speed_limit"

    text_obj = _build_sign_text(f"{name}_Text", placement, placement.text, "speed_limit_text",
                                 (0.05, 0.05, 0.05, 1.0), board_center_z=board_center_z,
                                 front_offset=_SPEED_SIGN_BOARD_THICKNESS / 2.0 + 0.02,
                                 size_cap=0.34, board_width=_SPEED_SIGN_BOARD_WIDTH * 0.8, min_chars=2)
    return [obj, text_obj]


def _build_street_name_sign(name, placement: SignPlacement):
    import bpy

    mesh = _build_post_and_rect_board_mesh(name, _NAME_SIGN_POLE_HEIGHT, _NAME_SIGN_BOARD_WIDTH,
                                            _NAME_SIGN_BOARD_HEIGHT, _NAME_SIGN_BOARD_THICKNESS)
    pole_mat = _get_or_create_signage_material("pole", (0.25, 0.25, 0.25, 1.0))
    board_mat = _get_or_create_signage_material("street_name_board", (0.05, 0.35, 0.15, 1.0))
    _assign_material_slots(mesh, pole_mat, board_mat, board_face_start=6)

    obj = bpy.data.objects.new(name, mesh)
    obj.location = placement.location
    obj.rotation_euler = (0.0, 0.0, placement.rotation_z)
    obj["procgen_maps_sign_kind"] = "street_name"

    board_center_z = _NAME_SIGN_POLE_HEIGHT + _NAME_SIGN_BOARD_HEIGHT / 2.0
    text_obj = _build_sign_text(f"{name}_Text", placement, placement.text, "street_name_text",
                                 (0.95, 0.95, 0.9, 1.0), board_center_z=board_center_z,
                                 front_offset=_NAME_SIGN_BOARD_THICKNESS / 2.0 + 0.02,
                                 size_cap=0.22, board_width=_NAME_SIGN_BOARD_WIDTH, min_chars=6)
    return [obj, text_obj]


def _build_traffic_light(name, placement: SignPlacement):
    """Post + a dark head box + 3 stacked red/yellow/green lens insets on
    its front (-Y-default) face - decorative only, no simulation, but a
    recognizable traffic light silhouette rather than a plain box."""
    import bpy

    from ...materials.node_builder import drive_by_frame

    verts_post, faces_post = _post_mesh_data(_TRAFFIC_LIGHT_POLE_HEIGHT)
    all_verts = list(verts_post)
    all_faces = list(faces_post)

    def _append(verts, faces):
        offset = len(all_verts)
        all_verts.extend(verts)
        all_faces.extend(tuple(i + offset for i in f) for f in faces)

    head_verts, head_faces = _rect_prism_data(_TRAFFIC_LIGHT_HEAD_WIDTH, _TRAFFIC_LIGHT_HEAD_DEPTH,
                                               _TRAFFIC_LIGHT_HEAD_HEIGHT, z0=_TRAFFIC_LIGHT_POLE_HEIGHT)
    _append(head_verts, head_faces)

    lens_depth_y = -(_TRAFFIC_LIGHT_HEAD_DEPTH / 2.0 + _TRAFFIC_LIGHT_LENS_THICKNESS / 2.0)
    lens_z_centers = [
        _TRAFFIC_LIGHT_POLE_HEIGHT + _TRAFFIC_LIGHT_HEAD_HEIGHT * 0.78,
        _TRAFFIC_LIGHT_POLE_HEIGHT + _TRAFFIC_LIGHT_HEAD_HEIGHT * 0.50,
        _TRAFFIC_LIGHT_POLE_HEIGHT + _TRAFFIC_LIGHT_HEAD_HEIGHT * 0.22,
    ]
    lens_face_starts = []
    for lens_z_center in lens_z_centers:
        lens_face_starts.append(len(all_faces))
        lens_verts, lens_faces = _rect_prism_data(
            _TRAFFIC_LIGHT_LENS_SIZE, _TRAFFIC_LIGHT_LENS_THICKNESS, _TRAFFIC_LIGHT_LENS_SIZE,
            y_offset=lens_depth_y, z0=lens_z_center - _TRAFFIC_LIGHT_LENS_SIZE / 2.0)
        _append(lens_verts, lens_faces)

    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(all_verts, [], all_faces)
    mesh.update(calc_edges=True)

    body_mat = _get_or_create_signage_material("traffic_light_body", (0.08, 0.08, 0.08, 1.0))
    red_mat = _get_or_create_signage_material("traffic_light_red", (0.85, 0.1, 0.05, 1.0), emission_strength=0.02)
    yellow_mat = _get_or_create_signage_material("traffic_light_yellow", (0.9, 0.75, 0.05, 1.0),
                                                  emission_strength=6.0)
    green_mat = _get_or_create_signage_material("traffic_light_green", (0.05, 0.65, 0.15, 1.0),
                                                 emission_strength=0.02)
    # Out of service: the traffic (traffic.py) sorts itself out, the amber light blinks.
    amber = next(n for n in yellow_mat.node_tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled").inputs["Emission Strength"]
    if yellow_mat.node_tree.animation_data is None:
        drive_by_frame(amber, "6.0 if sin(frame * 0.2618) > 0 else 0.0")
    for mat in (body_mat, red_mat, yellow_mat, green_mat):
        mesh.materials.append(mat)

    for index, polygon in enumerate(mesh.polygons):
        if index < lens_face_starts[0]:
            polygon.material_index = 0  # pole + head
        elif index < lens_face_starts[1]:
            polygon.material_index = 1  # red
        elif index < lens_face_starts[2]:
            polygon.material_index = 2  # yellow
        else:
            polygon.material_index = 3  # green

    obj = bpy.data.objects.new(name, mesh)
    obj.location = placement.location
    obj.rotation_euler = (0.0, 0.0, placement.rotation_z)
    obj["procgen_maps_sign_kind"] = "traffic_light"
    return [obj]


_BUILDERS = {
    "stop": _build_stop_sign,
    "speed_limit": _build_speed_limit_sign,
    "street_name": _build_street_name_sign,
    "traffic_light": _build_traffic_light,
}


def build_signage_meshes(placements: List[SignPlacement], collection=None):
    """Build a post+board(+FONT text) object per placement. Returns every
    created object (mesh post/board and its companion FONT text)."""
    created = []
    for index, placement in enumerate(placements):
        name = f"{SIGNAGE_PREFIX}_{index}_{placement.kind}"
        for obj in _BUILDERS[placement.kind](name, placement):
            if collection is not None:
                collection.objects.link(obj)
            created.append(obj)
    return created
