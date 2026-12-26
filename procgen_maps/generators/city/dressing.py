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
from ...utils import polygon as poly
from ...utils.polygon import BoxIndex
from ...utils.spatial import SpatialHashGrid
from .. import terrain as terrain_gen
from . import setback
from .lots import Lot
from .props import PropPlacement, walk_streets
from .setback import SIDEWALK_WIDTH
from .streets import CURB_HEIGHT, ROAD_LIFT

HEDGE_LENGTH = 2.0
_HEDGE_INSET = 0.55              # meters from the lot's edge to the middle of a hedge
_MIN_YARD = 1.5                  # meters between the middle of a hedge and a wall
_BIN_SPACING = 55.0              # meters of street per trash bin
_HYDRANT_CHANCE = 0.35           # per street
_CURB_INSET = 0.55               # meters from the curb to bins and hydrants
_MAX_LOT_TREES = 12

_RESIDENTIAL = ("townhouse", "cottage", "apartment_slab", "apartment_tower", "mixed_use")
_BIKES = ("office_block", "glass_tower", "apartment_slab", "apartment_tower", "school", "hospital", "police_station",
          "supermarket", "mixed_use")
_PLANTERS = ("shopfront", "brick_commercial", "mixed_use", "office_block", "glass_tower", "hospital", "school",
             "police_station")


def plan_dressing(graph, lots, zone_by_block: Dict[int, str], preset, seed, building_plans, placements,
                  sign_placements=(), parking_lot_specs=(), river=None, terrain_params=None) -> List[PropPlacement]:
    """The additional placements; `placements` are the ones already planned."""
    return _Dresser(graph, lots, zone_by_block, preset, seed, building_plans, placements, sign_placements,
                    parking_lot_specs, river, terrain_params).run()


class _Dresser:
    def __init__(self, graph, lots, zone_by_block, preset, seed, building_plans, placements, sign_placements,
                 parking_lot_specs, river, terrain_params):
        self.graph, self.lots, self.zones, self.preset = graph, lots, zone_by_block, preset
        self.plans, self.river, self.terrain = building_plans, river, terrain_params
        self.density = min(1.5, max(preset.prop_density, 0.05))
        self.rng = random.Random(f"procgen_maps:dressing:{seed}")
        self.roads = setback.Roads(graph, preset)
        self.closed = BoxIndex([box for plan in building_plans for box in plan.boxes] + [spec.box for spec in parking_lot_specs or ()])
        self.grid = SpatialHashGrid(cell_size=4.0)
        for placement in placements:
            asset = library.get_asset(placement.asset_id)
            self.grid.insert(0, *placement.location[:2], asset.footprint_radius * placement.scale)
        for sign in sign_placements:
            self.grid.insert(0, *sign.location[:2], 0.35)
        self.result: List[PropPlacement] = []
        self.lifts: List[float] = []          # per placement: meters above the terrain

    def run(self):
        by_lot = {plan.uid: plan for plan in self.plans}
        for lot in self.lots:
            if self.zones.get(lot.block_id) == "park":
                continue
            plan = by_lot.pop(lot.id, None)
            if plan is None:
                self._empty_lot(lot)
            else:
                self._built_lot(lot, plan)
        for plan in by_lot.values():              # houses outside the street grid get a lot of their own
            box = poly.Box(*plan.center, 0.0, 0.0, plan.angle)
            x0, y0, x1, y1 = plan.extent
            corners = [box.world(x, y) for x, y in ((x0 - 4.0, y0 - 1.5), (x1 + 4.0, y0 - 1.5), (x1 + 4.0, y1 + 7.0), (x0 - 4.0, y1 + 7.0))]
            self._built_lot(Lot(plan.uid, plan.block_id, corners, [corners[:2]]), plan)
        self._streets()
        self._settle()
        return self.result

    # -- placing --

    def _put(self, asset_id, x, y, rotation=0.0, scale=1.0, lift=0.0):
        """Place unless something is in the way."""
        radius = library.get_asset(asset_id).footprint_radius * scale
        if self.grid.has_collision(x, y, radius) or self.closed.hits(x, y, radius):
            return False
        if self.river is not None and self.river.contains(x, y, self.river.bank_margin + radius):
            return False
        if self.roads.clearance(x, y) < 0.3:
            return False
        self.grid.insert(0, x, y, radius)
        self.result.append(PropPlacement(asset_id, (x, y, 0.0), rotation, scale))
        self.lifts.append(lift)
        return True

    def _in_lot(self, lot, asset_id, x, y, rotation=0.0, scale=1.0, margin=0.3):
        """Place at least `margin` meters inside the lot."""
        if poly.edge_distance(lot.polygon, x, y) < margin:
            return False
        if lot.id >= 100000 and self.roads.clearance(x, y) < SIDEWALK_WIDTH:
            return False                          # a house out in the country: its lot is only a guess
        return self._put(asset_id, x, y, rotation, scale)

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
        """A hedge along the lot's boundary, with an entrance toward the street, wherever the yard is deep enough."""
        line = poly.inset(lot.polygon, [_HEDGE_INSET] * len(lot.polygon))
        if not line:
            return
        entrance = None
        if plan is not None:
            (ax, ay), (bx, by) = plan.front
            entrance = plan.frame.world((ax + bx) / 2.0, (ay + by) / 2.0)
        elif lot.fronts:
            entrance = poly.Path(lot.fronts[0]).at(poly.path_length(lot.fronts[0]) / 2.0)[:2]
        outline = poly.Path(line + line[:1])
        if entrance is not None:                  # the gap lies where the boundary is closest to the door
            door = min((outline.length * k / 200.0 for k in range(200)), key=lambda at: math.dist(outline.at(at)[:2], entrance))
        for (ax, ay), (bx, by), start in zip(line, line[1:] + line[:1], outline.starts):
            length = math.hypot(bx - ax, by - ay)
            count = int((length - 0.4) / HEDGE_LENGTH)
            if count < 1:
                continue
            dx, dy = (bx - ax) / length, (by - ay) / length
            first = (length - count * HEDGE_LENGTH) / 2.0
            for i in range(count):
                along = first + (i + 0.5) * HEDGE_LENGTH
                if entrance is not None and abs(math.remainder(start + along - door, outline.length)) < gap / 2.0 + HEDGE_LENGTH * 0.4:
                    continue
                x, y = ax + dx * along, ay + dy * along
                if self.closed.hits(x, y, _MIN_YARD):
                    continue
                self._in_lot(lot, "hedge", x, y, math.atan2(dy, dx))

    def _scatter(self, lot, assets, count, scales, margin=1.4):
        rng = self.rng
        x0, y0, x1, y1 = poly.bounds(lot.polygon)
        for _ in range(count * 3):
            if count <= 0:
                break
            x, y = rng.uniform(x0, x1), rng.uniform(y0, y1)
            count -= self._in_lot(lot, rng.choice(assets), x, y, rng.uniform(0.0, math.tau), rng.uniform(*scales), margin)

    def _empty_lot(self, lot):
        """An unbuilt lot becomes a grove, a garden with benches or a meadow with shrubs."""
        if lot.area < 40.0:
            return
        rng, trees = self.rng, library.tree_asset_ids()
        kind = rng.choices(("grove", "garden", "meadow"), (0.40, 0.35, 0.25))[0]
        size = lot.area * self.density
        if kind == "garden":
            self._hedges(lot)
            box = poly.smallest_box(lot.polygon)
            for side in (-1.0, 1.0):
                # The bench's back is at its -Y side: it looks toward the middle.
                self._in_lot(lot, "bench", *box.world(0.0, side * min(3.0, box.half_y * 0.4)), box.angle + (0.0 if side < 0 else math.pi))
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
        rng, key, frame = self.rng, plan.facade.key, plan.frame
        x0, y0, x1, y1 = plan.extent

        def beside(asset_id, x, y, scale=1.0, margin=0.3):
            """Place at a point given in the building's own coordinates."""
            return self._in_lot(lot, asset_id, *frame.world(x, y), plan.angle, scale, margin)

        if key in _RESIDENTIAL or key == "church":
            if rng.random() < 0.65:
                self._hedges(lot, plan)
            yard = max(0.0, lot.area - sum(4.0 * box.half_x * box.half_y for box in plan.boxes))
            self._scatter(lot, library.tree_asset_ids(), min(8, rng.randint(0, 3) + int(yard * 0.006)), (0.8, 1.2))
            self._scatter(lot, ["bush"], min(6, int(yard * 0.008)), (0.6, 1.0))
        for x, y, way in ((x0 - 0.95, y0, 1.7), (x1 + 0.95, y0, 1.7), (x0 - 0.95, y1, -1.7), (x1 + 0.95, y1, -1.7)):
            for k in range(rng.randint(0, 2)):          # shrubs along the side walls, from the corners inward
                beside("bush", x, y + way * (k + 1), rng.uniform(0.75, 1.0))
        (ax, front), (bx, _by) = plan.front
        middle = (ax + bx) / 2.0
        if key in _PLANTERS:                            # these may stand right at the sidewalk
            for side in (-1.0, 1.0):
                beside("planter", middle + side * 2.1, front - 0.65, 1.0, -0.9)
        if key in _BIKES and bx - ax > 9.0 and rng.random() < 0.7:
            beside("bike_rack", middle + rng.choice((-1.0, 1.0)) * (bx - ax) * 0.32, front - 1.3, 1.0, -0.9)

    # -- streets --

    def _streets(self):
        """Bins next to the lamps, hydrants near the crossings."""
        rng = self.rng
        lift = ROAD_LIFT + CURB_HEIGHT
        for ribbon, width, trim_a, trim_b, _street in walk_streets(self.graph, self.preset):
            usable = ribbon.length - trim_a - trim_b
            if usable < 6.0:
                continue
            offset = width / 2.0 + _CURB_INSET
            for _ in range(int(usable / _BIN_SPACING * self.density + rng.random())):
                self._put("trash_bin", *ribbon.point(trim_a + rng.uniform(1.0, usable - 1.0), offset), 0.0, 1.0, lift)
            if rng.random() < _HYDRANT_CHANCE:
                dx, dy = ribbon.direction(trim_a + 1.5)
                self._put("hydrant", *ribbon.point(trim_a + 1.5, -offset), math.atan2(dy, dx) + math.pi, 1.0, lift)
