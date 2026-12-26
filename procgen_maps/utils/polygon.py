"""Plane geometry for streets, blocks, lots and turned buildings.

Pure Python on (x, y) tuples, no bpy. Polygons are lists of points,
counter-clockwise, without a repeated last point. A `Box` is a rectangle
with a direction: what a building wing, a parking lot or a collider is.
"""
import bisect
import math
from typing import List, NamedTuple, Sequence, Tuple

Point = Tuple[float, float]


def area(polygon: Sequence[Point]) -> float:
    """Signed area, positive when counter-clockwise."""
    total = 0.0
    for (ax, ay), (bx, by) in zip(polygon, list(polygon[1:]) + [polygon[0]]):
        total += ax * by - bx * ay
    return total / 2.0


def centroid(polygon: Sequence[Point]) -> Point:
    """Center of gravity of the surface (the mean corner for a degenerate polygon)."""
    total = cx = cy = 0.0
    ox, oy = polygon[0]           # relative to a corner: exact enough far from the origin
    for (ax, ay), (bx, by) in zip(polygon, list(polygon[1:]) + [polygon[0]]):
        ax, ay, bx, by = ax - ox, ay - oy, bx - ox, by - oy
        cross = ax * by - bx * ay
        total += cross
        cx += (ax + bx) * cross
        cy += (ay + by) * cross
    if abs(total) < 1e-9:
        return sum(p[0] for p in polygon) / len(polygon), sum(p[1] for p in polygon) / len(polygon)
    return ox + cx / (3.0 * total), oy + cy / (3.0 * total)


def bounds(points: Sequence[Point]) -> Tuple[float, float, float, float]:
    """(min x, min y, max x, max y)."""
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def contains(polygon: Sequence[Point], x: float, y: float) -> bool:
    """Whether the point lies inside (even-odd rule)."""
    inside = False
    ax, ay = polygon[-1]
    for bx, by in polygon:
        if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
            inside = not inside
        ax, ay = bx, by
    return inside


def segment_distance(px, py, ax, ay, bx, by) -> float:
    """Distance of the point p from the segment a-b."""
    dx, dy = bx - ax, by - ay
    length_sq = dx * dx + dy * dy
    if length_sq <= 1e-12:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length_sq))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def edge_distance(polygon: Sequence[Point], x: float, y: float) -> float:
    """Distance from the point to the polygon's outline; negative outside."""
    best = math.inf
    ax, ay = polygon[-1]
    for bx, by in polygon:
        best = min(best, segment_distance(x, y, ax, ay, bx, by))
        ax, ay = bx, by
    return best if contains(polygon, x, y) else -best


def simplify(polygon: Sequence[Point], tolerance=0.05) -> List[Point]:
    """Drop repeated corners and corners on the straight line between their neighbours."""
    points = list(polygon)
    changed = True
    while changed and len(points) > 3:
        changed = False
        for i in range(len(points)):
            before, here, after = points[i - 1], points[i], points[(i + 1) % len(points)]
            if math.dist(before, here) < 1e-6 or segment_distance(*here, *before, *after) < tolerance:
                del points[i]
                changed = True
                break
    return points


def simplify_path(points: Sequence[Point], tolerance=0.05) -> List[Point]:
    """An open polyline without the points that lie within `tolerance` of the
    straight line past them (Douglas-Peucker)."""
    if len(points) < 3:
        return list(points)
    a, b = points[0], points[-1]
    far = max(range(1, len(points) - 1), key=lambda i: segment_distance(*points[i], *a, *b))
    if segment_distance(*points[far], *a, *b) <= tolerance:
        return [a, b]
    return simplify_path(points[:far + 1], tolerance)[:-1] + simplify_path(points[far:], tolerance)


def clip(polygon: Sequence[Point], point: Point, normal: Point) -> List[Point]:
    """The part of the polygon on the side of the line through `point` that `normal` points to."""
    result = []
    count = len(polygon)
    distances = [(x - point[0]) * normal[0] + (y - point[1]) * normal[1] for x, y in polygon]
    for i in range(count):
        j = (i + 1) % count
        if distances[i] >= 0.0:
            result.append(polygon[i])
        if (distances[i] > 0.0) != (distances[j] > 0.0) and distances[i] != distances[j]:
            t = distances[i] / (distances[i] - distances[j])
            if 0.0 < t < 1.0:
                (ax, ay), (bx, by) = polygon[i], polygon[j]
                result.append((ax + (bx - ax) * t, ay + (by - ay) * t))
    return result if len(result) >= 3 else []


def line_intersection(p, d, q, e):
    """Intersection of the lines p + s*d and q + t*e, or None if they are parallel."""
    denominator = d[0] * e[1] - d[1] * e[0]
    if abs(denominator) < 1e-9:
        return None
    s = ((q[0] - p[0]) * e[1] - (q[1] - p[1]) * e[0]) / denominator
    return p[0] + d[0] * s, p[1] + d[1] * s


def inset(polygon: Sequence[Point], distances: Sequence[float]) -> List[Point]:
    """Move edge i (corner i to i + 1) inward by `distances[i]`.

    Edges too short to survive are dropped one by one, shortest-lived first,
    and their neighbours meet instead. Where the distance changes along a
    nearly straight stretch the result gets a step. Returns [] when nothing
    is left."""
    edges = []
    count = len(polygon)
    for i in range(count):
        (ax, ay), (bx, by) = polygon[i], polygon[(i + 1) % count]
        length = math.hypot(bx - ax, by - ay)
        if length < 1e-6:
            continue
        dx, dy = (bx - ax) / length, (by - ay) / length
        offset = distances[i]
        edges.append(((ax - dy * offset, ay + dx * offset), (dx, dy), (bx - dy * offset, by + dx * offset)))
    stepped = []
    for edge, following in zip(edges, edges[1:] + edges[:1]):
        stepped.append(edge)
        (ax, ay), (bx, by) = edge[2], following[0]
        gap = math.hypot(bx - ax, by - ay)
        turn = edge[1][0] * following[1][1] - edge[1][1] * following[1][0]
        if gap > 0.3 and abs(turn) < 0.35 and edge[1][0] * following[1][0] + edge[1][1] * following[1][1] > 0.0 \
                and abs((bx - ax) * edge[1][0] + (by - ay) * edge[1][1]) < 0.4 * gap:
            stepped.append((edge[2], ((bx - ax) / gap, (by - ay) / gap), following[0]))
    edges = stepped
    while len(edges) >= 3:
        corners = []
        for i, (_start, direction, end) in enumerate(edges):
            following = edges[(i + 1) % len(edges)]
            turn = direction[0] * following[1][1] - direction[1] * following[1][0]
            corner = line_intersection(end, direction, following[0], following[1]) if abs(turn) > 0.02 else None
            if corner is None:
                corner = ((end[0] + following[0][0]) / 2.0, (end[1] + following[0][1]) / 2.0)
            corners.append(corner)                      # between edge i and i + 1
        worst, worst_length = None, 0.05
        for i, (_start, direction, _end) in enumerate(edges):
            a, b = corners[i - 1], corners[i]
            length = (b[0] - a[0]) * direction[0] + (b[1] - a[1]) * direction[1]
            if length < worst_length:
                worst, worst_length = i, length
        if worst is None:
            result = corners[-1:] + corners[:-1]
            return result if area(result) > 0.0 and is_simple(result) else []
        del edges[worst]
    return []


def is_simple(polygon: Sequence[Point]) -> bool:
    """Whether no two edges cross each other."""
    count = len(polygon)
    for i in range(count):
        a, b = polygon[i], polygon[(i + 1) % count]
        for j in range(i + 2, count):
            if i == 0 and j == count - 1:
                continue
            if segments_cross(a, b, polygon[j], polygon[(j + 1) % count]):
                return False
    return True


def segments_cross(a, b, c, d) -> bool:
    """Whether the open segments a-b and c-d cross in one point."""
    def side(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    return side(a, b, c) * side(a, b, d) < 0.0 and side(c, d, a) * side(c, d, b) < 0.0


def offset_path(points: Sequence[Point], offset: float) -> List[Point]:
    """The polyline shifted `offset` meters to its left, mitred at every bend."""
    result = []
    normals = []
    for (ax, ay), (bx, by) in zip(points, points[1:]):
        length = math.hypot(bx - ax, by - ay) or 1.0
        normals.append((-(by - ay) / length, (bx - ax) / length))
    for i, (x, y) in enumerate(points):
        first, second = normals[max(0, i - 1)], normals[min(i, len(normals) - 1)]
        mx, my = first[0] + second[0], first[1] + second[1]
        scale = 2.0 / max(mx * mx + my * my, 0.5)      # 1 / cos of half the bend, at most 2
        result.append((x + mx * scale * offset, y + my * scale * offset))
    return result


def path_length(points: Sequence[Point]) -> float:
    """Length of a polyline."""
    return sum(math.dist(a, b) for a, b in zip(points, points[1:]))


class Path:
    """A polyline measured by the distance along it."""

    def __init__(self, points: Sequence[Point]):
        self.points = [tuple(p) for p in points]
        self.starts = [0.0]
        for a, b in zip(self.points, self.points[1:]):
            self.starts.append(self.starts[-1] + math.dist(a, b))
        self.length = self.starts[-1]

    def at(self, along: float):
        """(x, y, dx, dy): the point `along` meters from the start and the direction there."""
        i = min(max(bisect.bisect_right(self.starts, along) - 1, 0), len(self.points) - 2)
        (ax, ay), (bx, by) = self.points[i], self.points[i + 1]
        length = (self.starts[i + 1] - self.starts[i]) or 1.0
        dx, dy = (bx - ax) / length, (by - ay) / length
        rest = along - self.starts[i]
        return ax + dx * rest, ay + dy * rest, dx, dy


# --- turned rectangles ---------------------------------------------------------------

class Box(NamedTuple):
    """A rectangle turned by `angle` around its center."""
    cx: float
    cy: float
    half_x: float
    half_y: float
    angle: float = 0.0

    @property
    def axes(self):
        """The unit vectors of its own x and y direction."""
        c, s = math.cos(self.angle), math.sin(self.angle)
        return (c, s), (-s, c)

    @property
    def corners(self) -> List[Point]:
        """The four corners, counter-clockwise from (-x, -y)."""
        return [self.world(sx * self.half_x, sy * self.half_y) for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))]

    @property
    def radius(self) -> float:
        """Half the diagonal."""
        return math.hypot(self.half_x, self.half_y)

    def world(self, x: float, y: float) -> Point:
        """A point given in the box's own directions, relative to its center."""
        c, s = math.cos(self.angle), math.sin(self.angle)
        return self.cx + c * x - s * y, self.cy + s * x + c * y

    def local(self, x: float, y: float) -> Point:
        """A world point in the box's own directions, relative to its center."""
        c, s = math.cos(self.angle), math.sin(self.angle)
        x, y = x - self.cx, y - self.cy
        return c * x + s * y, -s * x + c * y

    def distance(self, x: float, y: float) -> float:
        """Distance from the point to the box, 0 inside."""
        x, y = self.local(x, y)
        return math.hypot(max(abs(x) - self.half_x, 0.0), max(abs(y) - self.half_y, 0.0))

    def grown(self, margin: float) -> "Box":
        """The same box, `margin` meters larger on every side."""
        return self._replace(half_x=self.half_x + margin, half_y=self.half_y + margin)

    def overlaps(self, other: "Box", eps: float = 0.0) -> bool:
        """Whether two boxes overlap by more than `eps` meters (separating axes)."""
        dx, dy = other.cx - self.cx, other.cy - self.cy
        mine, theirs = self.axes, other.axes
        for ax, ay in mine + theirs:
            reach = (self.half_x * abs(mine[0][0] * ax + mine[0][1] * ay) + self.half_y * abs(mine[1][0] * ax + mine[1][1] * ay)
                     + other.half_x * abs(theirs[0][0] * ax + theirs[0][1] * ay)
                     + other.half_y * abs(theirs[1][0] * ax + theirs[1][1] * ay))
            if abs(dx * ax + dy * ay) >= reach - eps:
                return False
        return True


def box_from_rect(rect) -> Box:
    """An axis-aligned (min x, min y, max x, max y) as a Box."""
    x0, y0, x1, y1 = rect
    return Box((x0 + x1) / 2.0, (y0 + y1) / 2.0, (x1 - x0) / 2.0, (y1 - y0) / 2.0)


def smallest_box(polygon: Sequence[Point]) -> Box:
    """The box of the smallest area around the polygon, its x direction along the longer side."""
    best = None
    for (ax, ay), (bx, by) in zip(polygon, list(polygon[1:]) + [polygon[0]]):
        if math.hypot(bx - ax, by - ay) < 1e-6:
            continue
        angle = math.atan2(by - ay, bx - ax)
        c, s = math.cos(angle), math.sin(angle)
        us = [c * x + s * y for x, y in polygon]
        vs = [-s * x + c * y for x, y in polygon]
        u0, u1, v0, v1 = min(us), max(us), min(vs), max(vs)
        size = (u1 - u0) * (v1 - v0)
        if best is None or size < best[0] - 1e-9:
            u, v = (u0 + u1) / 2.0, (v0 + v1) / 2.0
            best = (size, Box(c * u - s * v, s * u + c * v, (u1 - u0) / 2.0, (v1 - v0) / 2.0, angle))
    box = best[1]
    if box.half_y > box.half_x:
        box = Box(box.cx, box.cy, box.half_y, box.half_x, box.angle + math.pi / 2.0)
    return box


class BoxIndex:
    """Boxes in coarse cells: which ones may touch a circle?"""

    def __init__(self, boxes=(), cell: float = 24.0):
        self.cell = cell
        self.boxes: List[Box] = []
        self._cells = {}
        for box in boxes:
            self.add(box)

    def add(self, box: Box):
        """Register one more box."""
        index = len(self.boxes)
        self.boxes.append(box)
        x0, y0, x1, y1 = bounds(box.corners)
        for key in self._keys(x0, y0, x1, y1):
            self._cells.setdefault(key, []).append(index)

    def _keys(self, x0, y0, x1, y1):
        cell = self.cell
        return [(i, j) for i in range(math.floor(x0 / cell), math.floor(x1 / cell) + 1)
                for j in range(math.floor(y0 / cell), math.floor(y1 / cell) + 1)]

    def near(self, x: float, y: float, radius: float = 0.0) -> List[int]:
        """Indices of the boxes whose cells the circle reaches."""
        keys = self._keys(x - radius, y - radius, x + radius, y + radius)
        if len(keys) == 1:
            return self._cells.get(keys[0], [])
        return sorted({index for key in keys for index in self._cells.get(key, ())})

    def hits(self, x: float, y: float, radius: float = 0.0) -> bool:
        """Whether a circle touches any box."""
        return any(self.boxes[i].distance(x, y) < radius or self.boxes[i].distance(x, y) == 0.0
                   for i in self.near(x, y, radius))
