"""Pure-Python tests for the bent city: polygons, plots, building shapes, drawn
streets, traffic, vehicles, weather, camera flights."""
import math
import random
import struct
import zlib
from collections import Counter
from functools import lru_cache
from types import SimpleNamespace

import numpy as np
import pytest

from procgen_maps.assets import foliage, vehicles
from procgen_maps.config.presets import PRESETS
from procgen_maps.generators import ground
from procgen_maps.generators import city as city_gen
from procgen_maps.generators.city import layout, lots, massing, street_curves, streets, traffic
from procgen_maps.generators.city.setback import SIDEWALK_WIDTH, Roads
from procgen_maps.materials import atmosphere, city_mat, pbr, pbr_textures, snow, world_mat
from procgen_maps.rendering import effects, flight
from procgen_maps.utils import polygon as poly
from procgen_maps.utils.polygon import Box, BoxIndex

SQUARE = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
KEYS = sorted(PRESETS)


@lru_cache(maxsize=None)
def _plan(key, seed=11):
    return city_gen.plan_city(PRESETS[key], seed=seed)


# --- polygons --------------------------------------------------------------------------------

def test_inset_moves_every_edge_by_its_own_distance():
    inner = poly.inset(SQUARE, [1.0, 2.0, 3.0, 4.0])
    assert poly.bounds(inner) == pytest.approx((4.0, 1.0, 8.0, 7.0))
    assert poly.inset(SQUARE, [6.0] * 4) == []                      # nothing left


def test_clip_splits_without_losing_area():
    left, right = poly.clip(SQUARE, (4.0, 0.0), (-1.0, 0.0)), poly.clip(SQUARE, (4.0, 0.0), (1.0, 0.0))
    assert poly.area(left) == pytest.approx(40.0) and poly.area(right) == pytest.approx(60.0)
    assert poly.area(SQUARE[::-1]) == pytest.approx(-100.0)         # clockwise is negative


def test_simplify_drops_only_corners_on_a_straight_line():
    assert poly.simplify([(0.0, 0.0), (5.0, 0.01), *SQUARE[1:]]) == SQUARE
    path = [(0.0, 0.0), (1.0, 0.0), (2.0, 0.0), (2.0, 5.0)]
    assert poly.simplify_path(path) == [(0.0, 0.0), (2.0, 0.0), (2.0, 5.0)]


def test_box_index_finds_every_overlap():
    rng = random.Random(4)
    boxes = [Box(rng.uniform(-60, 60), rng.uniform(-60, 60), rng.uniform(1, 9), rng.uniform(1, 9), rng.uniform(0, 3)) for _ in range(120)]
    index = BoxIndex(boxes)
    for box in boxes:
        near = set(index.near(box.cx, box.cy, box.radius))
        assert {i for i, other in enumerate(boxes) if other.overlaps(box)} <= near
        assert box.contains(*box.world(0.3, -0.4)) if hasattr(box, "contains") else box.distance(*box.world(0.3, -0.4)) == 0.0


# --- plots and shapes ------------------------------------------------------------------------

def test_plots_cover_their_block_and_all_reach_a_street():
    block = layout.Block(0, [(0.0, 0.0), (80.0, 6.0), (90.0, 60.0), (40.0, 74.0), (-6.0, 50.0)])
    found = lots.divide_blocks([block], lambda _block: 18.0, random.Random(2))
    assert len(found) > 4
    assert sum(lot.area for lot in found) == pytest.approx(block.area, rel=0.01)
    assert all(lot.fronts for lot in found)
    assert [lot.id for lot in found] == list(range(len(found)))
    assert len(lots.divide_blocks([block], lambda _block: 0.0, random.Random(2))) == 1     # width 0: undivided


@pytest.mark.parametrize("shape", massing.SHAPES)
@pytest.mark.parametrize("corner", (-1, 0, 1))
def test_every_building_shape_stays_on_its_envelope(shape, corner):
    width, depth = 34.0, 32.0
    assert shape in massing.possible_shapes(width, depth, 10)
    for seed in range(6):
        for mass in massing.masses(shape, width, depth, 10, random.Random(seed), corner=corner):
            assert poly.area(mass.rings[0]) > 0.0 and poly.is_simple(mass.rings[0])
            assert mass.floors >= 1 and mass.rects
            for x, y in mass.rings[0]:
                assert abs(x) <= width / 2.0 + 1e-6 and abs(y) <= depth / 2.0 + 1e-6
            ring_area = poly.area(mass.rings[0]) - sum(abs(poly.area(hole)) for hole in mass.rings[1:])
            assert sum(poly.area(quad) for quad in massing.fill(mass)) == pytest.approx(ring_area, rel=0.01)


def test_small_envelopes_get_plain_shapes():
    assert massing.possible_shapes(8.0, 8.0, 2) == ["bar"]
    assert "steps" not in massing.possible_shapes(30.0, 30.0, 4)


def test_one_facade_type_comes_in_several_colors():
    assert len(city_mat._FACADE_COLORS) <= 32                        # what a color ramp can hold
    for material_index, walls in city_mat.WALL_VARIANTS.items():
        assert {city_mat.wall_index(material_index, tint) for tint in np.linspace(0.0, 1.0, 400)} == set(walls)
        assert max(walls) < len(city_mat._FACADE_COLORS)
    assert city_mat.wall_index(12, 0.3) == 12                        # signed buildings keep their color


def test_cities_use_many_building_shapes_and_directions():
    plans = _plan("KLEINSTADT").building_plans
    corners = Counter(len(mass.rings[0]) for plan in plans for mass in plan.masses)
    assert len(corners) >= 4                                         # not only rectangles
    turns = {round(math.degrees(plan.angle) % 90.0) for plan in plans}
    assert len(turns) > 12                                           # and not only along the axes


# --- streets ---------------------------------------------------------------------------------

def test_drawn_streets_meet_split_and_weld():
    drawn = [([(-50.0, 0.0), (50.0, 0.0)], "arterial"), ([(0.0, -40.0), (0.0, 40.0)], "local"),
             ([(20.0, 1.5), (20.0, 40.0)], "local"),                 # ends just short of the first one
             ([(0.4, 40.6), (20.0, 40.0)], "local")]                 # starts right beside an end
    network = layout.network_from_curves(drawn)
    ends = Counter(p for points, _cls in network for p in (points[0], points[-1]))
    assert sorted(ends.values()) == [1, 1, 1, 2, 2, 3, 4]            # three loose ends, two bends, a T and a crossing
    assert ends[(20.0, 0.0)] == 3
    points = list({p for line, _cls in network for p in line})
    assert all(math.dist(p, q) >= 1.5 for i, p in enumerate(points) for q in points[:i])


def test_drawing_the_same_street_twice_changes_nothing():
    line = ([(0.0, 0.0), (30.0, 5.0), (60.0, 0.0)], "local")
    assert layout.network_from_curves([line, line]) == layout.network_from_curves([line])


def test_a_drawn_city_is_planned_like_any_other():
    ring = [(70.0 * math.cos(a), 55.0 * math.sin(a)) for a in np.linspace(0.0, math.tau, 25)[:-1]]
    curves = [(street_curves.resample(ring, closed=True), "arterial"), ([(-70.0, 0.0), (70.0, 0.0)], "local")]
    preset = PRESETS["KLEINSTADT"].__class__(**{**vars(PRESETS["KLEINSTADT"]), "layout_mode": "custom"})
    plan = city_gen.plan_city(preset, seed=1, curves=curves)
    assert len(plan.layout.blocks) == 2 and len(plan.building_plans) > 5
    assert not city_gen.plan_city(preset, seed=1).building_plans     # nothing drawn, nothing built


def test_street_curve_names_and_sampling():
    assert street_curves.class_of("Hauptstrasse.001") == "arterial"
    assert street_curves.class_of("Fluss") == "river"
    assert street_curves.class_of("Curve.004") == "local"
    assert street_curves.class_of("Curve", stored="arterial") == "arterial"
    path = street_curves.resample([(0.0, 0.0), (10.0, 0.0), (10.0, 3.0)], step=4.0)
    assert (10.0, 0.0) in path and path[0] == (0.0, 0.0) and path[-1] == (10.0, 3.0)
    assert all(math.dist(a, b) <= 4.0 + 1e-6 for a, b in zip(path, path[1:]))


def test_streets_bend():
    graph = _plan("KLEINSTADT").street_graph
    bent = sum(poly.path_length(graph.path(street)) > 1.0005 * math.dist(graph.path(street)[0], graph.path(street)[-1])
               for street in graph.streets)
    assert bent > 0.3 * len(graph.streets)


def test_a_slanted_crossing_reaches_as_far_as_its_curbs():
    def radius(degrees):
        a = math.radians(degrees)
        nodes = [(0.0, 0.0), (80.0, 0.0), (-80.0, 0.0), (80.0 * math.cos(a), 80.0 * math.sin(a))]
        graph = layout_graph(nodes, [(0, 1, "local"), (0, 2, "local"), (0, 3, "local")])
        return streets.node_fan_radii(graph, PRESETS["KLEINSTADT"])[0]

    half = PRESETS["KLEINSTADT"].street_width_local / 2.0
    assert radius(90) == half
    assert half < radius(70) < radius(50) < 3.0 * half
    assert radius(12) == half                                        # too acute: the strips overlap instead


def layout_graph(nodes, edges):
    return streets.build_street_graph([layout.StreetSegment(i, nodes[a], nodes[b], cls) for i, (a, b, cls) in enumerate(edges)])


@pytest.mark.parametrize("key", KEYS)
def test_special_buildings_and_their_parking_keep_off_the_road(key):
    for seed in (5, 27, 42):
        plan = _plan(key, seed)
        roads = Roads(plan.street_graph, PRESETS[key])
        boxes = [box for special in plan.special_building_plans for box in special.boxes] + [spec.box for spec in plan.parking_lot_specs]
        assert all(roads.box_clearance(box) >= SIDEWALK_WIDTH - 0.06 for box in boxes)


# --- traffic ---------------------------------------------------------------------------------

@pytest.mark.parametrize("key", KEYS)
def test_moving_cars_never_touch(key):
    loops = _plan(key).traffic
    cars = [(loop, ahead, _size(kind.removeprefix("traffic_"))) for loop in loops for kind, ahead in loop.vehicles]
    assert len(cars) > 3
    for second in range(0, 240, 7):
        boxes = [Box(*spot[:2], length / 2.0, width / 2.0, spot[2])
                 for spot, (length, width) in ((loop.at(second + ahead), size) for loop, ahead, size in cars)]
        index = BoxIndex(boxes)
        for i, box in enumerate(boxes):
            assert not any(j > i and box.overlaps(boxes[j]) for j in index.near(box.cx, box.cy, box.radius)), second


@lru_cache(maxsize=None)
def _size(kind):
    points = np.array(vehicles.vehicle_geometry(kind)[0])
    body = points[points[:, 2] < 0.8]                                # without the mirrors
    return np.ptp(points[:, 0]), np.ptp(body[:, 1])


def test_traffic_is_deterministic_and_follows_its_density():
    city, preset = _plan("KLEINSTADT").layout, PRESETS["KLEINSTADT"]
    count = [sum(len(loop.vehicles) for loop in traffic.plan_traffic(city, preset, 11, density)) for density in (0.0, 0.3, 1.0)]
    assert count[0] == 0 < count[1] < count[2]
    assert traffic.plan_traffic(city, preset, 11, 0.6) == traffic.plan_traffic(city, preset, 11, 0.6)


def test_a_lap_ends_where_it_started_and_stays_on_the_asphalt():
    plan, preset = _plan("KLEINSTADT"), PRESETS["KLEINSTADT"]
    roads = Roads(plan.street_graph, preset)
    for loop in plan.traffic:
        assert loop.at(0.0)[:2] == pytest.approx(loop.at(loop.period)[:2])
        assert all(b > a for a, b in zip(loop.times, loop.times[1:])) and loop.period > loop.times[-1]
        clear = [-roads.clearance(x, y) for x, y in loop.points]
        assert min(clear) > 0.4 and sum(room < 0.9 for room in clear) < 0.03 * len(clear)      # half a car's width


# --- vehicles, trees -------------------------------------------------------------------------

@pytest.mark.parametrize("kind", sorted(vehicles.SHAPES))
@pytest.mark.parametrize("detailed", (True, False))
def test_vehicle_meshes_are_clean(kind, detailed):
    verts, faces, slots = vehicles.vehicle_geometry(kind, detailed)
    points = np.array(verts)
    assert len(faces) == len(slots) and max(max(face) for face in faces) < len(verts)
    assert all(len(set(face)) == len(face) for face in faces)
    assert points[:, 2].min() == pytest.approx(0.0, abs=0.03)
    assert np.allclose(points[:, 1].min(), -points[:, 1].max(), atol=0.01)       # as wide on both sides
    assert vehicles.BEAM not in slots


def test_only_the_last_face_is_the_headlight_beam():
    plain, lit = vehicles.vehicle_geometry("sedan"), vehicles.vehicle_geometry("sedan", beam=True)
    assert lit[2] == plain[2] + [vehicles.BEAM] and lit[1][:-1] == plain[1]


def test_bare_trees_branch_from_the_trunk_and_get_thinner():
    bars = foliage.branches(8.0, 2.4, 0.2, "oak")
    assert bars == foliage.branches(8.0, 2.4, 0.2, "oak")
    (_foot, fork, _a, _b), ends = bars[0], [end for _start, end, _a, _b in bars]
    for start, _end, _a, _b in bars[1:]:                             # every bar starts on the trunk or at the end of another
        assert start[:2] == (0.0, 0.0) and 0.0 < start[2] <= fork[2] or start in ends
    assert all(a >= b > 0.0 for _start, _end, a, b in bars)
    assert len(foliage.branches(8.0, 2.4, 0.2, "oak", twigs=False)) < len(bars)


# --- weather, sky, textures ------------------------------------------------------------------

def test_snow_grows_with_its_amount():
    patches = np.linspace(0.0, 1.0, 21)
    assert all(snow.cover_at(p, 0.0) == 0.0 for p in patches)
    cover = [sum(snow.cover_at(p, amount) for p in patches) for amount in (0.2, 0.5, 0.8, 1.0)]
    assert cover == sorted(cover) and cover[-1] > 0.9 * len(patches)


def test_a_closed_cloud_cover_takes_the_warmth_from_a_low_sun():
    assert world_mat.overcast(0.0) == 0.0 and world_mat.overcast(1.0) == pytest.approx(1.0)
    clear, covered = (atmosphere.haze_color_for_sun(0.05, share)[:3] for share in (0.0, 1.0))
    assert max(covered) / min(covered) < 1.2 < max(clear) / min(clear)
    assert max(covered) < max(atmosphere.haze_color_for_sun(1.0)[:3])


def test_png_bytes_hold_the_pixels():
    pixels = np.random.default_rng(3).random((5, 7, 4)).astype(np.float32)
    data = pbr_textures.png_bytes(pixels)
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    assert struct.unpack(">II", data[16:24]) == (7, 5)
    chunks, at = {}, 8
    while at < len(data):
        size, kind = struct.unpack(">I4s", data[at:at + 8])
        chunks[kind] = chunks.get(kind, b"") + data[at + 8:at + 8 + size]
        at += size + 12
    assert len(zlib.decompress(chunks[b"IDAT"])) % 5 == 0 and b"IEND" in chunks


def test_every_city_texture_exists():
    assert set(pbr.CITY_SETS) <= set(pbr_textures.TEXTURE_SETS)


# --- effects, flights ------------------------------------------------------------------------

def test_birds_circle_above_the_roofs():
    birds = effects.flock_plan((0.0, 0.0), 200.0, 40.0, seed=1)
    assert birds == effects.flock_plan((0.0, 0.0), 200.0, 40.0, seed=1) and len(birds) == 39
    assert all(z > 40.0 and radius > 5.0 for _x, _y, z, radius, _phase, _speed in birds)


def test_the_orbit_closes():
    keys = flight.orbit((5.0, 5.0, 0.0), 100.0, 40.0, 12.0)
    assert keys[0][1] == pytest.approx(keys[-1][1]) and keys[-1][0] == 12.0


def test_the_flyover_clears_every_roof():
    def ceiling(x, y):
        return 60.0 if math.hypot(x - 30.0, y - 38.0) < 25.0 else 12.0

    keys = flight.flyover((0.0, 0.0, 0.0), 200.0, ceiling, 20.0)
    assert all(eye[2] >= ceiling(eye[0], eye[1]) + 9.0 - 1e-6 for _t, eye, _target in keys)
    assert min(eye[2] for _t, eye, _target in keys) < 60.0           # but dives where it can


def test_the_chase_camera_stays_behind_its_car():
    keys = flight.chase(lambda t: (10.0 * t, 0.0, 0.0), 5.0)
    assert all(eye[0] < 10.0 * t - 8.0 and target[0] > eye[0] for t, eye, target in keys)
