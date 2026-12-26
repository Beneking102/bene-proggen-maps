"""Distances between buildings and streets.

The layout already cuts the blocks back to the inner edge of the sidewalk,
so a building that stays on its lot keeps clear of the road. The helpers
here check that for turned rectangles and for points, for what stands
outside the blocks (the village, wild trees) and for the validator.

Everything here is plain math on tuples so it is pytest-covered without
Blender (see ARCHITECTURE.md's PP/BPY split).
"""
import math
from collections import defaultdict
from typing import Iterable, List, Sequence, Tuple

from ...utils.polygon import Box, bounds

SIDEWALK_WIDTH = 2.0      # meters; must match streets.py's sidewalk strip
SETBACK_MARGIN = 0.6      # meters of grass/kerb between sidewalk and wall


def _point_segment_distance(px, py, ax, ay, bx, by) -> float:
    dx, dy = bx - ax, by - ay
    length_sq = dx * dx + dy * dy
    if length_sq <= 1e-12:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length_sq))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _point_rect_distance(px, py, min_x, min_y, max_x, max_y) -> float:
    dx = max(min_x - px, 0.0, px - max_x)
    dy = max(min_y - py, 0.0, py - max_y)
    return math.hypot(dx, dy)


def _segment_intersects_rect(ax, ay, bx, by, min_x, min_y, max_x, max_y) -> bool:
    """Liang-Barsky clip test: does the segment a-b touch the rectangle?"""
    dx, dy = bx - ax, by - ay
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, ax - min_x), (dx, max_x - ax), (-dy, ay - min_y), (dy, max_y - ay)):
        if abs(p) < 1e-12:
            if q < 0:
                return False
            continue
        t = q / p
        if p < 0:
            if t > t1:
                return False
            t0 = max(t0, t)
        else:
            if t < t0:
                return False
            t1 = min(t1, t)
    return t0 <= t1


def rect_segment_distance(rect: Tuple[float, float, float, float],
                          segment: Tuple[float, float, float, float]) -> float:
    """Shortest distance between an axis-aligned rectangle (min_x, min_y,
    max_x, max_y) and a line segment (ax, ay, bx, by); 0 if they touch.
    Both shapes are convex, so when disjoint the minimum is attained at a
    vertex of one of them - checking the 4 corners against the segment and
    the 2 endpoints against the rectangle is exact, not an approximation."""
    min_x, min_y, max_x, max_y = rect
    ax, ay, bx, by = segment
    if _segment_intersects_rect(ax, ay, bx, by, min_x, min_y, max_x, max_y):
        return 0.0
    best = min(_point_rect_distance(ax, ay, *rect), _point_rect_distance(bx, by, *rect))
    for (cx, cy) in ((min_x, min_y), (max_x, min_y), (max_x, max_y), (min_x, max_y)):
        best = min(best, _point_segment_distance(cx, cy, ax, ay, bx, by))
    return best


def road_clearance(box: Box, roads: Iterable[Tuple[float, float, float, float, float]]) -> float:
    """Meters between the box and the nearest road's *edge*, negative when
    it stands on the asphalt; +inf without roads. `roads` are
    (ax, ay, bx, by, width) tuples."""
    best = math.inf
    rect = (-box.half_x, -box.half_y, box.half_x, box.half_y)
    reach = box.radius
    for (ax, ay, bx, by, width) in roads:
        # The gap to the circle around the box is a lower bound: most roads of a big city drop out here.
        if _point_segment_distance(box.cx, box.cy, ax, ay, bx, by) - reach - width / 2.0 >= best:
            continue
        best = min(best, rect_segment_distance(rect, (*box.local(ax, ay), *box.local(bx, by))) - width / 2.0)
    return best


def points_road_clearance(points, roads):
    """road_clearance for many points at once: (n,) meters to the nearest
    road edge, +inf without roads."""
    import numpy as np

    points = np.asarray(points, dtype=np.float64).reshape(-1, 2)
    best = np.full(len(points), np.inf)
    for (ax, ay, bx, by, width) in roads:
        dx, dy = bx - ax, by - ay
        along = ((points[:, 0] - ax) * dx + (points[:, 1] - ay) * dy) / max(dx * dx + dy * dy, 1e-12)
        along = np.clip(along, 0.0, 1.0)
        distance = np.hypot(points[:, 0] - ax - dx * along, points[:, 1] - ay - dy * along)
        np.minimum(best, distance - width / 2.0, out=best)
    return best


def roads_from_graph(graph, preset) -> List[Tuple[float, float, float, float, float]]:
    """Flatten a streets.StreetGraph into (ax, ay, bx, by, width) tuples."""
    roads = []
    for (a, b, street_class) in graph.edges:
        width = preset.street_width_arterial if street_class == "arterial" else preset.street_width_local
        (ax, ay), (bx, by) = graph.nodes[a], graph.nodes[b]
        roads.append((ax, ay, bx, by, width))
    return roads


class Roads:
    """All roads of a street graph, bucketed into cells so a query only
    visits the ones nearby (a Metropole has ~900 pieces and ~10,000 props).
    Clearances are exact up to `REACH` meters; anything farther is reported
    as some larger number or +inf."""

    REACH = 4.0

    def __init__(self, graph, preset, cell: float = 24.0):
        self.segments = roads_from_graph(graph, preset)
        self._cell = cell
        self._cells = defaultdict(list)
        for road in self.segments:
            ax, ay, bx, by, width = road
            pad = width / 2.0 + self.REACH
            for key in self._keys(min(ax, bx) - pad, min(ay, by) - pad, max(ax, bx) + pad, max(ay, by) + pad):
                self._cells[key].append(road)

    def _keys(self, x0, y0, x1, y1):
        cell = self._cell
        return [(i, j) for i in range(math.floor(x0 / cell), math.floor(x1 / cell) + 1)
                for j in range(math.floor(y0 / cell), math.floor(y1 / cell) + 1)]

    def clearance(self, x: float, y: float) -> float:
        """Meters from the point to the nearest asphalt, negative on it."""
        near = self._cells.get((math.floor(x / self._cell), math.floor(y / self._cell)), ())
        return min((_point_segment_distance(x, y, ax, ay, bx, by) - width / 2.0 for ax, ay, bx, by, width in near), default=math.inf)

    def box_clearance(self, box: Box) -> float:
        """Meters from the box to the nearest asphalt, negative on it."""
        return road_clearance(box, {road for key in self._keys(*bounds(box.corners)) for road in self._cells.get(key, ())})
