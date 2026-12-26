"""Street network, city blocks and the river.

A layout starts as cells in a plan plane (u, v): rows of blocks for the
'grid', 'raster' and 'organic' modes, rings of sectors for 'radial'. The
borders of those cells are the streets, so the network is connected and
free of stray crossings by construction. A smooth warp then maps the plan
plane onto the map, which is where bent streets come from, and the blocks
are read back from the finished network as its enclosed faces. 'custom'
skips the first part: its streets are curves somebody drew in Blender.

- 'grid':    even rows and columns
- 'raster':  uneven rows and columns, some lots merged
- 'organic': every row has its own cross streets (T-junctions), bent
- 'radial':  rings and avenues around a market square, a canal as the river
- 'custom':  streets from curves, see network_from_curves

Pure Python/numpy only - no bpy here. streets.py and buildings.py turn
this data into meshes.
"""
import math
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Dict, List, NamedTuple, Optional, Sequence, Tuple

import numpy as np

from ...utils import polygon as poly
from ...utils.polygon import Point

LAYOUT_MODES = ("grid", "raster", "organic", "radial", "custom")

_ARTERIAL_EVERY_N = 3                # every Nth street line is an arterial street
_IRREGULAR_STEPS = (0.72, 1.35)      # uneven street spacing, x block size
_MERGE_CHANCE = {"raster": 0.18, "organic": 0.08}
_ALIGN_CHANCE = {"organic": 0.35}    # share of cross streets that continue in the next row
_CURVE_STEP = 7.0                    # meters between two points of a bent street
_MIN_BLOCK_AREA = 60.0               # sq m of usable land; smaller leftovers become no block
_RIVER_BRIDGE_EVERY = 2              # every Nth cross street spans the river, the others stop at the banks
_RIVER_SPACE = (12.0, 19.0)          # meters from the river's middle to the edge of its corridor
_RIVER_MEANDER_PERIOD = 140.0
_CUSTOM_BANK = 5.0                   # meters of bank along a drawn river


@dataclass
class Block:
    """The land between streets, inside their sidewalks: a counter-clockwise polygon."""
    id: int
    polygon: List[Point]

    @property
    def center(self) -> Point:
        """Center of gravity."""
        return poly.centroid(self.polygon)

    @property
    def area(self) -> float:
        return poly.area(self.polygon)

    @property
    def half_size(self) -> Tuple[float, float]:
        """Half the extent along x and y."""
        x0, y0, x1, y1 = poly.bounds(self.polygon)
        return (x1 - x0) / 2.0, (y1 - y0) / 2.0

    @classmethod
    def rectangle(cls, id, center, half_size) -> "Block":
        """An axis-aligned block."""
        return cls(id, poly.box_from_rect((center[0] - half_size[0], center[1] - half_size[1],
                                           center[0] + half_size[0], center[1] + half_size[1])).corners)


@dataclass
class StreetSegment:
    """One straight street piece between two points with its class (arterial / local / country)."""
    id: int
    start: Point
    end: Point
    street_class: str


@dataclass
class RiverSpec:
    """A river: its centerline, the water's half width and the width of the
    sloped bank outside it. Streets run along both sides of its corridor
    inside the city; the streets that cross it are its bridges."""
    points: List[Point]
    half_width: float
    bank_margin: float

    def __post_init__(self):
        self._cell = 40.0
        self._cells = defaultdict(list)
        reach = self.half_width + self.bank_margin + 6.0
        for index, ((ax, ay), (bx, by)) in enumerate(zip(self.points, self.points[1:])):
            for i in range(math.floor((min(ax, bx) - reach) / self._cell), math.floor((max(ax, bx) + reach) / self._cell) + 1):
                for j in range(math.floor((min(ay, by) - reach) / self._cell), math.floor((max(ay, by) + reach) / self._cell) + 1):
                    self._cells[(i, j)].append(index)
        self._reach = reach

    def distance(self, x: float, y: float) -> float:
        """Meters from the point to the centerline."""
        return min(poly.segment_distance(x, y, *a, *b) for a, b in zip(self.points, self.points[1:]))

    def contains(self, x: float, y: float, extra: float = 0.0) -> bool:
        """Inside the water (plus `extra` meters, e.g. the bank)."""
        reach = self.half_width + extra
        if reach > self._reach:
            return self.distance(x, y) < reach
        near = self._cells.get((math.floor(x / self._cell), math.floor(y / self._cell)), ())
        return any(poly.segment_distance(x, y, *self.points[i], *self.points[i + 1]) < reach for i in near)

    def corridors(self, extra: float = 0.0):
        """(ax, ay, bx, by, half_width) per centerline piece, for terrain.lower_terrain_under_corridors."""
        return [(a[0], a[1], b[0], b[1], self.half_width + extra) for a, b in zip(self.points, self.points[1:])]

    def crossed_by(self, a: Point, b: Point) -> bool:
        """Whether the straight line a-b crosses the centerline."""
        def side(p, q, r):
            return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

        line = np.asarray(self.points).T
        p, q, across = line[:, :-1], line[:, 1:], side(a, b, line)
        return bool(((across[:-1] * across[1:] < 0.0) & (side(p, q, a) * side(p, q, b) < 0.0)).any())


@dataclass
class CityLayout:
    """The layout stage's result: blocks, street segments, the city radius and the river."""
    blocks: List[Block] = field(default_factory=list)
    streets: List[StreetSegment] = field(default_factory=list)
    radius: float = 0.0
    river: Optional[RiverSpec] = None
    faces: Dict[int, List[Tuple[Point, str]]] = field(default_factory=dict)    # block id -> its outline along the
    #                                       street center lines, each corner with the class of the street that follows


def street_width(preset, street_class: str) -> float:
    """Meters of asphalt from curb to curb."""
    return preset.street_width_arterial if street_class == "arterial" else preset.street_width_local


def generate_layout(preset, seed=None, curves=None, world_half=None) -> CityLayout:
    """The street network and its blocks for `preset.layout_mode`. `curves`
    are the polylines of a 'custom' network: [(points, street class)],
    a river being (points, 'river', half width).
    `world_half`: half the map's size - the river runs on to its edge."""
    rng = np.random.default_rng(preset.seed if seed is None else seed)
    mode = preset.layout_mode
    river, radius = None, preset.radius
    if mode == "custom":
        rivers = [curve for curve in curves or () if curve[1] == "river"]
        lines = network_from_curves([curve for curve in curves or () if curve[1] != "river"])
        if rivers:
            points, _cls, half_width = rivers[0]
            river = RiverSpec(list(points), half_width, _CUSTOM_BANK)
        radius = max((math.hypot(*p) for points, _cls in lines for p in points), default=preset.radius)
    else:
        plan = _radial_plan(rng, preset) if mode == "radial" else _row_plan(rng, preset, mode)
        warp = _Warp(rng, preset, plan)
        lines = [(_bend(warp, piece), piece.street_class) for piece in plan.pieces]
        river = _lay_river(rng, plan, warp, world_half)
    streets = [StreetSegment(index, a, b, street_class) for index, (a, b, street_class) in enumerate(
        (a, b, street_class) for points, street_class in lines for a, b in zip(points, points[1:]))]
    blocks, faces = _blocks_of(streets, preset, river)
    return CityLayout(blocks=blocks, streets=streets, radius=radius, river=river, faces=faces)


# --- the plan plane --------------------------------------------------------------------

class _Piece(NamedTuple):
    """A street between two junctions, straight in the plan plane."""
    start: Point
    end: Point
    street_class: str
    bridge: bool = False


class _Channel(NamedTuple):
    """The river's corridor in the plan plane: a band of constant u."""
    u: float
    half: float                  # half the distance between the streets along it
    space: float                 # what is left on each side of the middle for water and bank


@dataclass
class _Plan:
    pieces: List[_Piece]
    polar: bool
    v_range: Tuple[float, float]
    channel: Optional[_Channel] = None


def _line_class(index: int) -> str:
    return "arterial" if index % _ARTERIAL_EVERY_N == 0 else "local"


def _river_channel(rng, preset, u, limit) -> _Channel:
    from .setback import SIDEWALK_WIDTH

    space = min(limit, float(rng.uniform(*_RIVER_SPACE)))
    return _Channel(u, space + preset.street_width_arterial / 2.0 + SIDEWALK_WIDTH + 1.0, space)


def _lines(rng, radius, block_size, even) -> List[float]:
    """Positions of parallel street lines from -radius to about +radius."""
    if even:
        count = max(2, int(radius * 2 / block_size))
        return [(k - count / 2.0) * block_size for k in range(count + 1)]
    steps = []
    while sum(steps) < 2.0 * radius - 0.4 * block_size:
        steps.append(block_size * float(rng.uniform(*_IRREGULAR_STEPS)))
    scale, at, lines = 2.0 * radius / sum(steps), -radius, [-radius]
    for step in steps:
        at += step * scale
        lines.append(at)
    return lines


def _row_plan(rng, preset, mode) -> _Plan:
    """Rows of blocks. Some street lines (`through`) cross all rows, the
    other cross streets may start and end at any row line."""
    radius, block = preset.radius, preset.block_size
    even = mode == "grid"
    rows, columns = _lines(rng, radius, block, even), _lines(rng, radius, block, even)
    align = _ALIGN_CHANCE.get(mode, 1.0)
    closest = max(0.36 * block, preset.street_width_arterial + 12.0)      # between two junctions of a street
    channel = None
    if getattr(preset, "water", "river") == "river" and len(columns) >= 4:
        # The river gets a band of its own: everything to its right moves over.
        middle = len(columns) // 3 + int(rng.integers(0, max(1, len(columns) - 2 * (len(columns) // 3))))
        channel = _river_channel(rng, preset, columns[middle], 0.11 * radius)
        columns = [u - channel.half for u in columns[:middle + 1]] + [u + channel.half for u in columns[middle:]]
    banks = {channel.u - channel.half, channel.u + channel.half} if channel else set()
    through = {u: _line_class(k) for k, u in enumerate(columns) if align >= 1.0 or k % _ARTERIAL_EVERY_N == 0}
    for u in banks:
        through[u] = "arterial" if preset.radius > 150.0 else "local"

    # Cross streets per row, and the cells between them.
    cuts: List[Dict[float, str]] = []
    for j in range(len(rows) - 1):
        found = dict(through)
        for k, u in enumerate(columns):
            if u in found:
                continue
            below = [w for w in cuts[-1] if abs(w - u) < 0.55 * block and w not in through] if cuts else []
            if below and rng.random() < align:
                u = below[0]
            else:
                u += block * float(rng.uniform(-0.38, 0.38))
                near = [w for w in below if abs(w - u) < closest]
                if near:                                     # too close to the junction across the street: meet it
                    u = near[0]
            if all(abs(w - u) >= closest for w in found):
                found[u] = "local"
        cuts.append(dict(sorted(found.items())))

    owner: Dict[Tuple[int, int], int] = {}                    # cell -> block, -1 = water
    cells = []
    for j, found in enumerate(cuts):
        us = list(found)
        for i, (u0, u1) in enumerate(zip(us, us[1:])):
            cells.append((j, i, u0, u1))
            if channel and u0 in banks and u1 in banks:
                inside = abs((rows[j] + rows[j + 1]) / 2.0) <= radius
                if inside:
                    owner[(j, i)] = -1
            elif math.hypot(max(0.0, abs((u0 + u1) / 2.0) - (channel.half if channel else 0.0)),
                            (rows[j] + rows[j + 1]) / 2.0) <= radius:
                owner[(j, i)] = len(cells)
    merge = _MERGE_CHANCE.get(mode, 0.0)
    merged = set()
    for j, i, u0, u1 in cells:
        if owner.get((j, i), -1) < 0 or owner[(j, i)] in merged or rng.random() > 2.0 * merge:
            continue
        us, across = list(cuts[j]), rng.random() < 0.5
        other = (j, i + 1) if across else None
        if not across and j + 1 < len(cuts):
            above = list(cuts[j + 1])
            if u0 in above and above.index(u0) + 1 < len(above) and above[above.index(u0) + 1] == u1:
                other = (j + 1, above.index(u0))
        if other is None or owner.get(other, -1) < 0 or owner[other] in merged or (across and us[i + 1] in banks):
            continue
        owner[other] = owner[(j, i)]
        merged.add(owner[(j, i)])

    def cell_at(j, u):
        """Owner of the cell of row j around u, or None outside the city."""
        if not 0 <= j < len(cuts):
            return None
        us = list(cuts[j])
        for i, (u0, u1) in enumerate(zip(us, us[1:])):
            if u0 < u < u1:
                return owner.get((j, i))
        return None

    pieces = []
    for j, found in enumerate(cuts):
        us = list(found)
        for i, u in enumerate(us):
            left, right = owner.get((j, i - 1)), owner.get((j, i))
            if (left is not None or right is not None) and left != right:
                pieces.append(_Piece((u, rows[j]), (u, rows[j + 1]), found[u]))
    for j, v in enumerate(rows):
        breaks = sorted(set(cuts[j - 1] if j > 0 else ()) | set(cuts[j] if j < len(cuts) else ()))
        for u0, u1 in zip(breaks, breaks[1:]):
            below, above = cell_at(j - 1, (u0 + u1) / 2.0), cell_at(j, (u0 + u1) / 2.0)
            if below is None and above is None:
                continue
            over_water = -1 in (below, above)
            if over_water and (j % _RIVER_BRIDGE_EVERY or (below is None) or (above is None)):
                continue
            if below != above or over_water:
                pieces.append(_Piece((u0, v), (u1, v), _line_class(j), over_water))
    return _Plan(pieces, False, (rows[0], rows[-1]), channel)


def _radial_plan(rng, preset) -> _Plan:
    """Rings around a market square, cut by avenues that multiply outward."""
    radius, block = preset.radius, preset.block_size
    rings = [max(15.0, 0.36 * block)]
    while rings[-1] + 0.6 * block < radius:
        rings.append(rings[-1] + block * float(rng.uniform(0.80, 1.10)))
    channel = None
    if getattr(preset, "water", "river") == "river" and len(rings) >= 4:
        moat = 2 if len(rings) < 6 else 3
        channel = _river_channel(rng, preset, 0.0, 0.10 * radius)
        channel = channel._replace(u=rings[moat] + channel.half)
        rings = rings[:moat + 1] + [r + 2.0 * channel.half for r in rings[moat:]]
        rings = [r for k, r in enumerate(rings) if k <= moat + 1 or r <= radius + 0.4 * block]
    count = int(rng.integers(5, 8))
    turn = float(rng.uniform(0.0, math.tau))
    angles = {turn + math.tau * (k + float(rng.uniform(-0.12, 0.12))) / count: "arterial" for k in range(count)}
    sectors = []                                              # per ring: {angle: class}
    for r0, r1 in zip(rings, rings[1:]):
        if channel and r0 < channel.u < r1:
            sectors.append({a: cls for k, (a, cls) in enumerate(sorted(angles.items()))
                            if cls == "arterial" or k % 4 == 1})
            continue
        ordered = sorted(angles)
        for a0, a1 in zip(ordered, ordered[1:] + [ordered[0] + math.tau]):
            parts = max(1, round((a1 - a0) * (r0 + r1) / 2.0 / (1.15 * block)))
            for k in range(1, parts):
                a = a0 + (a1 - a0) * (k + float(rng.uniform(-0.15, 0.15))) / parts
                angles[a if a < turn + math.tau else a - math.tau] = "local"
        sectors.append(dict(sorted(angles.items())))
    last = len(sectors) - 1
    # The outermost ring stays open for a stretch: towns do not end in a perfect circle.
    outermost = len(sectors[last])
    gap, start = int(outermost * rng.uniform(0.1, 0.4)), int(rng.integers(outermost))
    kept = {(k, i): k < last or (i - start) % outermost >= gap for k, found in enumerate(sectors) for i in range(len(found))}

    pieces = []
    for k, found in enumerate(sectors):
        for i, (a, cls) in enumerate(found.items()):
            if kept[(k, i)] or kept[(k, (i - 1) % len(found))]:
                water = channel is not None and rings[k] < channel.u < rings[k + 1]
                pieces.append(_Piece((rings[k], a), (rings[k + 1], a), cls, water))
    for k, r in enumerate(rings):
        inner, outer = sectors[k - 1] if k > 0 else {}, sectors[k] if k <= last else {}
        breaks = sorted(set(inner) | set(outer))
        ring_class = "arterial" if channel and abs(r - channel.u) < channel.half + 0.01 and r > channel.u else "local"
        for a0, a1 in zip(breaks, breaks[1:] + [breaks[0] + math.tau]):
            middle = (a0 + a1) / 2.0
            sides = []
            for ring, found in ((k - 1, inner), (k, outer)):
                ordered = list(found)
                if not ordered:
                    sides.append(k == 0 and ring < 0)         # the market square is land, too
                    continue
                at = middle if middle < ordered[0] + math.tau else middle - math.tau
                sides.append(kept[(ring, max((i for i, a in enumerate(ordered) if a <= at), default=len(ordered) - 1))])
            if any(sides):
                pieces.append(_Piece((r, a0), (r, a1), ring_class))
    return _Plan(pieces, True, (turn, turn + math.tau), channel)


# --- the warp --------------------------------------------------------------------------

class _Warp:
    """Maps the plan plane onto the map: polar coordinates for rings, then a
    smooth displacement that bends the streets, then a turn of the whole city.
    The river's band is moved as a whole, so its banks stay parallel."""

    def __init__(self, rng, preset, plan):
        self.plan = plan
        self.amount = max(0.0, min(1.0, getattr(preset, "curvature", 0.0)))
        span = max(180.0, min(420.0, 5.0 * preset.block_size))
        self.waves = []                                       # (kx, ky, phase, ax, ay)
        for length, slope in ((span, 0.20), (span * 0.8, 0.16), (span * 0.45, 0.09)):
            for direction in (float(rng.uniform(0.0, math.pi)), float(rng.uniform(0.0, math.pi))):
                k = math.tau / length
                push = direction + float(rng.uniform(0.25, 0.75)) * math.pi       # mostly across the wave: bends, not bulges
                strength = self.amount * slope / k
                self.waves.append((k * math.cos(direction), k * math.sin(direction), float(rng.uniform(0.0, math.tau)),
                                   strength * math.cos(push), strength * math.sin(push)))
        self.turn = float(rng.uniform(-0.45, 0.45)) * min(1.0, 2.0 * self.amount)
        self.straight = self.amount <= 0.0 and not plan.polar

    def __call__(self, u, v) -> Point:
        still = u
        channel = self.plan.channel
        if channel is not None:
            offset = u - channel.u
            still = channel.u if abs(offset) <= channel.half else u - math.copysign(channel.half, offset)
        if self.plan.polar:
            x, y = u * math.cos(v), u * math.sin(v)
            sx, sy = still * math.cos(v), still * math.sin(v)
        else:
            x, y, sx, sy = u, v, still, v
        for kx, ky, phase, ax, ay in self.waves:
            swing = math.sin(kx * sx + ky * sy + phase)
            x += ax * swing
            y += ay * swing
        c, s = math.cos(self.turn), math.sin(self.turn)
        return round(c * x - s * y, 3), round(s * x + c * y, 3)


def _bend(warp, piece) -> List[Point]:
    """A plan piece as a polyline on the map."""
    (u0, v0), (u1, v1) = piece.start, piece.end
    if warp.straight or piece.bridge:
        return [warp(u0, v0), warp(u1, v1)]
    length = max(abs(u1 - u0), abs(v1 - v0) * (u0 if warp.plan.polar else 1.0))
    step = min(_CURVE_STEP, max(3.0, 0.22 * u0)) if warp.plan.polar and u0 == u1 else _CURVE_STEP
    count = max(1, round(length / step))
    points = [warp(u0 + (u1 - u0) * k / count, v0 + (v1 - v0) * k / count) for k in range(count + 1)]
    result = [points[0]]
    for k in range(1, count):                                 # leave out what lies on a straight line
        if poly.segment_distance(*points[k], *result[-1], *points[k + 1]) > 0.04:
            result.append(points[k])
    return result + [points[-1]]


def _lay_river(rng, plan, warp, world_half) -> Optional[RiverSpec]:
    channel = plan.channel
    if channel is None:
        return None
    half_width, bank, amplitude = channel.space * 0.50, channel.space * 0.30, channel.space * 0.14
    phase = float(rng.uniform(0.0, math.tau))
    if plan.polar:
        count = max(24, int(math.tau * channel.u / 7.0))
        waves = max(2, round(math.tau * channel.u / _RIVER_MEANDER_PERIOD))
        points = [warp(channel.u + amplitude * math.sin(waves * math.tau * k / count + phase), math.tau * k / count)
                  for k in range(count)]
        return RiverSpec(points + points[:1], half_width, bank)
    v0, v1 = plan.v_range
    reach = 24.0 if world_half is None else max(24.0, 1.5 * world_half - v1)       # past the map's edge, however it is turned
    count = int((v1 - v0 + 2.0 * reach) / 7.0)
    points = []
    for k in range(count + 1):
        v = v0 - reach + (v1 - v0 + 2.0 * reach) * k / count
        outside = max(0.0, v0 - v, v - v1)                    # out in the country it may swing wider
        swing = amplitude + min(outside, 60.0) * 0.12
        points.append(warp(channel.u + swing * math.sin(math.tau * v / _RIVER_MEANDER_PERIOD + phase), v))
    if world_half is not None:
        inside = [k for k, p in enumerate(points) if max(abs(p[0]), abs(p[1])) <= world_half + 8.0]
        points = points[inside[0]:inside[-1] + 1]
    return RiverSpec(points, half_width, bank)


# --- streets from curves ------------------------------------------------------------------

_WELD = 1.5                      # meters


def network_from_curves(curves, snap: float = 2.5) -> List[Tuple[List[Point], str]]:
    """Turn drawn polylines [(points, street class)] into streets that meet
    in shared points: ends closer than `snap` meters to another street are
    pulled onto it, and streets are split where they cross."""
    lines = [[tuple(map(float, p[:2])) for p in points] for points, _cls in curves]
    classes = [cls for _points, cls in curves]
    for index, line in enumerate(lines):                      # pull loose ends onto their neighbours
        closed = len(line) > 2 and math.dist(line[0], line[-1]) < 0.01
        for end in () if closed else (0, -1):
            best = (snap, None)
            for other, points in enumerate(lines):
                for a, b in zip(points, points[1:]):
                    if other == index and line[end] in (a, b):
                        continue
                    t = _foot(line[end], a, b)
                    foot = (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
                    distance = math.dist(line[end], foot)
                    if distance < best[0]:
                        near = min((a, b), key=lambda p: math.dist(p, foot))
                        best = (distance, near if math.dist(near, foot) < snap else foot)
            if best[1] is not None:
                line[end] = best[1]
    pieces = [(index, a, b) for index, line in enumerate(lines) for a, b in zip(line, line[1:]) if math.dist(a, b) > 1e-6]
    splits: Dict[int, List[Tuple[float, Point]]] = defaultdict(list)
    for i, (_l, a, b) in enumerate(pieces):
        for j in range(i + 1, len(pieces)):
            _m, c, d = pieces[j]
            if max(a[0], b[0]) < min(c[0], d[0]) - 0.1 or max(c[0], d[0]) < min(a[0], b[0]) - 0.1 or \
                    max(a[1], b[1]) < min(c[1], d[1]) - 0.1 or max(c[1], d[1]) < min(a[1], b[1]) - 0.1:
                continue
            if poly.segments_cross(a, b, c, d):
                point = poly.line_intersection(a, (b[0] - a[0], b[1] - a[1]), c, (d[0] - c[0], d[1] - c[1]))
                splits[i].append((_foot(point, a, b), point))
                splits[j].append((_foot(point, c, d), point))
                continue
            for k, p, (q, r) in ((i, c, (a, b)), (i, d, (a, b)), (j, a, (c, d)), (j, b, (c, d))):
                t = _foot(p, q, r)
                if 1e-6 < t < 1.0 - 1e-6 and poly.segment_distance(*p, *q, *r) < 0.05:
                    splits[k].append((t, p))
    result, known, welded = [], set(), {}

    def weld(p):
        """Points closer than _WELD meters become one: no crossing right beside a junction."""
        if p not in welded:
            cell = (math.floor(p[0] / _WELD), math.floor(p[1] / _WELD))
            near = [q for i in (-1, 0, 1) for j in (-1, 0, 1) for q in junctions[cell[0] + i, cell[1] + j] if math.dist(p, q) < _WELD]
            welded[p] = min(near, key=lambda q: math.dist(p, q)) if near else p
            if not near:
                junctions[cell].append(p)
        return welded[p]

    junctions = defaultdict(list)
    for i, (index, a, b) in enumerate(pieces):
        points = [weld(p) for p in (a, *(p for _t, p in sorted(splits[i])), b)]
        for p, q in zip(points, points[1:]):
            if p != q and (p, q) not in known:
                known.update(((p, q), (q, p)))
                result.append(([p, q], classes[index]))
    return result


def _foot(p, a, b) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    return max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / max(dx * dx + dy * dy, 1e-12)))


# --- blocks -----------------------------------------------------------------------------

def trace_faces(edges: Sequence[Tuple[Point, Point, str]]) -> List[List[Tuple[Point, str]]]:
    """The areas enclosed by a planar network, each as [(corner, class of
    the street from this corner to the next)], counter-clockwise."""
    around = defaultdict(list)
    classes = {}
    for a, b, street_class in edges:
        around[a].append(b)
        around[b].append(a)
        classes[(a, b)] = classes[(b, a)] = street_class
    follow = {}                                               # directed edge -> the next one with the same face to its left
    for node, others in around.items():
        others.sort(key=lambda p: math.atan2(p[1] - node[1], p[0] - node[0]))
        for i, other in enumerate(others):
            follow[(other, node)] = (node, others[i - 1])
    faces, seen = [], set()
    for start in follow:
        if start in seen:
            continue
        loop, edge = [], start
        while edge not in seen:
            seen.add(edge)
            loop.append((edge[0], classes[edge]))
            edge = follow[edge]
        loop = _without_dead_ends(loop)
        if len(loop) >= 3 and poly.area([p for p, _cls in loop]) > 0.0:
            faces.append(loop)
    return faces


def _without_dead_ends(loop):
    """Cut streets that lead into a face and back out of it."""
    changed = True
    while changed and len(loop) > 2:
        changed = False
        for i in range(len(loop)):
            if loop[i - 1][0] == loop[(i + 1) % len(loop)][0]:
                # Keep the last visit of the junction: it knows the street the face goes on with.
                for k in sorted((i, (i - 1) % len(loop)), reverse=True):
                    del loop[k]
                changed = True
                break
    return loop


def _blocks_of(streets, preset, river) -> Tuple[List[Block], Dict[int, list]]:
    from .setback import SIDEWALK_WIDTH

    blocks = []
    for face in trace_faces([(s.start, s.end, s.street_class) for s in streets]):
        polygon = [p for p, _cls in face]
        if river is not None and sum(poly.contains(polygon, *p) for p in river.points[::2]) >= 2:
            continue
        land = poly.inset(polygon, [street_width(preset, cls) / 2.0 + SIDEWALK_WIDTH for _p, cls in face])
        land = poly.simplify(land) if land else []
        if len(land) >= 3 and poly.area(land) >= _MIN_BLOCK_AREA:
            blocks.append((face, land))
    # A stable order from the middle of the city outward, independent of how the faces were found.
    blocks.sort(key=lambda item: (round(math.hypot(*poly.centroid(item[1])), 3), poly.centroid(item[1])))
    return [Block(index, land) for index, (_face, land) in enumerate(blocks)], {index: face for index, (face, _land) in enumerate(blocks)}
