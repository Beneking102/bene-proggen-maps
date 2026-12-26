"""Countryside around the city: a country road out to the map edge and a
small village of cottages along it. Pure Python (planning only); the road
is ordinary `StreetSegment`s of class "country" that streets.py builds
without sidewalks, and the village is ordinary `BuildingPlan`s, so every
downstream stage (terrain pads, props keeping off buildings and roads,
signage, the validator) handles them without special cases.
"""
import math
import random
from typing import List, Tuple

from ...utils.polygon import Box, Path
from . import massing
from .buildings import FACADE_TYPES, BuildingPlan
from .layout import CityLayout, StreetSegment
from .setback import SETBACK_MARGIN, SIDEWALK_WIDTH

COUNTRY_CLASS = "country"
VILLAGE_BLOCK_ID_BASE = 100000      # village cottages' block ids, clear of every real block id
_ROAD_EDGE_MARGIN = 15.0            # meters the road stops short of the terrain edge
_ROAD_STUB = 24.0                   # meters the road leaves the city straight before it starts bending
_ROAD_BEND_RANGE = 0.3              # radians of heading drift per piece
_ROAD_PIECE_LENGTH = 70.0           # meters over which the heading drifts by at most that much
_ROAD_STEP = 8.0                    # meters between two points of the road
_VILLAGE_RANGE = (1.32, 1.8)        # x city radius: where along the road the cottages stand
_VILLAGE_SPACING = (17.0, 24.0)     # meters between cottages along the road
_COTTAGE_SIZE = ((8.0, 13.0), (7.0, 12.5))  # (width range, depth range) meters
_VILLAGE_YARD = (1.0, 4.5)          # meters between verge and house


def plan_country_road(layout: CityLayout, preset, rng: random.Random, world_half: float
                      ) -> List[StreetSegment]:
    """A road from the city's eastern edge to the map edge: it starts at
    the network's easternmost node, runs straight for
    `_ROAD_STUB` meters, then swings gently towards +x until `_ROAD_EDGE_MARGIN` from `world_half`. Returns the segments
    (class "country") to append to the layout, or [] when the map is not
    larger than the city."""
    if not layout.streets:
        return []
    points = {}
    for segment in layout.streets:
        for point in (segment.start, segment.end):
            points[point] = True
    exit_node = max(points, key=lambda p: (p[0] - 0.15 * abs(p[1]), p[1]))
    target_x = world_half - _ROAD_EDGE_MARGIN
    if target_x - exit_node[0] < _ROAD_STUB + 20.0:
        return []
    x, y = exit_node[0] + _ROAD_STUB, exit_node[1]
    points, heading, aim, left = [exit_node, (x, y)], 0.0, 0.0, 0.0
    while x < target_x - 1.0:
        if left <= 0.0:
            aim, left = max(-0.6, min(0.6, aim + rng.uniform(-2.0, 2.0) * _ROAD_BEND_RANGE)), _ROAD_PIECE_LENGTH
        heading += (aim - heading) * 0.22                       # eases into each bend
        step = min(_ROAD_STEP, (target_x - x) / max(math.cos(heading), 0.5))
        left -= step
        x = min(target_x, x + step * math.cos(heading))
        y = max(-target_x, min(target_x, y + step * math.sin(heading)))
        points.append((round(x, 3), round(y, 3)))
    if len(points) > 3 and math.dist(points[-1], points[-2]) < 2.0:
        del points[-2]
    next_id = max(s.id for s in layout.streets) + 1
    return [StreetSegment(next_id + k, a, b, COUNTRY_CLASS) for k, (a, b) in enumerate(zip(points, points[1:]))]


def country_road_points(layout: CityLayout) -> List[Tuple[float, float]]:
    """The country road's polyline (ordered from the city outwards)."""
    segments = [s for s in layout.streets if s.street_class == COUNTRY_CLASS]
    if not segments:
        return []
    points = [segments[0].start]
    for segment in segments:
        points.append(segment.end)
    return points


def plan_village(layout: CityLayout, preset, rng: random.Random) -> List[BuildingPlan]:
    """Cottages along the country road between `_VILLAGE_RANGE` x the city
    radius, alternating sides, each facing the road. Pure Python, unit-tested."""
    points = country_road_points(layout)
    cottage = next(f for f in FACADE_TYPES if f.key == "cottage")
    if len(points) < 2 or not preset.outskirts:
        return []
    road = Path(points)
    plans: List[BuildingPlan] = []
    lo, hi = _VILLAGE_RANGE[0] * layout.radius, _VILLAGE_RANGE[1] * layout.radius
    at, side = rng.uniform(*_VILLAGE_SPACING) * 0.5, 1.0
    placed: List[Box] = []
    while at < road.length:
        x, y, dx, dy = road.at(at)
        at += rng.uniform(*_VILLAGE_SPACING)
        if not lo <= math.hypot(x, y) <= hi:
            continue
        width, depth = rng.uniform(*_COTTAGE_SIZE[0]), rng.uniform(*_COTTAGE_SIZE[1])
        floors = 1 if rng.random() < 0.6 else 2
        shape = rng.choice([s for s in massing.possible_shapes(width + 5.0, depth + 5.0, floors) if s in ("bar", "L", "T")])
        masses = massing.masses(shape, width, depth, floors, rng, min(depth, 8.0))
        offset = preset.street_width_local / 2.0 + SIDEWALK_WIDTH + SETBACK_MARGIN + rng.uniform(*_VILLAGE_YARD) + depth / 2.0
        center = x - dy * side * offset, y + dx * side * offset
        # The front (-y) looks at the road: on its left side the house stands with its x along the road.
        angle = math.atan2(dy, dx) + (0.0 if side > 0.0 else math.pi)
        side = -side
        box = Box(*center, width / 2.0 + 1.0, depth / 2.0 + 1.0, angle)
        if any(box.overlaps(other) for other in placed):
            continue
        placed.append(box)
        uid = VILLAGE_BLOCK_ID_BASE + len(plans)
        plans.append(BuildingPlan.shaped(uid, center, angle, masses, 3.0, cottage, rng.uniform(0.0, 1.0)))
    return plans
