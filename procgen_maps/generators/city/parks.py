"""Parks and plazas on the 'park' blocks.

`plan_parks` is pure Python: every park block becomes either a lawn park
(bent paths from its sides to the middle, a round walk in larger ones,
benches along them, trees on the lawn - props.py reads the spec) or, for a
share of the smaller blocks, a paved plaza. `build_park_surfaces` is the
bpy step: one mesh object for all paths/plazas, in the sidewalk's paving
material (materials/road_mat.py reads the same meter-scaled UV map, so the
paving joints line up with the sidewalks). Everything follows the ground
in short chunks.
"""
import math
import random
from dataclasses import dataclass, field
from functools import cached_property
from typing import Dict, List, Tuple

from ...utils import polygon as poly
from ...utils.polygon import Point
from .layout import Block

PARKS_OBJECT_NAME = "ProcgenMaps_Parks"
PATH_WIDTH = 2.4
PATH_LIFT = 0.12            # meters above the heightfield, like a road strip
PLAZA_LIFT = 0.12
FOUNTAIN_MIN_AREA = 400.0   # sq m; smaller parks get no paved middle
_PLAZA_CHANCE = 0.3
_PLAZA_MAX_AREA = 1600.0    # sq m; bigger park blocks always stay green
_WALK_MIN_AREA = 1900.0     # sq m; a round walk needs room
_CENTER_RADIUS = 4.2
_PATH_CHUNK = 3.0


@dataclass
class ParkSpec:
    """One park (paths + fountain) or plaza (paved) on a block."""
    block_id: int
    kind: str                       # 'park' | 'plaza'
    center: Point
    polygon: List[Point]            # the land inside the sidewalks
    paths: List[List[Point]] = field(default_factory=list)      # center lines of the paved paths
    paved_center: float = 0.0       # radius of the round place in the middle

    def __post_init__(self):
        self.bounds = poly.bounds(self.polygon)

    def on_paving(self, x: float, y: float, extra: float = 0.0) -> bool:
        """Whether (x, y) lies on the plaza slab or a path (plus `extra`)."""
        if self.kind == "plaza":
            return poly.edge_distance(self.polygon, x, y) > -extra
        if self.paved_center and math.hypot(x - self.center[0], y - self.center[1]) < self.paved_center + extra:
            return True
        reach = PATH_WIDTH / 2.0 + extra
        return any(poly.segment_distance(x, y, *a, *b) < reach for x0, y0, x1, y1, a, b in self._path_pieces
                   if x0 - reach < x < x1 + reach and y0 - reach < y < y1 + reach)

    @cached_property
    def _path_pieces(self):
        """Every straight piece of a path with the box around it."""
        return [(*poly.bounds((a, b)), a, b) for path in self.paths for a, b in zip(path, path[1:])]

    def inside(self, x: float, y: float, margin: float = 0.0) -> bool:
        """Whether (x, y) lies on the land, at least `margin` meters from its edge."""
        x0, y0, x1, y1 = self.bounds
        if not (x0 + margin < x < x1 - margin and y0 + margin < y < y1 - margin):
            return False
        return poly.edge_distance(self.polygon, x, y) > margin


def plan_parks(blocks: List[Block], zone_by_block: Dict[int, str], preset, seed=None, plazas=()) -> List[ParkSpec]:
    """A ParkSpec for every block zoned 'park'; blocks listed in `plazas` are always paved. Pure Python, unit-tested."""
    rng = random.Random(f"procgen_maps:parks:{preset.seed if seed is None else seed}")
    specs = []
    for block in blocks:
        if zone_by_block.get(block.id) != "park":
            continue
        center, area = block.center, block.area
        plaza = block.id in plazas or (area <= _PLAZA_MAX_AREA and rng.random() < _PLAZA_CHANCE)
        if plaza or not poly.contains(block.polygon, *center):
            specs.append(ParkSpec(block.id, "plaza" if plaza else "park", center, block.polygon))
            continue
        spec = ParkSpec(block.id, "park", center, block.polygon,
                        paved_center=_CENTER_RADIUS if area >= FOUNTAIN_MIN_AREA else 0.0)
        entrances = _entrances(block.polygon, rng, 3 if area < 900.0 else 4 if area < 3000.0 else 5)
        for entrance in entrances:
            spec.paths.append(_bent_path(entrance, center, rng))
        if area >= _WALK_MIN_AREA:
            walk = poly.inset(block.polygon, [0.24 * math.sqrt(area)] * len(block.polygon))
            if walk:
                spec.paths.append(_smooth_loop(walk))
        specs.append(spec)
    return specs


def _entrances(polygon, rng, count):
    """Points on the outline, evenly spread around it with some play."""
    outline = poly.Path(list(polygon) + [polygon[0]])
    start = rng.uniform(0.0, outline.length)
    return [outline.at((start + outline.length * (k + rng.uniform(-0.12, 0.12)) / count) % outline.length)[:2] for k in range(count)]


def _bent_path(a, b, rng):
    """A gently curved way from a to b."""
    length = math.dist(a, b)
    bow = length * rng.uniform(-0.18, 0.18)
    middle = (a[0] + b[0]) / 2.0 - (b[1] - a[1]) / length * bow, (a[1] + b[1]) / 2.0 + (b[0] - a[0]) / length * bow
    count = max(2, round(length / _PATH_CHUNK))
    points = []
    for k in range(count + 1):
        t = k / count
        points.append(tuple((1 - t) ** 2 * p + 2 * t * (1 - t) * m + t * t * q for p, m, q in zip(a, middle, b)))
    return points


def _smooth_loop(polygon, rounds=3):
    """The outline with its corners cut again and again until it is a smooth, closed line."""
    points = list(polygon)
    for _ in range(rounds):
        points = [tuple(p + (q - p) * t for p, q in zip(a, b)) for a, b in zip(points, points[1:] + points[:1]) for t in (0.25, 0.75)]
    points = poly.simplify(points, 0.04)
    return points + points[:1]


def bench_spots(spec: ParkSpec, rng: random.Random, count: int) -> List[Tuple[float, float, float]]:
    """(x, y, rotation_z) for benches beside the paths (facing them) or
    around a plaza's edge (facing its middle). Pure Python."""
    spots = []
    if spec.kind == "plaza":
        edge = poly.inset(spec.polygon, [1.1] * len(spec.polygon))
        if not edge:
            return []
        outline = poly.Path(edge + edge[:1])
        for k in range(count):
            x, y, dx, dy = outline.at(outline.length * (k + rng.uniform(0.2, 0.8)) / count)
            spots.append((x, y, math.atan2(dy, dx)))            # the bench's back is at its -y side
        return spots
    offset = PATH_WIDTH / 2.0 + 0.7
    if not spec.paths:
        return []
    for _ in range(count):
        path = poly.Path(rng.choice(spec.paths))
        x, y, dx, dy = path.at(path.length * rng.uniform(0.15, 0.85))
        side = rng.choice((-1.0, 1.0))
        x, y = x - dy * side * offset, y + dx * side * offset
        if spec.inside(x, y, 1.0) and not spec.on_paving(x, y, 0.45):
            spots.append((x, y, math.atan2(dy, dx) + (math.pi if side > 0.0 else 0.0)))
    return spots


def build_park_surfaces(specs: List[ParkSpec], terrain_params=None, collection=None):
    """All plaza slabs and park paths as one mesh object in the sidewalk
    paving material. Returns the created objects (one, or none)."""
    import bpy

    from .. import terrain as terrain_gen
    from ...materials import road_mat
    from .streets import Ribbon, _RoadMeshData

    if not specs:
        return []
    data = _RoadMeshData()
    no_ends = (road_mat.ROAD_END_SENTINEL, road_mat.ROAD_END_SENTINEL)

    def vert(x, y, lift):
        return data.add_vert((x, y, lift), (x, y), no_ends)

    def disc(center, rim, lift, rings):
        """Rings of quads from the rim toward the middle; the rim must be visible from there."""
        rows = [[vert(center[0] + (x - center[0]) * t, center[1] + (y - center[1]) * t, lift) for x, y in rim]
                for t in (1.0 - k / rings for k in range(rings))]
        hub = vert(*center, lift)
        for outer, inner in zip(rows, rows[1:]):
            for i in range(len(rim)):
                j = (i + 1) % len(rim)
                data.add_face((outer[i], outer[j], inner[j], inner[i]), 1)
        for i in range(len(rim)):
            data.add_face((rows[-1][i], rows[-1][(i + 1) % len(rim)], hub), 1)

    for spec in specs:
        if spec.kind == "plaza":
            path = Ribbon(spec.polygon + spec.polygon[:1])
            rim = [path.point(along) for along in path.stations(0.0, path.length)[:-1]]
            size = max(math.dist(spec.center, p) for p in rim)
            disc(spec.center, rim, PLAZA_LIFT, max(1, round(size / _PATH_CHUNK)))
            continue
        # Where paths cross, the later one lies a few millimeters higher: no flickering.
        for index, points in enumerate(spec.paths):
            path = Ribbon(points)
            rows = [tuple(vert(*path.point(along, side * PATH_WIDTH / 2.0), PATH_LIFT + 0.004 * index) for side in (1.0, -1.0))
                    for along in path.stations(0.0, path.length)]
            for (l0, r0), (l1, r1) in zip(rows, rows[1:]):
                data.add_face((l0, r0, r1, l1), 1)
        if spec.paved_center:
            rim = [(spec.center[0] + spec.paved_center * math.cos(math.tau * k / 24), spec.center[1] + spec.paved_center * math.sin(math.tau * k / 24))
                   for k in range(24)]
            disc(spec.center, rim, PATH_LIFT + 0.004 * len(spec.paths), 2)

    if terrain_params is not None:
        data.drape(lambda x, y: terrain_gen.sample_world_height(x, y, terrain_params))
    mesh = data.to_mesh(PARKS_OBJECT_NAME, (road_mat.get_or_create_sidewalk_material(),
                                            road_mat.get_or_create_sidewalk_material()))
    obj = bpy.data.objects.new(PARKS_OBJECT_NAME, mesh)
    obj["procgen_maps_parks"] = len(specs)
    if collection is not None:
        collection.objects.link(obj)
    return [obj]
