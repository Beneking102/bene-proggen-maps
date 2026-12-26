"""Building lots: city blocks cut into plots that each face a street.

`divide_blocks` halves a block across its longer side again and again, as
long as every piece keeps a street front (the usual way real blocks get
parcelled). `Site` is a lot seen from the street: x along the front, y
into the depth; `Site.envelope` finds the largest upright rectangle that
fits, which massing.py then fills with a building. Pure Python.
"""
import math
from dataclasses import dataclass
from typing import List, NamedTuple, Optional, Sequence, Tuple

from ...utils import polygon as poly
from ...utils.polygon import Point

_DEPTH = 1.35                   # a lot's usual depth, x its width
_SPLIT_JITTER = 0.09
_CORNER_TURN = math.radians(35.0)


@dataclass
class Lot:
    """One plot: its polygon and the sides that face a street, longest first."""
    id: int
    block_id: int
    polygon: List[Point]
    fronts: List[List[Point]]   # each the corners along one street, counter-clockwise

    @property
    def center(self) -> Point:
        """Center of gravity."""
        return poly.centroid(self.polygon)

    @property
    def area(self) -> float:
        return poly.area(self.polygon)


def street_fronts(polygon: Sequence[Point], outline: Sequence[Point]) -> List[List[Point]]:
    """The stretches of `polygon` that lie on `outline`, split where they turn a corner; longest first."""
    count = len(polygon)
    edges = [(polygon[i], polygon[(i + 1) % count]) for i in range(count)]
    on_street = [_on_outline(((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0), outline) for a, b in edges]
    headings = [math.atan2(b[1] - a[1], b[0] - a[0]) for a, b in edges]

    def joined(i):
        """Whether edge i continues edge i - 1."""
        return on_street[i] and on_street[i - 1] and abs(math.remainder(headings[i] - headings[i - 1], math.tau)) < _CORNER_TURN

    start = next((i for i in range(count) if not joined(i)), 0)
    fronts, current = [], None
    for k in range(count):
        i = (start + k) % count
        if not on_street[i]:
            current = None
            continue
        if current is None or not joined(i):
            current = [edges[i][0]]
            fronts.append(current)
        current.append(edges[i][1])
    return sorted(fronts, key=poly.path_length, reverse=True)


def _on_outline(point, outline) -> bool:
    x, y = point
    a = outline[-1]
    for b in outline:
        if min(a[0], b[0]) - 0.1 < x < max(a[0], b[0]) + 0.1 and min(a[1], b[1]) - 0.1 < y < max(a[1], b[1]) + 0.1 \
                and poly.segment_distance(x, y, *a, *b) < 0.03:
            return True
        a = b
    return False


def divide(outline: Sequence[Point], width: float, rng, piece: Sequence[Point] = None) -> List[List[Point]]:
    """Cut a block (or only a `piece` of it) into plots about `width` meters wide."""
    target = width * width * _DEPTH

    def front(polygon):
        return max((poly.path_length(f) for f in street_fronts(polygon, outline)), default=0.0)

    def split(polygon, level=0):
        if poly.area(polygon) < 1.55 * target or level > 9:
            return [polygon]
        box = poly.smallest_box(polygon)
        for axis, half in ((box.axes[0], box.half_x), (box.axes[1], box.half_y)):
            if half * 2.0 < 1.3 * width:
                continue
            offset = half * 2.0 * rng.uniform(-_SPLIT_JITTER, _SPLIT_JITTER)
            point = box.cx + axis[0] * offset, box.cy + axis[1] * offset
            parts = [poly.clip(polygon, point, axis), poly.clip(polygon, point, (-axis[0], -axis[1]))]
            if all(part and poly.area(part) > 0.3 * target and front(part) >= 0.62 * width for part in parts):
                return [lot for part in parts for lot in split(poly.simplify(part, 0.01), level + 1)]
        return [polygon]

    return split(list(piece or outline))


def divide_blocks(blocks, width_of, rng, pieces=None, first_id=0) -> List[Lot]:
    """The lots of all blocks; `width_of(block)` is the plot width in meters
    (0 = keep the block whole). `pieces`: what is left of blocks that are
    partly taken already, {block id: [polygon]}."""
    result = []
    for block in blocks:
        width = width_of(block)
        for piece in (pieces or {}).get(block.id, [block.polygon]):
            for polygon in divide(block.polygon, width, rng, piece) if width else [piece]:
                result.append(Lot(first_id + len(result), block.id, polygon, street_fronts(polygon, block.polygon)))
    return result


class Envelope(NamedTuple):
    """An upright rectangle on a site: x along the street, y away from it."""
    x0: float
    x1: float
    y0: float
    y1: float

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def depth(self) -> float:
        return self.y1 - self.y0


class Site:
    """A lot seen from one of its streets. The origin is the middle of the
    front, x runs along it (to the right for somebody inside looking out:
    counter-clockwise around the lot) and y into the lot."""

    def __init__(self, lot: Lot, front: Sequence[Point]):
        self.lot = lot
        (ax, ay), (bx, by) = front[0], front[-1]
        self.frame = poly.Box((ax + bx) / 2.0, (ay + by) / 2.0, math.dist(front[0], front[-1]) / 2.0, 0.0,
                              math.atan2(by - ay, bx - ax))
        self.polygon = [self.frame.local(x, y) for x, y in lot.polygon]
        self.curve = max(0.0, max(self.frame.local(x, y)[1] for x, y in front))      # how far the sidewalk bulges into the lot
        self.depth = max(y for _x, y in self.polygon)

    @property
    def angle(self) -> float:
        """Direction of the front on the map."""
        return self.frame.angle

    def world(self, x: float, y: float) -> Point:
        """A site point on the map."""
        return self.frame.world(x, y)

    def _chord(self, y: float) -> Optional[Tuple[float, float]]:
        """The widest stretch of the lot at depth y."""
        xs = []
        (ax, ay) = self.polygon[-1]
        for bx, by in self.polygon:
            if (ay > y) != (by > y):
                xs.append(ax + (bx - ax) * (y - ay) / (by - ay))
            ax, ay = bx, by
        xs.sort()
        return max(zip(xs[::2], xs[1::2]), key=lambda pair: pair[1] - pair[0], default=None)

    def envelope(self, yard: float, sides: Tuple[float, float], back: float, max_width: float, max_depth: float,
                 min_width: float = 6.0, min_depth: float = 6.0, prefer_depth: float = 1.0) -> Optional[Envelope]:
        """The best rectangle behind a front yard, keeping `sides` meters
        from the left and right boundary and `back` from the rear one.
        `prefer_depth` > 1 favors deep over wide."""
        y0 = self.curve + yard
        reach = min(max_depth, self.depth - back - y0)
        if reach < min_depth:
            return None
        steps = max(2, int(reach / 1.5) + 1)
        levels = [y0 + 0.01 + (reach - 0.02) * k / (steps - 1) for k in range(steps)]
        levels += [y for _x, y in self.polygon if y0 < y < y0 + reach]
        best, left, right = None, -math.inf, math.inf
        for y in sorted(levels):
            chord = self._chord(y)
            if chord is None:
                break
            left, right = max(left, chord[0]), min(right, chord[1])
            width = min(right - left - sides[0] - sides[1], max_width)
            depth = y - y0
            if width < min_width:
                break
            score = width * depth ** prefer_depth
            if depth >= min_depth - 0.05 and (best is None or score > best[0]):
                best = (score, left, right, y)
        if best is None:
            return None
        _score, left, right, y1 = best
        left, right = left + sides[0], right - sides[1]
        spare = max(0.0, right - left - max_width)
        return Envelope(left + spare / 2.0, right - spare / 2.0, y0, y1)

    def street_side(self) -> int:
        """-1 or 1 if a second street runs along that end of the front, else 0."""
        for front in self.lot.fronts:
            x, _y = self.frame.local(*front[len(front) // 2])
            (ax, ay), (bx, by) = self.frame.local(*front[0]), self.frame.local(*front[-1])
            middle = (ax + bx) / 2.0
            if abs(by - ay) > abs(bx - ax) and poly.path_length(front) > 8.0:
                return 1 if middle > 0.0 else -1
        return 0
