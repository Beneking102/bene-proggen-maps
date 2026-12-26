"""Building shapes: from a rectangle on the lot to one or more `Mass`es.

A mass is a prism: one outline (plus a second, clockwise ring for an inner
courtyard) over some floors. Wings, courtyards, cut and rounded corners
change the outline; podiums, towers that step back and church towers are
several masses. Coordinates are the building's own: the origin in the
middle of its envelope, the street toward -y. The first edge of the first
mass is the front, where the doors are. Pure Python.
"""
import math
from dataclasses import dataclass, field, replace
from typing import List, Sequence, Tuple

from ...utils import polygon as poly
from ...utils.polygon import Point

Rect = Tuple[float, float, float, float]


@dataclass(frozen=True)
class Mass:
    """A prism. `rects` cover its outline, the main wing first: roofs, colliders and interiors use them."""
    rings: Tuple[Tuple[Point, ...], ...]
    rects: Tuple[Rect, ...]
    floors: int
    base: int = 0                 # the floor it starts on
    roof: str = ""                # overrides the building's roof shape
    carries: bool = False         # another mass stands on its roof


SHAPES = ("bar", "L", "U", "T", "court", "forecourt", "corner", "rounded", "octagon", "steps")
_WING = (9.0, 13.0)               # width of a wing
_YARD = 7.0                       # an inner yard is at least this wide


def rect_ring(rect: Rect) -> Tuple[Point, ...]:
    """The rectangle's corners, front edge first."""
    x0, y0, x1, y1 = rect
    return (x0, y0), (x1, y0), (x1, y1), (x0, y1)


def cut_corners(ring: Sequence[Point], corners, size: float, facets: int = 1) -> Tuple[Point, ...]:
    """Replace the given corners (indices) by a chamfer (one facet) or an
    arc of several. The first edge stays the first one."""
    result, tail = [], []
    count = len(ring)
    for i, (x, y) in enumerate(ring):
        if i not in corners:
            result.append((x, y))
            continue
        (px, py), (nx, ny) = ring[i - 1], ring[(i + 1) % count]
        before, after = math.hypot(px - x, py - y), math.hypot(nx - x, ny - y)
        reach = min(size, before * 0.45, after * 0.45)
        ax, ay, bx, by = (px - x) / before, (py - y) / before, (nx - x) / after, (ny - y) / after
        arc = []
        for k in range(facets + 1):
            turn = math.pi / 2.0 * k / facets
            u, v = reach * (1.0 - math.sin(turn)), reach * (1.0 - math.cos(turn))
            arc.append((x + ax * u + bx * v, y + ay * u + by * v))
        if i == 0:
            tail, arc = arc[:-1], arc[-1:]
        result += arc
    return tuple(result + tail)


def possible_shapes(width: float, depth: float, floors: int) -> List[str]:
    """The shapes that make sense on an envelope of this size."""
    found = ["bar"]
    if width >= 13.0 and depth >= 15.0:
        found += ["L", "T"]
    if width >= 2.0 * _WING[0] + _YARD and depth >= 16.0:
        found += ["U", "forecourt"]
        if depth >= 2.0 * _WING[0] + _YARD:
            found.append("court")
    if min(width, depth) >= 9.0:
        found += ["corner", "rounded"]
    if min(width, depth) >= 14.0:
        found.append("octagon")
    if min(width, depth) >= 14.0 and floors >= 8:
        found.append("steps")
    return found


def masses(shape: str, width: float, depth: float, floors: int, rng, bar_depth: float = 12.0,
           corner: int = 0) -> List[Mass]:
    """The masses of a building on an envelope of `width` x `depth` meters.
    `bar_depth`: how deep the front wing of a shape with wings is, and the
    most a plain bar uses of the envelope. `corner`: -1 / 1 if a second
    street runs along the left / right end, 0 if none."""
    x0, x1, y0, y1 = -width / 2.0, width / 2.0, -depth / 2.0, depth / 2.0
    wing = min(rng.uniform(*_WING), width * 0.42)
    bar = min(bar_depth, depth)
    d = y0 + min(rng.uniform(*_WING), bar_depth)
    side = corner or rng.choice((-1, 1))

    def flip(ring):
        """Mirror left and right, keeping the front edge first and the ring counter-clockwise."""
        turned = [(-x, y) for x, y in ring][::-1]
        return tuple(turned[-2:] + turned[:-2])

    if shape == "L":
        ring = ((x0, y0), (x1, y0), (x1, y1), (x1 - wing, y1), (x1 - wing, d), (x0, d))
        rects = ((x0, y0, x1, d), (x1 - wing, d, x1, y1))
        if side < 0:
            ring, rects = flip(ring), tuple((-b, a_y, -a, b_y) for a, a_y, b, b_y in rects)
        if corner and rng.random() < 0.6:
            ring = cut_corners(ring, (1 if side > 0 else 0,), rng.uniform(2.2, 3.4), rng.choice((1, 1, 4)))
        return [Mass((ring,), rects, floors)]
    if shape == "T":
        a, b = -wing / 2.0, wing / 2.0
        ring = ((x0, y0), (x1, y0), (x1, d), (b, d), (b, y1), (a, y1), (a, d), (x0, d))
        return [Mass((ring,), ((x0, y0, x1, d), (a, d, b, y1)), floors)]
    if shape in ("U", "forecourt"):
        wing = min(wing, (width - _YARD) / 2.0)
        ring = ((x0, y0), (x1, y0), (x1, y1), (x1 - wing, y1), (x1 - wing, d), (x0 + wing, d), (x0 + wing, y1), (x0, y1))
        rects = ((x0, y0, x1, d), (x0, d, x0 + wing, y1), (x1 - wing, d, x1, y1))
        if shape == "forecourt":             # the same building turned around: the yard opens to the street
            ring = tuple((-x, -y) for x, y in ring[4:] + ring[:4])
            rects = tuple((-b, -b_y, -a, -a_y) for a, a_y, b, b_y in rects)
        return [Mass((ring,), rects, floors)]
    if shape == "court":
        wing = min(wing, (width - _YARD) / 2.0, (depth - _YARD) / 2.0)
        inner = (x0 + wing, y0 + wing, x1 - wing, y1 - wing)
        rects = ((x0, y0, x1, inner[1]), (x0, inner[3], x1, y1), (x0, inner[1], inner[0], inner[3]),
                 (inner[2], inner[1], x1, inner[3]))
        ring = rect_ring((x0, y0, x1, y1))
        if corner and rng.random() < 0.6:
            ring = cut_corners(ring, (1 if side > 0 else 0,), rng.uniform(2.2, 3.4), rng.choice((1, 1, 4)))
        return [Mass((ring, rect_ring(inner)[::-1]), rects, floors)]
    if shape == "steps":
        return _steps((x0, y0, x1, min(y1, y0 + 34.0)), floors, rng)

    rect = (x0, y0, x1, y0 + bar)
    ring = rect_ring(rect)
    if shape == "corner":
        ring = cut_corners(ring, (1 if side > 0 else 0,), rng.uniform(2.0, 3.2), 1)
    elif shape == "rounded":
        corners = (0, 1, 2, 3) if floors > 6 or not corner else (1 if side > 0 else 0,)
        ring = cut_corners(ring, corners, min(width, bar) * rng.uniform(0.22, 0.42), 4 if min(width, bar) < 18.0 else 5)
    elif shape == "octagon":
        ring = cut_corners(ring, (0, 1, 2, 3), min(width, bar) * rng.uniform(0.24, 0.30), 1)
    return [Mass((ring,), (rect,), floors)]


def _steps(rect: Rect, floors: int, rng) -> List[Mass]:
    """A high-rise on a podium that steps back once or twice on its way up."""
    podium = max(2, min(5, round(floors * rng.uniform(0.12, 0.25))))
    result = [Mass((rect_ring(rect),), (rect,), podium, 0, "flat", True)]
    levels = [podium, floors]
    if floors - podium >= 14 and rng.random() < 0.6:
        levels.insert(1, podium + round((floors - podium) * rng.uniform(0.5, 0.75)))
    x0, y0, x1, y1 = rect
    style = rng.choice(("plain", "plain", "octagon", "rounded"))
    for low, high in zip(levels, levels[1:]):
        inset = min(rng.uniform(1.8, 3.6), (x1 - x0 - 10.0) / 2.0, (y1 - y0 - 10.0) / 2.0)
        if inset > 0.5:
            x0, y0, x1, y1 = x0 + inset, y0 + inset, x1 - inset, y1 - inset
        ring = rect_ring((x0, y0, x1, y1))
        if style != "plain":
            ring = cut_corners(ring, (0, 1, 2, 3), min(x1 - x0, y1 - y0) * 0.24, 1 if style == "octagon" else 4)
        result.append(Mass((ring,), ((x0, y0, x1, y1),), high - low, low, "flat", high < floors))
    return result


def church(width: float, depth: float, rng) -> List[Mass]:
    """A nave under a steep roof with a tower at its front."""
    tower = min(6.5, width * 0.45)
    y0, y1 = -depth / 2.0, depth / 2.0
    nave = min(width, 13.0) / 2.0
    front = y0 + tower * 0.75
    return [Mass((rect_ring((-tower / 2.0, y0, tower / 2.0, y0 + tower)),), ((-tower / 2.0, y0, tower / 2.0, y0 + tower),),
                 rng.randint(6, 8), 0, "spire"),
            Mass((rect_ring((-nave, front, nave, y1)),), ((-nave, front, nave, y1),), 3, 0, "gable")]


def town_hall(width: float, depth: float, floors: int, rng) -> List[Mass]:
    """A broad house with a clock tower riding on its roof."""
    rect = (-width / 2.0, -depth / 2.0, width / 2.0, depth / 2.0)
    half = min(2.6, depth * 0.2)
    y = rect[1] + half + 0.4
    return [Mass((rect_ring(rect),), (rect,), floors, 0, "hip"),
            Mass((rect_ring((-half, y - half, half, y + half)),), ((-half, y - half, half, y + half),), 3, floors, "spire")]


def with_floors(mass: Mass, floors: int) -> Mass:
    """The same mass with another height."""
    return replace(mass, floors=floors)


# --- filling an outline ------------------------------------------------------------------

def fill(mass: Mass) -> List[Tuple[Point, Point, Point, Point]]:
    """Quads that cover the mass's outline exactly (for a flat roof)."""
    ring = mass.rings[0]
    if len(mass.rings) > 1 or is_rectangular(mass):
        quads = [rect_ring(rect) for rect in mass.rects]
        if len(mass.rings) == 1 or len(ring) == 4:
            return quads
        # A courtyard block with a cut corner: the front strip is no rectangle.
        x0, _y0, _x1, y1 = mass.rects[0]
        return triangles(poly.clip(ring, (x0, y1), (0.0, -1.0))) + quads[1:]
    return triangles(ring)


def is_rectangular(mass: Mass) -> bool:
    """Whether the mass's rectangles cover its outline exactly (no cut corners)."""
    if len(mass.rings) > 1:
        return len(mass.rings[0]) == 4
    return abs(sum((x1 - x0) * (y1 - y0) for x0, y0, x1, y1 in mass.rects) - poly.area(mass.rings[0])) < 0.01


def triangles(ring: Sequence[Point]) -> List[Tuple[Point, Point, Point, Point]]:
    """Ear clipping. Each triangle comes as a quad with an extra point in
    the middle of its last edge, since building meshes only hold quads."""
    points = [p for i, p in enumerate(ring) if math.dist(p, ring[i - 1]) > 1e-6]
    result = []
    while len(points) >= 3:
        for i in range(len(points)):
            a, b, c = points[i - 1], points[i], points[(i + 1) % len(points)]
            turn = (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])
            if turn <= 1e-9:
                if turn > -1e-9:
                    del points[i]
                    break
                continue
            if any(_in_triangle(p, a, b, c) for p in points if p not in (a, b, c)):
                continue
            result.append((a, b, c, ((a[0] + c[0]) / 2.0, (a[1] + c[1]) / 2.0)))
            del points[i]
            break
        else:
            break
    return result


def _in_triangle(p, a, b, c) -> bool:
    return all((v[0] - u[0]) * (p[1] - u[1]) - (v[1] - u[1]) * (p[0] - u[0]) >= -1e-9 for u, v in ((a, b), (b, c), (c, a)))
