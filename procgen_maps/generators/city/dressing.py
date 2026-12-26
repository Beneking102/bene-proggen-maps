"""Greenery on the building lots and furniture on the sidewalks.

Runs last, on top of a finished plan: nothing that props.py, parks.py or
signage.py placed moves because of it, and it draws from its own random
stream. Hedges, bushes, planters, bins, hydrants and bike racks are
instances (assets/scatter.py), so a green city costs little more than a
bare one. Pure Python + numpy.
"""
import math
import random
from typing import Dict, List

import numpy as np

from ...assets import library
from ...utils.spatial import SpatialHashGrid
from .. import terrain as terrain_gen
from . import setback
from .props import PropPlacement, street_prop_trims
from .setback import SIDEWALK_WIDTH
from .streets import CURB_HEIGHT, ROAD_LIFT, node_fan_radii

HEDGE_LENGTH = 2.0
_HEDGE_INSET = 0.55              # meters from the lot's edge to the middle of a hedge
_MIN_YARD = 1.9                  # meters between lot edge and wall that a hedge needs
_BIN_SPACING = 55.0              # meters of street per trash bin
_HYDRANT_CHANCE = 0.35           # per street
_CURB_INSET = 0.55               # meters from the curb to bins and hydrants
_MAX_LOT_TREES = 12

_RESIDENTIAL = ("townhouse", "cottage", "apartment_slab", "apartment_tower", "mixed_use")
_BIKES = ("office_block", "glass_tower", "apartment_slab", "apartment_tower", "school", "hospital", "police_station",
          "supermarket", "mixed_use")
_PLANTERS = ("shopfront", "brick_commercial", "mixed_use", "office_block", "glass_tower", "hospital", "school",
             "police_station")


def plan_dressing(graph, blocks, zone_by_block: Dict[int, str], preset, seed, building_plans, placements,
                  sign_placements=(), parking_lot_specs=(), river=None, terrain_params=None) -> List[PropPlacement]:
    """The additional placements; `placements` are the ones already planned."""
    return _Dresser(graph, blocks, zone_by_block, preset, seed, building_plans, placements, sign_placements,
                    parking_lot_specs, river, terrain_params).run()


class _Lot:
    """The usable part of one block: an axis-aligned rectangle clear of the sidewalks."""

    def __init__(self, center, half_size, roads):
        self.roads = setback.roads_near(center, half_size, roads)
        hw, hh = setback.shrink_footprint_for_setback(center, half_size, self.roads, required=SIDEWALK_WIDTH + 0.35,
                                                      min_half_size=1.0)
        self.x0, self.x1 = center[0] - hw, center[0] + hw
        self.y0, self.y1 = center[1] - hh, center[1] + hh
        self.area = 4.0 * hw * hh


class _Dresser:
    def __init__(self, graph, blocks, zone_by_block, preset, seed, building_plans, placements, sign_placements,
                 parking_lot_specs, river, terrain_params):
        self.graph, self.blocks, self.zones, self.preset = graph, blocks, zone_by_block, preset
        self.plans, self.river, self.terrain = building_plans, river, terrain_params
        self.density = min(1.5, max(preset.prop_density, 0.05))
        self.rng = random.Random(f"procgen_maps:dressing:{seed}")
        self.roads = setback.roads_from_graph(graph, preset)
        self.lots_closed = [(s.cx - s.half_width, s.cy - s.half_depth, s.cx + s.half_width, s.cy + s.half_depth)
                            for s in parking_lot_specs or ()]
        self.grid = SpatialHashGrid(cell_size=4.0)
        for placement in placements:
            asset = library.get_asset(placement.asset_id)
            self.grid.insert(0, *placement.location[:2], asset.footprint_radius * placement.scale)
        for sign in sign_placements:
            self.grid.insert(0, *sign.location[:2], 0.35)
        self.result: List[PropPlacement] = []
        self.lifts: List[float] = []          # per placement: meters above the terrain

    def run(self):
        by_block = {plan.block_id: plan for plan in self.plans}
        for block in self.blocks:
            if self.zones.get(block.id) == "park":
                continue
            lot = _Lot(block.center, block.half_size, self.roads)
            plan = by_block.pop(block.id, None)
            if plan is None:
                self._empty_lot(lot)
            else:
                self._built_lot(lot, plan)
        for plan in by_block.values():              # houses outside the street grid
            x0, y0, x1, y1 = _bounds(plan)
            self._built_lot(_Lot(((x0 + x1) / 2.0, (y0 + y1) / 2.0), ((x1 - x0) / 2.0 + 5.0, (y1 - y0) / 2.0 + 5.0),
                                 self.roads), plan)
        self._streets()
        self._settle()
        return self.result

    # -- placing --

    def _put(self, asset_id, x, y, rotation=0.0, scale=1.0, lift=0.0, clearance=None, roads=None):
        """Place unless something is in the way. `clearance`: meters to keep from every road edge."""
        radius = library.get_asset(asset_id).footprint_radius * scale
        if self.grid.has_collision(x, y, radius):
            return False
        if any(x0 - radius < x < x1 + radius and y0 - radius < y < y1 + radius for x0, y0, x1, y1 in self.lots_closed):
            return False
        if self.river is not None and self.river.contains(x, y, self.river.bank_margin + radius):
            return False
        if clearance is not None and setback.road_clearance((x, y, x, y), roads) < clearance:
            return False
        self.grid.insert(0, x, y, radius)
        self.result.append(PropPlacement(asset_id, (x, y, 0.0), rotation, scale))
        self.lifts.append(lift)
        return True

    def _in_lot(self, lot, asset_id, x, y, rotation=0.0, scale=1.0, plan=None, clearance=SIDEWALK_WIDTH + 0.3):
        if plan is not None:
            radius = library.get_asset(asset_id).footprint_radius * scale
            x0, y0, x1, y1 = _bounds(plan)
            if math.hypot(max(x0 - x, 0.0, x - x1), max(y0 - y, 0.0, y - y1)) < radius:
                return False
        return self._put(asset_id, x, y, rotation, scale, clearance=clearance, roads=lot.roads)

    def _settle(self):
        """Planned heights on the smooth height field; generate_city moves
        everything onto the finished ground (generators/ground.py)."""
        if self.terrain is None or not self.result:
            return
        x, y = np.array([placement.location[:2] for placement in self.result]).T
        heights = terrain_gen.sample_world_height(x, y, self.terrain)
        for placement, lift, z in zip(self.result, self.lifts, heights.tolist()):
            placement.location = (*placement.location[:2], z + lift)

    # -- lots --

    def _hedges(self, lot, plan=None, gap=3.2):
        """A hedge around the lot with an entrance in the front; only where the yard is deep enough."""
        x0, y0, x1, y1 = lot.x0 + _HEDGE_INSET, lot.y0 + _HEDGE_INSET, lot.x1 - _HEDGE_INSET, lot.y1 - _HEDGE_INSET
        if plan is not None:
            bx0, by0, bx1, by1 = _bounds(plan)
            yards = (by0 - lot.y0, lot.x1 - bx1, lot.y1 - by1, bx0 - lot.x0)
        else:
            yards = (99.0,) * 4
        sides = (((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0)))
        for index, (((ax, ay), (bx, by)), yard) in enumerate(zip(sides, yards)):
            length = math.hypot(bx - ax, by - ay)
            if yard < _MIN_YARD or length < 3.0 * HEDGE_LENGTH:
                continue
            dx, dy = (bx - ax) / length, (by - ay) / length
            count = int((length - 0.7) / HEDGE_LENGTH)
            start = (length - count * HEDGE_LENGTH) / 2.0
            for i in range(count):
                along = start + (i + 0.5) * HEDGE_LENGTH
                if index == 0 and abs(along - length / 2.0) < gap / 2.0 + HEDGE_LENGTH * 0.4:
                    continue
                self._in_lot(lot, "hedge", ax + dx * along, ay + dy * along, math.atan2(dy, dx), plan=plan)

    def _scatter(self, lot, assets, count, scales, plan=None, margin=1.4):
        rng = self.rng
        for _ in range(count * 2):
            if count <= 0:
                break
            x, y = rng.uniform(lot.x0 + margin, lot.x1 - margin), rng.uniform(lot.y0 + margin, lot.y1 - margin)
            count -= self._in_lot(lot, rng.choice(assets), x, y, rng.uniform(0.0, math.tau), rng.uniform(*scales), plan)

    def _empty_lot(self, lot):
        """An unbuilt block becomes a grove, a garden with benches or a meadow with shrubs."""
        if lot.area < 40.0:
            return
        rng, trees = self.rng, library.tree_asset_ids()
        kind = rng.choices(("grove", "garden", "meadow"), (0.40, 0.35, 0.25))[0]
        size = lot.area * self.density
        if kind == "garden":
            self._hedges(lot)
            cx, cy = (lot.x0 + lot.x1) / 2.0, (lot.y0 + lot.y1) / 2.0
            for side in (-1.0, 1.0):
                # The bench's back is at its -Y side: it looks toward the middle.
                self._in_lot(lot, "bench", cx, cy + side * min(3.0, (lot.y1 - lot.y0) * 0.2), 0.0 if side < 0 else math.pi)
            self._scatter(lot, trees, min(5, int(size * 0.010) + 2), (0.9, 1.25), margin=2.6)
            self._scatter(lot, ["bush"], min(8, int(size * 0.010) + 2), (0.7, 1.1), margin=2.0)
        elif kind == "grove":
            self._scatter(lot, trees, min(_MAX_LOT_TREES, int(size * 0.022) + 2), (0.95, 1.4))
            self._scatter(lot, ["bush"], min(10, int(size * 0.014) + 1), (0.7, 1.2))
        else:
            self._scatter(lot, trees, rng.randint(0, 2), (1.0, 1.5))
            self._scatter(lot, ["bush"], min(7, int(size * 0.010) + 1), (0.6, 1.2))

    def _built_lot(self, lot, plan):
        """Yard around a house, planters and bikes in front of the entrance."""
        rng, key = self.rng, plan.facade.key
        x0, y0, x1, y1 = _bounds(plan)
        if key in _RESIDENTIAL:
            if rng.random() < 0.65:
                self._hedges(lot, plan)
            self._scatter(lot, library.tree_asset_ids(), rng.randint(0, 3), (0.8, 1.2), plan)
        for x, y, rotation in ((x0 - 0.95, y0, 0.0), (x1 + 0.95, y0, 0.0), (x0 - 0.95, y1, 0.0), (x1 + 0.95, y1, 0.0)):
            for _ in range(rng.randint(0, 2)):          # shrubs along the side walls, from the corners inward
                y += 1.7 if y < (y0 + y1) / 2.0 else -1.7
                self._in_lot(lot, "bush", x, y, rng.uniform(0.0, math.tau), rng.uniform(0.75, 1.0), plan)
        middle, front = (x0 + x1) / 2.0, y0
        near = SIDEWALK_WIDTH * 0.45                    # these may stand at the inner edge of the sidewalk
        if key in _PLANTERS:
            for side in (-1.0, 1.0):
                self._in_lot(lot, "planter", middle + side * 2.1, front - 0.65, 0.0, 1.0, plan, near)
        if key in _BIKES and x1 - x0 > 9.0 and rng.random() < 0.7:
            self._in_lot(lot, "bike_rack", middle + rng.choice((-1.0, 1.0)) * (x1 - x0) * 0.32, front - 1.3, 0.0, 1.0, plan, near)

    # -- streets --

    def _streets(self):
        """Bins next to the lamps, hydrants near the crossings."""
        graph, preset, rng = self.graph, self.preset, self.rng
        fans = node_fan_radii(graph, preset)
        lift = ROAD_LIFT + CURB_HEIGHT
        for a, b, street_class in graph.edges:
            if street_class == "country":
                continue
            (ax, ay), (bx, by) = graph.nodes[a], graph.nodes[b]
            length = math.hypot(bx - ax, by - ay)
            trim_a, trim_b = street_prop_trims(graph, a, b, fans)
            usable = length - trim_a - trim_b
            if usable < 6.0:
                continue
            dx, dy = (bx - ax) / length, (by - ay) / length
            width = preset.street_width_arterial if street_class == "arterial" else preset.street_width_local
            offset = width / 2.0 + _CURB_INSET
            for i in range(int(usable / _BIN_SPACING * self.density + rng.random())):
                along = trim_a + rng.uniform(1.0, usable - 1.0)
                self._put("trash_bin", ax + dx * along - dy * offset, ay + dy * along + dx * offset, 0.0, 1.0, lift)
            if rng.random() < _HYDRANT_CHANCE:
                along = trim_a + 1.5
                self._put("hydrant", ax + dx * along + dy * offset, ay + dy * along - dx * offset,
                          math.atan2(dy, dx) + math.pi, 1.0, lift)


def _bounds(plan):
    xs, ys = [p[0] for p in plan.footprint], [p[1] for p in plan.footprint]
    return min(xs), min(ys), max(xs), max(ys)
