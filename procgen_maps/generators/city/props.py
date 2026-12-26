"""Prop placement: street lamps, benches, trees, parked cars, and signs.

`plan_props` is pure Python: computes placement points along streets and
inside park/commercial blocks, filtered through a `SpatialHashGrid` so
footprints never overlap. `build_props` is the thin bpy build step that
hands each planned prop to `assets.factory.spawn`.
"""
import math
import random
from dataclasses import dataclass
from typing import Dict, List, Tuple

import numpy as np

from ...assets import library
from ...utils import polygon as poly
from ...utils.polygon import BoxIndex
from ...utils.spatial import SpatialHashGrid
from .. import landscape
from .. import terrain as terrain_gen
from .buildings import BuildingPlan
from .layout import Block, street_width
from . import setback, traffic
from .setback import SIDEWALK_WIDTH
from .parks import FOUNTAIN_MIN_AREA, bench_spots
from .streets import StreetGraph, node_fan_radii, sidewalk_trim, street_ribbon

PROPS_COLLECTION_NAME = "ProcgenMaps_Props"

_LAMP_SPACING = 25.0
_TREE_STREET_SPACING = 18.0
_PARK_TREE_DENSITY = 0.035       # trees per square meter of park block area
_CAR_SPACING = 10.0
_SIGN_CHANCE_AT_SHOPFRONT = 0.6
_SIDEWALK_PROP_INSET = 1.0       # meters from the curb to the lamp/tree line (inside the 2 m sidewalk)
_CAR_LANE_INSET = 1.3            # meters from the curb to a parked car's centerline
_END_CLEARANCE = 0.5             # meters past the crossing street's sidewalk before the first lamp/tree
_PARKING_LOT_MARGIN = 0.5        # meters around a parking lot kept free of street props

# City-edge forest: trees in a ring outside the built-up radius, standing
# in clumps (woods) that thin out with distance, so the city doesn't end
# in a hard line on bare ground. The clump mask and the ring limits live
# in generators/landscape.py (the terrain shader reads the same mask for
# the forest floor). Density is candidates per square meter of the ring;
# the mask keeps roughly half of them.
_FOREST_RING_START = landscape.FOREST_START   # x city radius
_FOREST_RING_END = landscape.FOREST_END       # x city radius
_FOREST_DENSITY = 0.013         # candidate trees / sqm of the ring (~1 kept tree per 12 m inside a wood)
_FOREST_MAX_TREES = 8000


@dataclass
class PropPlacement:
    """One placed prop: asset id, world location, heading and instance scale."""
    asset_id: str
    location: Tuple[float, float, float]
    rotation_z: float = 0.0
    scale: float = 1.0


def plan_props(graph: StreetGraph, blocks: List[Block], zone_by_block: Dict[int, str],
                preset, seed=None, terrain_params=None, building_plans: List[BuildingPlan] = None,
                city_radius: float = None, parking_lot_specs=None, river=None, park_specs=None, traffic_loops=()) -> List[PropPlacement]:
    """Compute collision-free placement points for all prop categories.

    If `city_radius` is given, a forest ring is scattered outside it (see
    plan_forest_ring) so the city blends into the landscape.

    If `terrain_params` is given, each prop's z is sampled from the same
    noise field as the terrain mesh/streets/buildings (see
    generators/terrain.py), so props sit on the ground instead of floating
    above or getting buried under sloped terrain.

    Nothing is placed within a prop's own radius of a building
    (`building_plans`) or on a parking lot (`parking_lot_specs`), and no car
    is parked in a lane that is driven on (`traffic_loops`)."""
    rng = random.Random(preset.seed if seed is None else seed)
    grid = SpatialHashGrid(cell_size=5.0)
    placements: List[PropPlacement] = []
    density = max(preset.prop_density, 0.05)
    tree_ids, street_tree_ids = library.tree_asset_ids(), library.street_tree_ids()
    fan_radius_by_node = node_fan_radii(graph, preset)
    roads = setback.Roads(graph, preset)
    lanes = traffic.lane_index(traffic_loops)
    closed = BoxIndex([box for plan in building_plans or [] for box in plan.boxes]
                      + [spec.box.grown(_PARKING_LOT_MARGIN) for spec in parking_lot_specs or []])

    park_by_block = {spec.block_id: spec for spec in (park_specs or [])}
    park_bounds = [(spec, (x0 - 3.0, y0 - 3.0, x1 + 3.0, y1 + 3.0))
                   for spec in park_by_block.values() for x0, y0, x1, y1 in [poly.bounds(spec.polygon)]]

    def try_place(asset_id, x, y, rotation_z=0.0, scale=1.0):
        # The footprint grows with the instance scale (forest trees are up
        # to 1.6x) - checking the unscaled radius let big trees overlap.
        radius = library.get_asset(asset_id).footprint_radius * scale
        if grid.has_collision(x, y, radius):
            return False
        if closed.hits(x, y, radius):
            return False
        # Nothing grows in the river or on its sloped banks; lamps and
        # cars on a bridge are fine (they stand on the deck's sidewalk).
        if river is not None and library.get_asset(asset_id).category not in ("lamp", "car") and \
                river.contains(x, y, river.bank_margin + radius):
            return False
        if library.get_asset(asset_id).category == "car" and traffic.blocks_lane(lanes, x, y):
            return False
        if library.get_asset(asset_id).category != "car" and roads.clearance(x, y) < _CURB_GAP:
            return False                # at a sharp corner one street's sidewalk is the other's asphalt
        grid.insert(asset_id, x, y, radius)
        placements.append(PropPlacement(asset_id, (x, y, 0.0), rotation_z, scale))
        return True

    for ribbon, width, trim_a, trim_b, street in walk_streets(graph, preset, fan_radius_by_node):
        street_class = street.street_class
        # Lamps and trees stand on the sidewalk (streets.py builds one
        # SIDEWALK_WIDTH wide along each curb), clear of the crossing street
        # at each end (street_prop_trims).
        offset = width / 2.0 + _SIDEWALK_PROP_INSET
        usable = ribbon.length - trim_a - trim_b

        def along_points(spacing, half_step_offset):
            if usable <= 0.0:
                return []   # a stub entirely inside its two crossings' clearance
            n = max(1, int(usable / (spacing / density)))
            if half_step_offset:
                return [trim_a + usable * (i + 0.5) / n for i in range(n)]
            return [trim_a + usable * i / n for i in range(n + 1)]

        def heading(along):
            dx, dy = ribbon.direction(along)
            return math.atan2(dy, dx)

        for along in along_points(_LAMP_SPACING, half_step_offset=False):
            try_place("street_lamp", *ribbon.point(along, offset), rotation_z=heading(along))

        for along in along_points(_TREE_STREET_SPACING, half_step_offset=True):
            x, y = ribbon.point(along, -offset)
            if any(x0 < x < x1 and y0 < y < y1 and park.on_paving(x, y, 0.3) for park, (x0, y0, x1, y1) in park_bounds):
                continue                       # an entrance to a park
            try_place(rng.choice(street_tree_ids), x, y, rotation_z=rng.uniform(0, math.tau), scale=rng.uniform(0.85, 1.15))

        if preset.cars_enabled and street_class == "local" and usable >= _CAR_SPACING:
            # Parked *on* the road, in the kerbside lane, and like the lamps
            # only along the trimmed range so no car sits on the zebra crossing.
            car_offset = width / 2.0 - _CAR_LANE_INSET
            n_cars = int(usable / _CAR_SPACING)
            for i in range(n_cars):
                if rng.random() > density:
                    continue
                along = trim_a + usable * (i + 0.5) / max(n_cars, 1)
                try_place(rng.choice(library.parked_car_ids()), *ribbon.point(along, car_offset), rotation_z=heading(along))

    for block in blocks:
        park = park_by_block.get(block.id)
        if park is None:
            continue
        cx, cy = park.center
        if park.paved_center or (park.kind == "plaza" and block.area >= FOUNTAIN_MIN_AREA):
            try_place("fountain", cx, cy)
        # A plaza is paved: a few trees along its rim only; a park keeps its trees off the paths.
        n_trees = max(1, int(block.area * _PARK_TREE_DENSITY * density))
        if park.kind == "plaza":
            n_trees = max(1, n_trees // 4)
            rim = poly.inset(park.polygon, [1.6] * len(park.polygon))
            outline = poly.Path(rim + rim[:1]) if rim else None
        x0, y0, x1, y1 = poly.bounds(park.polygon)
        placed_trees = 0
        for _ in range(n_trees * 4):   # retries: paths, benches and the outline reject a share of candidates
            if placed_trees >= n_trees:
                break
            if park.kind == "plaza":
                if outline is None:
                    break
                x, y = outline.at(rng.uniform(0.0, outline.length))[:2]
            else:
                x, y = rng.uniform(x0, x1), rng.uniform(y0, y1)
                if not park.inside(x, y, 1.2) or park.on_paving(x, y, 1.2):
                    continue
            if try_place(rng.choice(tree_ids), x, y, rotation_z=rng.uniform(0, math.tau), scale=rng.uniform(0.85, 1.15)):
                placed_trees += 1

        for x, y, rotation_z in bench_spots(park, rng, max(2, int(block.area ** 0.5 / 15.0 * density) * 2)):
            try_place("bench", x, y, rotation_z=rotation_z)
        for x, y in _park_lamps(park):         # parks are lit at night, too
            try_place("street_lamp", x, y)

    if city_radius is not None and city_radius > 0.0:
        # Street lines run out to (and a little past) the city circle, so
        # the inner forest ring overlaps their last segments - keep those
        # trees off the asphalt and sidewalk too.
        rim = city_radius * _FOREST_RING_START - 2.0 * (preset.street_width_arterial + SIDEWALK_WIDTH)
        rim_roads = [road for road in roads.segments
                     if max(math.hypot(road[0], road[1]), math.hypot(road[2], road[3])) >= rim]
        rim_parks = [spec for spec in park_by_block.values() if max(math.hypot(*p) for p in spec.polygon) >= rim]
        landscape_seed = preset.seed if seed is None else seed
        world_half = terrain_params.world_size / 2.0 if terrain_params is not None else city_radius * 2.1
        # Hedgerow trees on the field borders, then the woods; both from
        # generators/landscape.py, which also paints the ground under them.
        wild = landscape.hedgerow_points(city_radius, world_half, landscape_seed, rng)
        wild += plan_forest_ring(city_radius, rng, seed=landscape_seed)
        clearance = setback.points_road_clearance([point[:2] for point in wild], rim_roads)
        for (x, y, scale, rotation_z), clear in zip(wild, clearance.tolist()):
            if clear < SIDEWALK_WIDTH + 1.0:
                continue
            # The ring starts just outside the city circle, which the
            # outermost blocks can still reach: no wild trees on a rim
            # park's paths or plaza.
            if any(spec.inside(x, y, -1.0) for spec in rim_parks):
                continue
            try_place(rng.choice(tree_ids), x, y, rotation_z=rotation_z, scale=scale)

    if terrain_params is not None and placements:
        # All heights in one go: sampling the noise point by point took longer than everything above.
        x, y = np.array([placement.location[:2] for placement in placements]).T
        for placement, z in zip(placements, terrain_gen.sample_world_height(x, y, terrain_params).tolist()):
            placement.location = (*placement.location[:2], z)
    return placements


_CURB_GAP = 0.3            # meters between a prop's middle and any asphalt


def _park_lamps(park):
    """Beside the entrance of every path; around the rim of a plaza."""
    if park.kind == "plaza":
        rim = poly.inset(park.polygon, [0.8] * len(park.polygon))
        outline = poly.Path(rim + rim[:1]) if rim else None
        count = max(2, int(outline.length / 24.0)) if outline else 0
        return [outline.at(outline.length * k / count)[:2] for k in range(count)]
    lamps = []
    for points in park.paths:
        path = poly.Path(points)
        for along in ([1.6] if points[0] != points[-1] else [path.length * k / 4.0 for k in range(4)]):
            x, y, dx, dy = path.at(along)
            lamps.append((x - dy * 1.7, y + dx * 1.7))
    return lamps


def walk_streets(graph: StreetGraph, preset, fan_radii=None, country=False):
    """(ribbon, asphalt width, first and last meters to keep clear, street)
    for every street that has sidewalks (with `country`: for every one)."""
    fan_radii = node_fan_radii(graph, preset) if fan_radii is None else fan_radii
    for street in graph.streets:
        if street.street_class == "country" and not country:
            continue
        trims = street_prop_trims(graph, street.nodes[0], street.nodes[-1], fan_radii)
        yield street_ribbon(graph, street, fan_radii), street_width(preset, street.street_class), *trims, street


def street_prop_trims(graph: StreetGraph, a: int, b: int, fan_radius_by_node: Dict[int, float]) -> Tuple[float, float]:
    """(trim at node a, trim at node b): how far along an edge the first
    sidewalk prop may stand from each end node - the crossing street's
    half width plus its sidewalk (streets.sidewalk_trim) plus a small
    clearance - or 0 at a dead end. Pure Python, unit-tested."""
    trims = []
    for node in (a, b):
        trim = sidewalk_trim(graph.node_degree.get(node, 0), fan_radius_by_node.get(node, 0.0))
        trims.append(trim + _END_CLEARANCE if trim > 0.0 else 0.0)
    return trims[0], trims[1]


def plan_forest_ring(city_radius: float, rng: random.Random, seed: int = 0) -> List[Tuple[float, float, float, float]]:
    """(x, y, scale, rotation_z) candidates for the city-edge forest: points
    uniformly distributed over the ring [_FOREST_RING_START, _FOREST_RING_END]
    x radius, each kept with the probability landscape.forest_density
    gives - the ring's thinning falloff times the clump mask, so the
    trees stand in woods with open fields between and the forest thins
    out instead of ending in another hard edge. Larger trees (up to 1.8x)
    than the manicured street trees. Pure Python; callers push the result
    through the collision grid."""
    inner = city_radius * _FOREST_RING_START
    outer = city_radius * _FOREST_RING_END
    ring_area = math.pi * (outer * outer - inner * inner)
    count = min(_FOREST_MAX_TREES, int(ring_area * _FOREST_DENSITY))
    candidates = []
    for _ in range(count):
        # Uniform in area: r = sqrt(u * (R^2 - r0^2) + r0^2).
        r = math.sqrt(rng.random() * (outer * outer - inner * inner) + inner * inner)
        angle = rng.uniform(0.0, math.tau)
        x, y = r * math.cos(angle), r * math.sin(angle)
        if rng.random() > landscape.forest_density(x, y, city_radius, seed):
            continue
        candidates.append((x, y, rng.uniform(1.1, 1.8), rng.uniform(0.0, math.tau)))
    return candidates


def build_props(placements: List[PropPlacement], collection=None, instancing=False, lod_distance=None):
    """Build every planned prop and return the created objects: one Empty
    each via assets.factory.spawn or, with `instancing`, a single
    Geometry Nodes object for all trees, cars and benches (assets/scatter.py)."""
    from ...assets import factory, scatter

    created = []
    if instancing:
        instanced, placements = scatter.split_placements(placements)
        options = {} if lod_distance is None else {"lod_distance": lod_distance}
        created.extend(scatter.build_prop_scatter(instanced, collection=collection, **options))
    else:
        scatter.purge_unused()
    for placement in placements:
        empty = factory.spawn(placement.asset_id, placement.location, rotation_z=placement.rotation_z,
                               scale=placement.scale, collection=collection)
        created.append(empty)
    return created
