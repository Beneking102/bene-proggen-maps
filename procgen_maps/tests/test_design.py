"""v0.17 design layer: building shells, road paint, crossings, greenery and
street furniture, the visible ground - all pure Python, no Blender."""
import math
import random

import numpy as np
import pytest

from procgen_maps.assets import library
from procgen_maps.config.presets import PRESETS
from procgen_maps.exporters import game_export
from procgen_maps.generators import ground
from procgen_maps.generators.city import facade, plan_city, setback, streets
from procgen_maps.generators.city.buildings import FACADE_TYPES, BuildingPlan, _NightLights, detail_rng
from procgen_maps.materials.road_mat import CROSSWALK_END, CROSSWALK_START, DASH_PERIOD
from procgen_maps.utils import noise
from procgen_maps.utils.spatial import SpatialHashGrid

DETAILS = (facade.SIMPLE, facade.STANDARD, facade.FULL)


def _shell(facade_type, floors=4, roof="flat", parapet=False, detail=facade.STANDARD, block=3, size=(16.0, 12.0)):
    w, h = size
    plan = BuildingPlan(block, [(10.0, 20.0), (10.0 + w, 20.0), (10.0 + w, 20.0 + h), (10.0, 20.0 + h)], floors, 3.2,
                        facade_type, 0.5)
    return facade.build(plan, 5.0, roof, parapet, detail, _NightLights(facade_type.lighting),
                        lambda purpose: detail_rng(block, purpose))


# --- building shells ---------------------------------------------------------

@pytest.mark.parametrize("facade_type", FACADE_TYPES, ids=lambda f: f.key)
def test_every_shell_is_clean_geometry_near_its_footprint(facade_type):
    for roof in ("flat", "gable", "hip", "sawtooth"):
        for detail in DETAILS:
            shell = _shell(facade_type, roof=roof, parapet=roof == "flat", detail=detail)
            faces = len(shell.slots)
            assert shell.verts.shape == (faces * 4, 3) and shell.corner.shape == (faces * 4, 4)
            assert np.isfinite(shell.verts).all() and np.isfinite(shell.corner).all()
            assert shell.slots.min() >= 0 and shell.slots.max() <= 5
            low, high = shell.verts.min(axis=0), shell.verts.max(axis=0)
            assert low[0] > 10.0 - 3.0 and low[1] > 20.0 - 3.0 and high[0] < 26.0 + 3.0 and high[1] < 32.0 + 3.0
            assert low[2] >= 5.0 - facade.FOUNDATION - 1e-3 and high[2] > 5.0 + 4 * 3.2 - 1.0


@pytest.mark.parametrize("facade_type", FACADE_TYPES, ids=lambda f: f.key)
def test_walls_face_outward_and_panes_know_their_edges(facade_type):
    shell = _shell(facade_type)
    quads = shell.verts.reshape(-1, 4, 3).astype(np.float64)
    normal = np.cross(quads[:, 2] - quads[:, 0], quads[:, 3] - quads[:, 1])
    area = np.linalg.norm(normal, axis=1) / 2.0
    assert area.min() > 1e-7
    center = quads.mean(axis=1)
    # Faces in the plane of an outer wall look away from the middle of the house.
    for axis, value, sign in ((0, 10.0, -1), (0, 26.0, 1), (1, 20.0, -1), (1, 32.0, 1)):
        in_plane = (np.abs(quads[:, :, axis] - value) < 1e-4).all(axis=1) & (shell.slots == facade.WALL)
        assert in_plane.any() and (np.sign(normal[in_plane, axis]) == sign).all()
    panes = (shell.slots == facade.WINDOW) & (shell.room > 0.5)
    assert panes.any() and (center[panes, 2] > 5.0).all()
    left, bottom, right, top = np.moveaxis(shell.corner.reshape(-1, 4, 4)[panes], 2, 0)
    assert np.ptp(left + right, axis=1).max() < 1e-3 and np.ptp(bottom + top, axis=1).max() < 1e-3
    assert min(left.min(), bottom.min(), right.min(), top.min()) > -1e-3


def test_shells_are_deterministic_and_detail_costs_faces():
    for facade_type in FACADE_TYPES:
        first, again = _shell(facade_type), _shell(facade_type)
        assert all(np.array_equal(a, b) for a, b in zip(first, again))
        counts = [len(_shell(facade_type, floors=14, detail=detail).slots) for detail in DETAILS]
        assert counts[0] <= counts[1] <= counts[2]


def test_a_high_rise_stays_affordable():
    """36 floors of townhouse once came out with shutters on every window, 47,000 faces."""
    for facade_type in FACADE_TYPES:
        assert len(_shell(facade_type, floors=36, parapet=True, size=(24.0, 20.0)).slots) < 12000


# --- road paint --------------------------------------------------------------

@pytest.mark.parametrize("lanes,width", [(1.0, 8.0), (2.0, 14.0), (1.0, 5.0)])
def test_markings_stay_on_the_street_and_out_of_the_crossings(lanes, width):
    for length in (24.0, 40.0, 61.7, 130.0):
        radius = width / 2.0
        quads = streets.marking_quads(length, width, (True, False), (radius, radius), (radius, radius), lanes)
        assert quads
        for u0, u1, v0, v1, _yellow in quads:
            assert radius <= u0 < u1 <= length - radius + 1e-6
            assert -width / 2.0 < v0 < v1 < width / 2.0
        stripes = [q for q in quads if q[1] - q[0] == pytest.approx(CROSSWALK_END - CROSSWALK_START)
                   and q[3] - q[2] == pytest.approx(0.5)]
        assert len(stripes) == int(width)
        assert sum(q[2] + q[3] for q in stripes) == pytest.approx(0.0, abs=1e-6)       # centred on the street
        others = [q for q in quads if q not in stripes]
        assert min(q[0] for q in others) > radius + CROSSWALK_END                      # nothing crosses the zebra
        assert any(q[4] for q in quads) == (lanes > 1.5)


def test_no_dash_is_cut_off():
    for length in np.linspace(20.0, 90.0, 60):
        quads = streets.marking_quads(float(length), 8.0, (True, True), (4.0, 4.0), (4.0, 4.0), 1.0)
        dashes = [q for q in quads if q[3] - q[2] == pytest.approx(0.14)]
        assert all(q[1] - q[0] == pytest.approx(DASH_PERIOD / 2.0) for q in dashes) or len(dashes) == 1


def test_a_short_street_gets_no_lines():
    assert streets.marking_quads(9.0, 8.0, (False, False), (4.0, 4.0), (4.0, 4.0), 1.0) == []


def test_asphalt_profile_is_the_surface_of_the_two_triangles():
    left, right = [0.0, 1.0, 0.5], [0.2, 0.1, 2.0]
    height, cuts = streets.asphalt_profile(4.0, 10.0, left, right)
    for i, along in enumerate((4.0, 7.0, 10.0)):
        assert height(along, 3.0, 3.0) == pytest.approx(left[i]) and height(along, -3.0, 3.0) == pytest.approx(right[i])
    # Halfway along the first piece's diagonal (left 0 to right 1).
    assert height(5.5, 0.0, 3.0) == pytest.approx((left[0] + right[1]) / 2.0)
    assert cuts(0.0, 3.0) == pytest.approx([5.5, 7.0, 8.5])
    assert streets.asphalt_profile(0.0, 6.0, [0, 0, 0], [0, 0, 0])[1](0.0, 3.0) == [3.0]      # flat: no diagonals


# --- crossings ---------------------------------------------------------------

def _arms(*degrees, half=4.0):
    return [((math.cos(math.radians(d)), math.sin(math.radians(d))), half) for d in degrees]


@pytest.mark.parametrize("arms", [(0, 90, 180, 270), (0, 90, 180), (0, 90), (0, 120, 240), (0, 170)])
def test_intersection_outline_meets_every_street(arms):
    outline = streets.intersection_outline((3.0, -2.0), _arms(*arms), 4.0)
    points = [p for p, _mouth in outline]
    mouths = [i for i, (_p, mouth) in enumerate(outline) if mouth]
    assert len(mouths) == len(arms)
    for i in mouths:                     # a mouth is exactly as wide as the street, square to it
        (ax, ay), (bx, by) = points[i], points[(i + 1) % len(points)]
        assert math.dist((ax, ay), (bx, by)) == pytest.approx(8.0)
        assert math.dist(((ax + bx) / 2, (ay + by) / 2), (3.0, -2.0)) == pytest.approx(4.0)
    area = sum(ax * by - bx * ay for (ax, ay), (bx, by) in zip(points, points[1:] + points[:1])) / 2.0
    assert area > 40.0                   # counter-clockwise, faces up


def test_acute_streets_keep_the_overlapping_fan():
    assert streets.intersection_outline((0.0, 0.0), _arms(0, 25), 4.0) is None
    assert streets.intersection_outline((0.0, 0.0), _arms(0), 4.0) is None


@pytest.mark.parametrize("preset_key", sorted(PRESETS))
def test_every_crossing_of_a_city_is_seamless(preset_key):
    preset = PRESETS[preset_key]
    graph = plan_city(preset, seed=11).street_graph
    radii, straight = streets.node_fan_radii(graph, preset), streets.straight_nodes(graph)
    arms = {}
    for a, b, street_class in graph.edges:
        (ax, ay), (bx, by) = graph.nodes[a], graph.nodes[b]
        length = math.hypot(bx - ax, by - ay)
        d = ((bx - ax) / length, (by - ay) / length)
        half = streets._edge_half_width(street_class, preset)
        arms.setdefault(a, []).append((d, half))
        arms.setdefault(b, []).append(((-d[0], -d[1]), half))
    crossings = [n for n, found in arms.items() if len(found) >= 3]
    outlined = [n for n in crossings if streets.intersection_outline(graph.nodes[n], arms[n], radii[n])]
    assert crossings and len(outlined) == len(crossings)
    assert all(len(arms[n]) == 2 for n in straight)


# --- greenery and street furniture -------------------------------------------

@pytest.mark.parametrize("preset_key", sorted(PRESETS))
def test_dressing_is_deterministic_and_keeps_clear(preset_key):
    preset = PRESETS[preset_key]
    plan, again = plan_city(preset, seed=5), plan_city(preset, seed=5)
    assert plan.prop_placements == again.prop_placements
    kinds = {"bush", "hedge", "planter", "trash_bin", "hydrant", "bike_rack"}
    placed = [p for p in plan.prop_placements if p.asset_id in kinds]
    assert len({p.asset_id for p in placed}) >= 4
    roads = setback.roads_from_graph(plan.street_graph, preset)
    boxes = [(min(p[0] for p in b.footprint), min(p[1] for p in b.footprint), max(p[0] for p in b.footprint),
              max(p[1] for p in b.footprint)) for b in plan.all_building_plans]
    for p in placed:
        x, y = p.location[:2]
        assert setback.road_clearance((x, y, x, y), roads) > 0.0                      # never on the asphalt
        assert not any(x0 < x < x1 and y0 < y < y1 for x0, y0, x1, y1 in boxes)       # never inside a house
        assert plan.river is None or not plan.river.contains(x, y, 0.0)
    grid = SpatialHashGrid(cell_size=4.0)
    for p in placed:
        radius = library.get_asset(p.asset_id).footprint_radius * p.scale
        assert not grid.has_collision(*p.location[:2], radius * 0.99)
        grid.insert(0, *p.location[:2], radius)


# --- visible ground ----------------------------------------------------------

def test_grid_heights_interpolates_and_clamps():
    axis = np.linspace(-50.0, 50.0, 11)
    z = 2.0 + 0.3 * axis[None, :] - 0.1 * axis[:, None]           # rows along Y
    x, y = np.array([-50.0, 3.3, 49.9, 50.0]), np.array([-50.0, -7.7, 12.1, 50.0])
    assert ground.grid_heights(z, 100.0, x, y) == pytest.approx(2.0 + 0.3 * x - 0.1 * y)
    assert ground.grid_heights(z, 100.0, [80.0], [0.0]) == pytest.approx([17.0])


def test_seated_height_drops_what_hovers_and_leaves_the_rest():
    assert ground.seated_height("greenery", 1.0, 1.7) == 1.7 and ground.seated_height("street", 2.0, 1.1) == 1.1
    assert ground.seated_height("tree", 1.0, 1.17) == 1.0         # roots under the pavement stay
    assert ground.seated_height("tree", 1.6, 1.0) == 1.0          # hovering over a pad does not


# --- fast paths and export ---------------------------------------------------

def test_spatial_grid_agrees_with_brute_force():
    rng, grid, discs = random.Random(4), SpatialHashGrid(cell_size=4.0), []
    for _ in range(400):
        disc = (rng.uniform(-60, 60), rng.uniform(-60, 60), rng.choice((0.3, 1.0, 5.5, 11.0)))
        expected = any(math.hypot(disc[0] - x, disc[1] - y) < disc[2] + r for x, y, r in discs)
        assert grid.has_collision(*disc) == expected
        if not expected or len(discs) < 20:
            grid.insert(0, *disc)
            discs.append(disc)


def test_building_collider_ignores_eaves_and_awnings(monkeypatch):
    monkeypatch.setattr(game_export, "_world_bounds", lambda _obj: ([-7.0, -6.5, 0.0], [7.0, 6.5, 12.0]))
    plan = dict(procgen_maps_half_x=6.0, procgen_maps_half_y=5.0, procgen_maps_center_x=0.0, procgen_maps_center_y=0.0)
    assert game_export._building_bounds(plan) == ([-6.0, -5.0, 0.0], [6.0, 5.0, 12.0])
    assert game_export._building_bounds({}) == ([-7.0, -6.5, 0.0], [7.0, 6.5, 12.0])       # older maps


def test_noise_lattice_lookup_equals_hashing_every_point():
    ix, iy = np.meshgrid(np.arange(-7, 60), np.arange(-3, 41))
    assert np.array_equal(noise._hash_grid(ix, iy, 9), noise._hash_lattice(ix, iy, 9))
    for x, y in ((-31.7, 12.2), (0.0, 0.0), (88.3, -140.9)):
        assert noise.fbm(np.array([x]), np.array([y]), seed=3)[0] == pytest.approx(noise.fbm(x, y, seed=3), abs=1e-6)
