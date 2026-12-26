"""Pure-Python tests for noise, math helpers, terrain, city and dungeon generators."""
import math
import random

import numpy as np
import pytest

from procgen_maps.assets.library import ASSET_DEFS, parked_car_ids
from procgen_maps.config.presets import PRESETS
from procgen_maps.generators.city import facade, lots
from procgen_maps.generators.city.buildings import detail_rng, lot_width, plan_buildings
from procgen_maps.generators.city.layout import Block, generate_layout
from procgen_maps.generators.city.parking import ParkingLotSpec, plan_parking_lines, plan_parking_stalls
from procgen_maps.generators.city.props import plan_forest_ring, plan_props
from procgen_maps.generators.city.setback import (SIDEWALK_WIDTH, Roads, rect_segment_distance, road_clearance,
                                                  roads_from_graph)
from procgen_maps.generators.city import signage
from procgen_maps.generators.city.signage import plan_signage
from procgen_maps.generators.city.special_buildings import (
    SPECIAL_BUILDING_SPECS,
    plan_special_buildings,
)
from procgen_maps.generators.city.streets import StreetGraph, build_street_graph, node_fan_radii, sidewalk_trim
from procgen_maps.generators.city.zones import classify_zones
from procgen_maps.generators.dungeon import (
    Corridor,
    DungeonParams,
    Room,
    _find_doorways,
    _wall_segments_with_gaps,
    generate_dungeon,
    plan_room_features,
)
from procgen_maps.generators.terrain import TerrainParams, generate_heightmap, sample_world_height
from procgen_maps.utils import polygon as poly
from procgen_maps.utils.math_helpers import clamp, lerp, remap, smoothstep
from procgen_maps.utils.noise import fbm, fbm_heightmap, value_noise_2d
from procgen_maps.utils.polygon import Box
from procgen_maps.utils.spatial import SpatialHashGrid

_KNOWN_ZONES = {"residential", "commercial", "industrial", "park"}
_DUNGEON_SEEDS = (0, 1, 42)


def test_spatial_hash_grid_detects_collision_with_large_registered_item():
    # Regression test: a query point can sit many grid cells away from a
    # large item's own center cell yet still be inside its radius (e.g.
    # registering a whole building footprint as a large bounding circle
    # alongside small props) - the search span has to grow with the
    # largest radius ever inserted, not just the query's own radius.
    grid = SpatialHashGrid(cell_size=5.0)
    grid.insert("building", 0.0, 0.0, radius=20.0)
    assert grid.has_collision(18.0, 0.0, radius=0.5)
    assert not grid.has_collision(100.0, 0.0, radius=0.5)


def test_spatial_hash_grid_no_collision_when_far_apart():
    grid = SpatialHashGrid(cell_size=5.0)
    grid.insert("a", 0.0, 0.0, radius=1.0)
    assert not grid.has_collision(10.0, 10.0, radius=1.0)
    assert grid.has_collision(1.5, 0.0, radius=1.0)


def test_fbm_same_seed_is_deterministic():
    coords = np.linspace(-10.0, 10.0, 40)
    xs, ys = np.meshgrid(coords, coords)
    a = fbm(xs, ys, seed=5)
    b = fbm(xs, ys, seed=5)
    assert np.array_equal(a, b)


def test_fbm_different_seed_differs():
    coords = np.linspace(-10.0, 10.0, 40)
    xs, ys = np.meshgrid(coords, coords)
    a = fbm(xs, ys, seed=5)
    b = fbm(xs, ys, seed=6)
    assert not np.array_equal(a, b)


def test_fbm_stays_in_unit_range():
    coords = np.linspace(-50.0, 50.0, 64)
    xs, ys = np.meshgrid(coords, coords)
    values = fbm(xs, ys, seed=3)
    assert np.all(values >= 0.0)
    assert np.all(values <= 1.0)


def test_fbm_heightmap_shape_and_range():
    heightmap = fbm_heightmap(48, 300.0, seed=1)
    assert heightmap.shape == (48, 48)
    assert np.all(heightmap >= 0.0)
    assert np.all(heightmap <= 1.0)


def test_fbm_heightmap_determinism_and_seed_sensitivity():
    a = fbm_heightmap(32, 200.0, seed=9)
    b = fbm_heightmap(32, 200.0, seed=9)
    c = fbm_heightmap(32, 200.0, seed=10)
    assert np.array_equal(a, b)
    assert not np.array_equal(a, c)


def test_fbm_scalar_fast_path_is_bit_identical_to_array_path():
    # The scalar fast path (pure Python ints/floats) must agree exactly with
    # the numpy path (wrapping int64 hash) - every street vertex, prop and
    # building samples terrain height through the scalar path while the
    # terrain mesh itself comes from the array path, so even a 1-ulp
    # disagreement would let geometry drift off the visible ground.
    rng = np.random.default_rng(3)
    points = rng.uniform(-900.0, 900.0, size=(400, 2))
    for scale, octaves, seed in ((160.0, 4, 0), (120.0, 5, 42), (37.5, 3, 7)):
        scalar = [fbm(float(x), float(y), scale=scale, octaves=octaves, seed=seed) for x, y in points]
        array = fbm(points[:, 0], points[:, 1], scale=scale, octaves=octaves, seed=seed)
        assert isinstance(scalar[0], float)
        assert scalar == list(array)   # exact, not approx
    assert fbm(3, 4, scale=50.0, seed=1) == fbm(3.0, 4.0, scale=50.0, seed=1)


def test_value_noise_2d_deterministic_and_bounded():
    a = value_noise_2d(3.7, -2.1, seed=4)
    b = value_noise_2d(3.7, -2.1, seed=4)
    c = value_noise_2d(3.7, -2.1, seed=5)
    assert a == b
    assert a != c
    assert 0.0 <= a <= 1.0


def test_lerp():
    assert lerp(0.0, 10.0, 0.5) == 5.0
    assert lerp(2.0, 4.0, 0.0) == 2.0
    assert lerp(2.0, 4.0, 1.0) == 4.0


def test_clamp():
    assert clamp(5, 0, 10) == 5
    assert clamp(-5, 0, 10) == 0
    assert clamp(15, 0, 10) == 10


def test_remap():
    assert remap(5.0, 0.0, 10.0, 0.0, 100.0) == 50.0
    assert remap(0.0, 0.0, 10.0, -1.0, 1.0) == -1.0
    assert remap(3.0, 5.0, 5.0, 0.0, 1.0) == 0.0


def test_smoothstep():
    assert smoothstep(0.0, 1.0, 0.5) == 0.5
    assert smoothstep(0.0, 1.0, -1.0) == 0.0
    assert smoothstep(0.0, 1.0, 2.0) == 1.0
    assert smoothstep(5.0, 5.0, 3.0) == 0.0
    assert smoothstep(5.0, 5.0, 7.0) == 1.0


def test_heightmap_matches_sample_world_height():
    params = TerrainParams(resolution=33, world_size=200.0, seed=5)
    heights = generate_heightmap(params)
    half = params.world_size / 2.0
    coords = np.linspace(-half, half, params.resolution)

    for row, col in ((0, 0), (16, 16), (32, 0), (10, 27)):
        x, y = coords[col], coords[row]
        expected = heights[row][col]
        actual = sample_world_height(x, y, params)
        assert actual == pytest.approx(expected, abs=1e-6)


@pytest.mark.parametrize("preset_key", sorted(PRESETS))
def test_preset_pipeline(preset_key):
    preset = PRESETS[preset_key]

    layout = generate_layout(preset)
    assert len(layout.blocks) >= 1

    for i, block_a in enumerate(layout.blocks):
        assert poly.area(block_a.polygon) > 0.0, "corners run counter-clockwise"
        for block_b in layout.blocks[i + 1:]:
            assert not any(poly.edge_distance(block_a.polygon, x, y) > 0.05 for x, y in block_b.polygon), \
                f"blocks {block_a.id} and {block_b.id} overlap"

    graph = build_street_graph(layout.streets)
    assert len(graph.nodes) > 0
    assert len(graph.edges) > 0
    for a, b, street_class in graph.edges:
        assert 0 <= a < len(graph.nodes)
        assert 0 <= b < len(graph.nodes)
        assert street_class in ("arterial", "local")

    zone_by_block = classify_zones(layout.blocks, preset)
    assert set(zone_by_block) == {block.id for block in layout.blocks}
    assert all(zone in _KNOWN_ZONES for zone in zone_by_block.values())

    special = plan_special_buildings(layout.blocks, zone_by_block, preset)
    assert all(zone_by_block[plan.block_id] != "park" for plan in special.plans)
    city_lots = _lots(layout, zone_by_block, preset, special)
    plans = plan_buildings(city_lots, zone_by_block, preset)
    assert plans and all(zone_by_block[plan.block_id] != "park" for plan in plans)

    placements = plan_props(graph, layout.blocks, zone_by_block, preset, building_plans=plans + special.plans)
    signs = plan_signage(graph, preset, building_plans=plans + special.plans, prop_placements=placements)
    assert all(sign.kind in {"stop", "speed_limit", "street_name", "traffic_light"} for sign in signs)
    assert all(placement.asset_id in ASSET_DEFS for placement in placements)
    for plan in plans + special.plans:
        for placement in placements:
            assert plan.distance(*placement.location[:2]) > 0.0, f"{placement.asset_id} stands inside a building"
        for sign in signs:
            assert plan.distance(*sign.location[:2]) >= signage._SIGN_FOOTPRINT_RADIUS[sign.kind] - 1e-6
    for sign in signs:
        sx, sy, _ = sign.location
        sign_radius = signage._SIGN_FOOTPRINT_RADIUS[sign.kind]
        for placement in placements:
            px, py, _ = placement.location
            prop_radius = ASSET_DEFS[placement.asset_id].footprint_radius
            assert math.hypot(sx - px, sy - py) >= sign_radius + prop_radius, (
                f"{sign.kind} sign at ({sx}, {sy}) overlaps prop {placement.asset_id} at ({px}, {py})")


def _lots(layout, zone_by_block, preset, special):
    """The city's lots, divided like generators.city.plan_city does it."""
    return lots.divide_blocks([block for block in layout.blocks if zone_by_block[block.id] != "park"],
                              lambda block: lot_width(preset, zone_by_block[block.id]), random.Random(1), pieces=special.rest)


def _make_street_graph(nodes, edges):
    degree = {}
    for a, b, _street_class in edges:
        degree[a] = degree.get(a, 0) + 1
        degree[b] = degree.get(b, 0) + 1
    return StreetGraph(nodes=nodes, edges=edges, node_degree=degree)


def test_facing_to_rotation_z_matches_base_case_and_quadrants():
    # Base case: rotation_z=0 must reproduce special_buildings.py's own
    # fixed (-Y-facing) rotation exactly, since every sign builder in this
    # module relies on that being the zero point.
    assert signage._facing_to_rotation_z(0.0, -1.0) == pytest.approx(0.0)
    assert signage._facing_to_rotation_z(1.0, 0.0) == pytest.approx(math.pi / 2)
    assert signage._facing_to_rotation_z(0.0, 1.0) == pytest.approx(math.pi)
    assert signage._facing_to_rotation_z(-1.0, 0.0) == pytest.approx(-math.pi / 2)


def test_plan_signage_stop_signs_only_on_local_approaches_at_mixed_intersection():
    preset = PRESETS["KLEINSTADT"]
    nodes = [(0.0, 0.0), (30.0, 0.0), (-30.0, 0.0), (0.0, 30.0), (0.0, -30.0)]
    edges = [(0, 1, "arterial"), (0, 2, "arterial"), (0, 3, "local"), (0, 4, "local")]
    graph = _make_street_graph(nodes, edges)

    placements = plan_signage(graph, preset, seed=1)
    stop_signs = [p for p in placements if p.kind == "stop"]

    # Both arterial edges are the through-route regardless (they're exactly
    # opposite each other), so both local approaches still stop.
    assert len(stop_signs) == 2
    # The local arms run along the Y axis (x=0) - a stop sign belongs near
    # that axis, not out along the arterial (X-axis) through-route.
    for sign in stop_signs:
        x, _y, _z = sign.location
        assert abs(x) < 5.0


def test_plan_signage_all_local_intersection_exempts_the_through_route():
    # The east-west arms (to (30,0)/(-30,0)) are exactly opposite each
    # other and are found first (see _find_through_pair's tie-breaking),
    # so they're treated as the priority through route and don't stop -
    # only the north-south arms do. This is the "too many stop signs"
    # fix: a real 4-way all-local intersection now reads as a 2-way stop,
    # not an all-way stop.
    preset = PRESETS["KLEINSTADT"]
    nodes = [(0.0, 0.0), (30.0, 0.0), (-30.0, 0.0), (0.0, 30.0), (0.0, -30.0)]
    edges = [(0, 1, "local"), (0, 2, "local"), (0, 3, "local"), (0, 4, "local")]
    graph = _make_street_graph(nodes, edges)

    placements = plan_signage(graph, preset, seed=1)
    stop_signs = [p for p in placements if p.kind == "stop"]
    assert len(stop_signs) == 2
    for sign in stop_signs:
        x, _y, _z = sign.location
        assert abs(x) < 5.0  # only the north-south (x=0) arms stop


def test_plan_signage_all_arterial_intersection_gets_traffic_light_not_stop_signs():
    preset = PRESETS["KLEINSTADT"]
    nodes = [(0.0, 0.0), (30.0, 0.0), (-30.0, 0.0), (0.0, 30.0), (0.0, -30.0)]
    edges = [(0, 1, "arterial"), (0, 2, "arterial"), (0, 3, "arterial"), (0, 4, "arterial")]
    graph = _make_street_graph(nodes, edges)

    placements = plan_signage(graph, preset, seed=1)
    assert all(p.kind != "stop" for p in placements)
    assert sum(1 for p in placements if p.kind == "traffic_light") == 1


def test_through_pair_picks_the_most_opposite_streets():
    assert signage.through_pair([(1.0, 0.0), (0.0, 1.0), (-0.99, 0.14), (-0.8, -0.6)]) == (0, 2)
    # Three streets all within 90 degrees of each other: no priority route.
    assert signage.through_pair([(1.0, 0.1), (1.0, -0.1), (0.7, 0.7)]) == ()


def test_plan_signage_stop_sign_stands_beside_its_own_street():
    preset = PRESETS["KLEINSTADT"]
    for reach in (12.0, 20.0, 45.0):
        nodes = [(0.0, 0.0), (30.0, 0.0), (-30.0, 0.0), (0.0, reach), (0.0, -reach)]
        edges = [(0, 1, "arterial"), (0, 2, "arterial"), (0, 3, "local"), (0, 4, "local")]
        stop_signs = [p for p in plan_signage(_make_street_graph(nodes, edges), preset, seed=1) if p.kind == "stop"]
        assert len(stop_signs) == 2
        for sign in stop_signs:
            x, y, _z = sign.location
            assert preset.street_width_arterial / 2.0 < abs(y) < reach
            assert preset.street_width_local / 2.0 < abs(x) < preset.street_width_local / 2.0 + SIDEWALK_WIDTH


def test_plan_signage_no_stop_sign_at_degree_two_node():
    preset = PRESETS["KLEINSTADT"]
    nodes = [(0.0, 0.0), (30.0, 0.0), (-30.0, 0.0)]
    edges = [(0, 1, "local"), (0, 2, "local")]
    graph = _make_street_graph(nodes, edges)

    placements = plan_signage(graph, preset, seed=1)
    assert all(p.kind != "stop" for p in placements)


def test_plan_signage_speed_limit_skips_short_edges():
    preset = PRESETS["KLEINSTADT"]
    nodes = [(0.0, 0.0), (5.0, 0.0)]  # shorter than _SPEED_SIGN_MIN_EDGE_LENGTH (15.0)
    edges = [(0, 1, "local")]
    graph = _make_street_graph(nodes, edges)

    placements = plan_signage(graph, preset, seed=1)
    assert all(p.kind != "speed_limit" for p in placements)


@pytest.mark.parametrize("preset_key", sorted(PRESETS))
def test_plan_signage_speed_limit_text_matches_known_values(preset_key):
    preset = PRESETS[preset_key]
    layout = generate_layout(preset)
    graph = build_street_graph(layout.streets)

    placements = plan_signage(graph, preset)
    speed_signs = [p for p in placements if p.kind == "speed_limit"]
    assert speed_signs
    assert all(p.text in {"30", "50"} for p in speed_signs)


@pytest.mark.parametrize("preset_key", sorted(PRESETS))
def test_plan_signage_street_names_use_word_bank_only(preset_key):
    preset = PRESETS[preset_key]
    layout = generate_layout(preset)
    graph = build_street_graph(layout.streets)

    placements = plan_signage(graph, preset)
    name_signs = [p for p in placements if p.kind == "street_name"]
    assert name_signs
    for sign in name_signs:
        word, suffix = sign.text.split(" ", 1)
        assert word in signage._STREET_NAME_WORDS
        assert suffix in signage._STREET_NAME_SUFFIXES


def test_plan_signage_is_deterministic_for_a_given_seed():
    preset = PRESETS["KLEINSTADT"]
    layout = generate_layout(preset)
    graph = build_street_graph(layout.streets)

    def _key(placements):
        return [(p.kind, p.location, p.rotation_z, p.text) for p in placements]

    placements_a = plan_signage(graph, preset, seed=7)
    placements_b = plan_signage(graph, preset, seed=7)
    assert _key(placements_a) == _key(placements_b)


def test_plan_signage_street_names_differ_for_different_seeds():
    preset = PRESETS["KLEINSTADT"]
    layout = generate_layout(preset)
    graph = build_street_graph(layout.streets)

    names_a = [p.text for p in plan_signage(graph, preset, seed=7) if p.kind == "street_name"]
    names_b = [p.text for p in plan_signage(graph, preset, seed=8) if p.kind == "street_name"]
    assert names_a != names_b


@pytest.mark.parametrize("preset_key", sorted(PRESETS))
def test_special_buildings_take_one_lot_each_and_leave_the_rest_of_the_block(preset_key):
    preset = PRESETS[preset_key]
    layout = generate_layout(preset)
    zone_by_block = classify_zones(layout.blocks, preset)
    special = plan_special_buildings(layout.blocks, zone_by_block, preset)
    blocks = {block.id: block for block in layout.blocks}

    assert set(special.rest) == {plan.block_id for plan in special.plans}
    assert len(special.rest) == len(special.plans) == len(special.lots), "at most one per block"
    for plan, lot in zip(special.plans, special.lots):
        assert zone_by_block[plan.block_id] != "park"
        assert all(poly.edge_distance(lot.polygon, *corner) > -0.05 for box in plan.boxes for corner in box.corners)
        taken = lot.area + sum(abs(poly.area(piece)) for piece in special.rest[plan.block_id])
        assert taken == pytest.approx(blocks[plan.block_id].area, rel=0.03)
    assert {plan.facade.key for plan in special.plans} >= {"church", "town_hall", "supermarket"}

    regular = plan_buildings(_lots(layout, zone_by_block, preset, special), zone_by_block, preset)
    assert not any(a.overlaps(b, 0.02) for plan in special.plans for a in plan.boxes for other in regular for b in other.boxes)


def test_plan_special_buildings_supermarket_count_scales_with_city_size():
    for preset_key in ("METROPOLE", "DORF"):
        preset = PRESETS[preset_key]
        layout = generate_layout(preset)
        plans = plan_special_buildings(layout.blocks, classify_zones(layout.blocks, preset), preset).plans
        assert sum(plan.facade.key == "supermarket" for plan in plans) == 1 + len(layout.blocks) // 45


def test_plan_special_buildings_skips_types_below_min_blocks_required():
    preset = PRESETS["DORF"]
    tiny_blocks = [Block.rectangle(i, (float(i) * 5.0, 0.0), (2.0, 2.0)) for i in range(3)]
    zone_by_block = {block.id: "commercial" for block in tiny_blocks}

    # Every spec's min_blocks_required (smallest is 6) exceeds this 3-block
    # city, so nothing should be placed at all.
    special = plan_special_buildings(tiny_blocks, zone_by_block, preset)

    assert special.plans == [] and special.rest == {}


def test_plan_special_buildings_is_deterministic_for_a_given_seed():
    preset = PRESETS["KLEINSTADT"]
    layout = generate_layout(preset)
    zone_by_block = classify_zones(layout.blocks, preset)

    a = plan_special_buildings(layout.blocks, zone_by_block, preset, seed=7)
    b = plan_special_buildings(layout.blocks, zone_by_block, preset, seed=7)
    assert repr(a) == repr(b)
    assert repr(a) != repr(plan_special_buildings(layout.blocks, zone_by_block, preset, seed=8))


def test_special_building_specs_have_unique_material_indices():
    indices = [spec.facade.material_index for spec in SPECIAL_BUILDING_SPECS]
    assert len(indices) == len(set(indices))
    assert all(index >= 12 for index in indices)


def test_generate_dungeon_produces_rooms():
    for seed in _DUNGEON_SEEDS:
        layout = generate_dungeon(DungeonParams(seed=seed))
        assert len(layout.rooms) >= 1


def test_generate_dungeon_corridor_endpoints_are_finite():
    for seed in _DUNGEON_SEEDS:
        layout = generate_dungeon(DungeonParams(seed=seed))
        for corridor in layout.corridors:
            assert math.isfinite(corridor.start[0])
            assert math.isfinite(corridor.start[1])
            assert math.isfinite(corridor.end[0])
            assert math.isfinite(corridor.end[1])


def test_generate_dungeon_is_deterministic():
    layout_a = generate_dungeon(DungeonParams(seed=3))
    layout_b = generate_dungeon(DungeonParams(seed=3))
    assert len(layout_a.rooms) == len(layout_b.rooms)


def test_plan_room_features_pillars_only_in_large_rooms_and_clear_of_walls():
    small = Room(0, 0.0, 0.0, 8.0, 6.0)
    assert plan_room_features(small, "normal") == []
    hall = Room(1, 10.0, 20.0, 18.0, 12.0)
    features = plan_room_features(hall, "normal")
    pillars = [f for f in features if f[0] == "pillar"]
    assert len(pillars) >= 4 and all(f[0] == "pillar" for f in features)
    for _kind, x, y, size in pillars:
        assert hall.x + 1.5 <= x <= hall.x + hall.width - 1.5
        assert hall.y + 1.5 <= y <= hall.y + hall.height - 1.5
        assert size == pytest.approx(0.6)
    assert plan_room_features(hall, "normal") == features   # deterministic


def test_plan_room_features_boss_room_gets_a_clear_dais():
    boss = Room(2, 0.0, 0.0, 16.0, 14.0)
    features = plan_room_features(boss, "boss")
    dais = [f for f in features if f[0] == "dais"]
    assert len(dais) == 1
    _kind, dx, dy, dsize = dais[0]
    assert (dx, dy) == boss.center
    assert dsize == pytest.approx(14.0 * 0.3)
    for kind, x, y, size in features:
        if kind == "pillar":
            assert not (abs(x - dx) < dsize / 2 + 0.6 and abs(y - dy) < dsize / 2 + 0.6)
    assert plan_room_features(boss, "start") == [f for f in plan_room_features(boss, "normal")]


def test_find_doorways_detects_wall_and_position_for_each_direction():
    room = Room(id=0, x=0.0, y=0.0, width=10.0, height=8.0)  # center = (5, 4)
    corridors = [
        Corridor(id=0, start=(5.0, 4.0), end=(20.0, 4.0), width=1.6),   # exits east
        Corridor(id=1, start=(-20.0, 4.0), end=(5.0, 4.0), width=1.6),  # exits west (touches at .end)
        Corridor(id=2, start=(5.0, 4.0), end=(5.0, 30.0), width=1.6),   # exits north
        Corridor(id=3, start=(5.0, -30.0), end=(5.0, 4.0), width=1.6),  # exits south (touches at .end)
    ]
    doorways = _find_doorways(room, corridors)
    walls_and_positions = {(wall, position) for wall, position, _half_width in doorways}
    assert walls_and_positions == {("east", 4.0), ("west", 4.0), ("north", 5.0), ("south", 5.0)}
    for _wall, _position, half_width in doorways:
        assert half_width > 1.6 / 2.0  # wider than the bare corridor, for a clean gap


def test_find_doorways_ignores_corridors_not_touching_the_room():
    room = Room(id=0, x=0.0, y=0.0, width=10.0, height=8.0)
    unrelated = Corridor(id=0, start=(100.0, 100.0), end=(120.0, 100.0), width=1.6)
    assert _find_doorways(room, [unrelated]) == []


def test_wall_segments_with_gaps_returns_full_span_when_no_gaps():
    assert _wall_segments_with_gaps(0.0, 10.0, []) == [(0.0, 10.0)]


def test_wall_segments_with_gaps_cuts_a_hole_in_the_middle():
    segments = _wall_segments_with_gaps(0.0, 10.0, [(5.0, 1.0)])
    assert segments == [(0.0, 4.0), (6.0, 10.0)]


def test_wall_segments_with_gaps_merges_overlapping_gaps():
    segments = _wall_segments_with_gaps(0.0, 10.0, [(3.0, 2.0), (4.0, 2.0)])
    assert segments == [(0.0, 1.0), (6.0, 10.0)]


def test_wall_segments_with_gaps_clips_gaps_to_the_wall_span():
    segments = _wall_segments_with_gaps(0.0, 10.0, [(0.0, 1.0)])
    assert segments == [(1.0, 10.0)]


def test_plan_parking_stalls_stay_within_lot_bounds_and_face_perpendicular():
    spec = ParkingLotSpec(block_id=0, cx=0.0, cy=0.0, half_width=15.0, half_depth=3.0)
    stalls = plan_parking_stalls(spec)

    assert stalls
    for stall in stalls:
        assert -15.0 <= stall.x <= 15.0
        assert -3.0 <= stall.y <= 3.0
        assert stall.rotation_z == pytest.approx(math.pi / 2.0)


def test_plan_parking_stalls_uses_two_rows_for_a_deep_lot():
    shallow = ParkingLotSpec(block_id=0, cx=0.0, cy=0.0, half_width=15.0, half_depth=3.0)
    deep = ParkingLotSpec(block_id=0, cx=0.0, cy=0.0, half_width=15.0, half_depth=8.0)

    shallow_rows = {round(s.y, 3) for s in plan_parking_stalls(shallow)}
    deep_rows = {round(s.y, 3) for s in plan_parking_stalls(deep)}

    assert len(shallow_rows) == 1
    assert len(deep_rows) == 2


def test_plan_parking_lines_has_one_more_line_than_stalls_per_row():
    spec = ParkingLotSpec(block_id=0, cx=0.0, cy=0.0, half_width=15.0, half_depth=3.0)
    stalls = plan_parking_stalls(spec)
    lines = plan_parking_lines(spec)

    assert len(lines) == len(stalls) + 1


def test_a_turned_parking_lot_turns_its_stalls_and_lines():
    spec = ParkingLotSpec(0, 40.0, -10.0, 15.0, 8.0, angle=0.7)
    for stall in plan_parking_stalls(spec):
        assert spec.box.distance(stall.x, stall.y) == 0.0
        assert stall.rotation_z == pytest.approx(0.7 + math.pi / 2.0)
    for x0, y0, x1, y1 in plan_parking_lines(spec):
        assert math.atan2(y1 - y0, x1 - x0) == pytest.approx(0.7 + math.pi / 2.0)


def test_rect_segment_distance_zero_when_touching_or_crossing():
    rect = (-5.0, -5.0, 5.0, 5.0)
    assert rect_segment_distance(rect, (-20.0, 0.0, 20.0, 0.0)) == 0.0      # crosses through
    assert rect_segment_distance(rect, (-20.0, 5.0, 20.0, 5.0)) == 0.0      # runs along the top edge
    assert rect_segment_distance(rect, (0.0, 0.0, 1.0, 1.0)) == 0.0         # fully inside


def test_rect_segment_distance_matches_hand_computed_cases():
    rect = (-5.0, -5.0, 5.0, 5.0)
    assert rect_segment_distance(rect, (-20.0, 8.0, 20.0, 8.0)) == pytest.approx(3.0)   # parallel, 3 m above
    assert rect_segment_distance(rect, (8.0, 9.0, 20.0, 9.0)) == pytest.approx(5.0)     # endpoint nearest corner
    assert rect_segment_distance(rect, (9.0, -20.0, 9.0, 20.0)) == pytest.approx(4.0)   # vertical, right of rect


def test_road_clearance_is_negative_when_road_surface_overlaps_footprint():
    rect = Box(0.0, 0.0, 5.0, 5.0)
    assert road_clearance(Box(0.0, 0.0, 5.0, 5.0, math.pi / 4.0), [(-20.0, 10.0, 20.0, 10.0, 2.0)]) == pytest.approx(9.0 - 50.0 ** 0.5)
    assert road_clearance(rect, [(-20.0, 7.0, 20.0, 7.0, 6.0)]) == pytest.approx(-1.0)
    assert road_clearance(rect, [(-20.0, 10.0, 20.0, 10.0, 6.0)]) == pytest.approx(2.0)
    assert road_clearance(rect, []) == math.inf


def test_road_index_agrees_with_measuring_every_road():
    preset = PRESETS["ALTSTADT"]
    graph = build_street_graph(generate_layout(preset, seed=5).streets)
    index, roads = Roads(graph, preset), roads_from_graph(graph, preset)
    rng = random.Random(3)
    for _ in range(300):
        x, y = rng.uniform(-preset.radius, preset.radius), rng.uniform(-preset.radius, preset.radius)
        exact = min(_point_segment_distance(x, y, *road[:4]) - road[4] / 2.0 for road in roads)
        found = index.clearance(x, y)
        assert found == pytest.approx(exact) if found < 5.0 else exact >= 5.0


@pytest.mark.parametrize("preset_key", ["METROPOLE", "INDUSTRIAL", "ALTSTADT", "VORSTADT"])
@pytest.mark.parametrize("seed", [1, 42])
def test_street_graph_is_connected_with_real_intersections(preset_key, seed):
    # Regression: the old Voronoi-spoke raster network had one isolated
    # 2-node component per segment - no shared nodes at all - so raster
    # cities never got intersections, crosswalks, stop signs or traffic lights.
    preset = PRESETS[preset_key]
    city_layout = generate_layout(preset, seed=seed)
    graph = build_street_graph(city_layout.streets)
    adjacency = {index: set() for index in range(len(graph.nodes))}
    for a, b, _cls in graph.edges:
        adjacency[a].add(b)
        adjacency[b].add(a)
    seen = {0}
    stack = [0]
    while stack:
        node = stack.pop()
        for neighbour in adjacency[node]:
            if neighbour not in seen:
                seen.add(neighbour)
                stack.append(neighbour)
    assert len(seen) == len(graph.nodes), "street graph must be one connected component"
    assert sum(1 for degree in graph.node_degree.values() if degree >= 3) >= 10
    assert any(cls == "arterial" for _a, _b, cls in graph.edges)
    assert all(math.hypot(*block.center) <= preset.radius * 1.1 for block in city_layout.blocks)


@pytest.mark.parametrize("preset_key", sorted(PRESETS))
def test_blocks_leave_room_for_the_sidewalk_and_differ_in_size(preset_key):
    preset = PRESETS[preset_key]
    city_layout = generate_layout(preset, seed=42)
    graph = build_street_graph(city_layout.streets)
    roads = Roads(graph, preset)
    junctions = [node for node, degree in graph.node_degree.items() if degree >= 3]
    wider = (preset.street_width_arterial - preset.street_width_local) / 2.0
    for block in city_layout.blocks:
        middles = [((ax + bx) / 2.0, (ay + by) / 2.0) for (ax, ay), (bx, by) in zip(block.polygon, block.polygon[1:] + block.polygon[:1])]
        for middle in middles:
            # Where a wide street ends at a narrow one, `clearance` counts its round end too.
            at_junction = min(math.dist(middle, graph.nodes[node]) for node in junctions) < preset.street_width_arterial
            assert roads.clearance(*middle) >= SIDEWALK_WIDTH - 0.6 - wider * at_junction, block.id
    areas = sorted(block.area for block in city_layout.blocks)
    assert areas[-1] > 2.0 * areas[0]


def test_node_fan_radii_use_each_nodes_own_widest_street():
    preset = PRESETS["KLEINSTADT"]   # arterial 10 m, local 6 m
    graph = StreetGraph(nodes=[(0.0, 0.0), (50.0, 0.0), (50.0, 50.0), (100.0, 50.0)],
                        edges=[(0, 1, "local"), (1, 2, "local"), (2, 3, "arterial")],
                        node_degree={0: 1, 1: 2, 2: 2, 3: 1})
    radii = node_fan_radii(graph, preset)
    assert radii == {0: 3.0, 1: 3.0, 2: 5.0, 3: 5.0}


def test_sidewalk_trim_clears_crossing_streets_but_not_dead_ends():
    assert sidewalk_trim(1, fan_radius=7.0) == 0.0
    assert sidewalk_trim(2, fan_radius=7.0) == pytest.approx(7.0 + 2.0)
    assert sidewalk_trim(4, fan_radius=5.0) == pytest.approx(5.0 + 2.0)


def test_plan_forest_ring_stays_outside_city_and_thins_outward():
    from procgen_maps.generators import landscape

    rng = random.Random(5)
    trees = plan_forest_ring(200.0, rng, seed=5)
    assert 300 < len(trees) < 9000
    radii = sorted(math.hypot(x, y) for x, y, _scale, _rot in trees)
    assert radii[0] >= 200.0 * landscape.FOREST_START - 1e-9
    assert radii[-1] <= 200.0 * landscape.FOREST_END + 1e-9
    inner = sum(1 for r in radii if r < 200.0 * 1.5)
    inner_area = math.pi * ((200.0 * 1.5) ** 2 - (200.0 * landscape.FOREST_START) ** 2)
    outer_area = math.pi * ((200.0 * landscape.FOREST_END) ** 2 - (200.0 * 1.5) ** 2)
    assert inner / inner_area > 1.3 * (len(radii) - inner) / outer_area   # denser near the city than far out
    assert all(1.1 <= scale <= 1.8 for _x, _y, scale, _rot in trees)
    assert plan_forest_ring(200.0, random.Random(5), seed=5) == trees   # deterministic
    # Clumped: the trees stand in woods, so most of them have a close neighbour
    # and a good share of the ring's ground is open.
    assert all(landscape.forest_density(x, y, 200.0, 5) > 0.0 for x, y, _s, _r in trees)


def test_plan_props_without_city_radius_places_no_forest():
    preset = PRESETS["DORF"]
    city_layout = generate_layout(preset, seed=1)
    zone_by_block = classify_zones(city_layout.blocks, preset, seed=1)
    graph = build_street_graph(city_layout.streets)
    without = plan_props(graph, city_layout.blocks, zone_by_block, preset, seed=1)
    with_ring = plan_props(graph, city_layout.blocks, zone_by_block, preset, seed=1, city_radius=city_layout.radius)
    assert len(with_ring) > len(without)
    assert all(math.hypot(p.location[0], p.location[1]) < preset.radius * 1.06 + 50.0 for p in without)


def test_plan_props_parked_cars_sit_on_the_road_not_the_grass():
    preset = PRESETS["KLEINSTADT"]
    city_layout = generate_layout(preset, seed=3)
    zone_by_block = classify_zones(city_layout.blocks, preset, seed=3)
    graph = build_street_graph(city_layout.streets)
    cars = [p for p in plan_props(graph, city_layout.blocks, zone_by_block, preset, seed=3)
            if p.asset_id in parked_car_ids()]
    assert cars
    half = preset.street_width_local / 2.0
    for car in cars:
        best = min(_point_segment_distance(car.location[0], car.location[1], *graph.nodes[a], *graph.nodes[b])
                   for a, b, cls in graph.edges if cls == "local")
        assert best < half, "car centerline must be inside the local road surface"


def _point_segment_distance(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    l2 = dx * dx + dy * dy
    t = 0.0 if l2 == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / l2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def test_detail_rng_is_stable_across_processes_and_purposes():
    # Regression: the per-building detail streams used to be seeded from
    # hash((block_id, "detail")), and str hashing is randomized per Python
    # process, so rooftop units / furniture / windows differed between two
    # Blender launches with the identical seed. A string seed goes through
    # random.Random's own stable seeding - pin the first draw so any future
    # change to the seeding scheme is a deliberate, visible one.
    assert detail_rng(7, "detail").random() == pytest.approx(0.02104189084314123)
    assert detail_rng(7, "detail").random() == detail_rng(7, "detail").random()
    assert detail_rng(7, "detail").random() != detail_rng(7, "furniture").random()
    assert detail_rng(7, "detail").random() != detail_rng(8, "detail").random()


def test_column_pattern_is_deterministic_mirrored_and_never_blind():
    pattern = facade.column_pattern
    assert pattern(detail_rng(3, "windows"), 12, 0.5) == pattern(detail_rng(3, "windows"), 12, 0.5)
    assert pattern(detail_rng(3, "windows"), 20, 1.0) == [True] * 20
    for seed in range(40):
        for columns in (1, 2, 5, 8):
            row = pattern(detail_rng(seed, "windows"), columns, 0.0)
            assert len(row) == columns and any(row) and row == row[::-1]


def test_lower_terrain_under_corridors_sinks_the_road_bed_once():
    """v0.12.0: the terrain mesh is sunk under every street footprint so it
    cannot poke through the asphalt (the mesh interpolates linearly between
    ~2 m grid vertices, the roads sample the continuous field). Overlapping
    shapes lower by the maximum, never the sum."""
    from procgen_maps.generators import terrain as terrain_gen

    class _Verts:
        def __init__(self, coords):
            self._coords = coords

        def __len__(self):
            return len(self._coords) // 3

        def foreach_get(self, _attr, buffer):
            buffer[:] = self._coords

        def foreach_set(self, _attr, buffer):
            self._coords[:] = buffer

    class _Mesh:
        def __init__(self, coords):
            self.vertices = _Verts(coords)

        def update(self):
            pass

    class _Obj:
        def __init__(self, mesh):
            self.data = mesh

    params = terrain_gen.TerrainParams(resolution=21, world_size=40.0, max_height=0.0, seed=1)
    res = params.resolution
    step = params.world_size / (res - 1)
    center = res // 2
    coords = np.zeros((res, res, 3), dtype=np.float32)
    coords[..., 0] = (-20.0 + np.arange(res) * step)[None, :]
    coords[..., 1] = (-20.0 + np.arange(res) * step)[:, None]
    # max_height=0: the raw heightfield is flat at 0. One in-corridor vertex
    # was lifted by a building pad, one already lies below the bed.
    coords[center, 3, 2] = 1.0
    coords[center, 5, 2] = -1.0
    obj = _Obj(_Mesh(coords.ravel().copy()))

    # Two corridors crossing at the origin plus a disc there.
    inside = terrain_gen.lower_terrain_under_corridors(
        obj, params, [(-20.0, 0.0, 20.0, 0.0, 3.0), (0.0, -20.0, 0.0, 20.0, 3.0)], [(0.0, 0.0, 4.0)],
        # The plain v0.12 profile (no sidewalk shoulder); the shoulder is
        # covered by test_city_visuals.py.
        depth=0.4, margin=2.0, shallow_depth=0.4, shoulder=0.0)
    assert inside > 0
    after = obj.data.vertices._coords.reshape(res, res, 3)[..., 2]
    assert after[center, center] == pytest.approx(-0.4)          # crossing: lowered once, not twice
    assert after[center, 2] == pytest.approx(-0.4)               # inside the corridor along x
    assert after[center + 1, 2] == pytest.approx(-0.4)           # 2 m off-center, still inside half_width 3
    assert after[center + 2, 2] == pytest.approx(-0.4 * 0.5)     # 4 m: 1 m into the 2 m blend
    assert after[center + 4, 2] == pytest.approx(0.0)            # 8 m: untouched
    assert after[0, 0] == pytest.approx(0.0)
    assert after[center, 3] == pytest.approx(-0.4)               # pad-lifted vertex pulled down to the bed
    assert after[center, 5] == pytest.approx(-1.0)               # already below the bed: left alone
