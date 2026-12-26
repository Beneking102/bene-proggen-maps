"""Procedural building generation: 12 facade archetypes on the city's lots.

`plan_buildings` is pure Python: decides which lots get a building, its
shape (massing.py), how tall it is, and which facade type, from a data
table of facade parameters, with per-building jitter on window
frequency/pitch/floor height so buildings sharing a facade type don't look
identical. `build_building_meshes` is the
bpy build step: facade.py computes each building's geometry (window axes,
doors, bands, roofs) as arrays, this module writes them into a mesh, and
adds rooftop units and a furnished ground-floor interior
(_build_ground_floor_interior) that shows through the clear ground-floor
panes. The facade type, material index, and per-building tint are stored as
custom object properties so materials/city_mat.py can key a shared
parametrized shader off them.
"""
import dataclasses
import math
import random
from dataclasses import dataclass, field, replace
from typing import Dict, List, Tuple

import numpy as np

from ...utils import polygon as poly
from ...utils.polygon import Box, Point
from . import facade, massing
from .lots import Lot, Site
from .setback import SETBACK_MARGIN

_WINDOW_FREQUENCY_JITTER = 0.15
_WIDTH_PITCH_JITTER = 0.15
_FLOOR_HEIGHT_JITTER = 0.08
_ROOFTOP_UNIT_CHANCE = 0.4
_PARAPET_CHANCE = 0.7       # flat-roofed buildings (>= 2 floors) that get a parapet wall around a recessed roof

BUILDINGS_PREFIX = "ProcgenMaps_Building"

# Per-face float attributes on every building mesh, written for the window
# panes (materials/city_mat.py's window shader reads them in GEOMETRY mode):
# how brightly a pane glows at night (0 = dark flat) and how warm its light is.
WINDOW_LIT_ATTRIBUTE = "procgen_maps_window_lit"
WINDOW_WARM_ATTRIBUTE = "procgen_maps_window_warm"
WINDOW_ROOM_ATTRIBUTE = "procgen_maps_window_room"    # 1 = the shader paints a room behind the pane, 0 = clear glass
WINDOW_SEED_ATTRIBUTE = "procgen_maps_window_seed"    # random 0..1 per pane
# Meters to a pane's (left, bottom) and (right, top) edge, for frames and rooms.
PANE_LOW_UV, PANE_HIGH_UV = "ProcgenMaps_PaneLow", "ProcgenMaps_PaneHigh"

# Material slots of a building mesh (see _build_single_building).
WALL_SLOT, WINDOW_SLOT, ROOF_SLOT, TRIM_SLOT, AWNING_SLOT, STONE_SLOT = range(6)

_ROOFTOP_TANK_MIN_FLOORS = 6
_ROOFTOP_TANK_CHANCE = 0.5
_HIP_ROOF_CHANCE = 0.4      # share of townhouses/cottages with a hip instead of a gable
_SAWTOOTH_CHANCE = 0.7      # share of factory halls with a sawtooth roof


@dataclass(frozen=True)
class FacadeType:
    """One facade archetype: key, zone, floor/size ranges, window layout and colour index."""
    key: str
    zone_pool: Tuple[str, ...]     # zones allowed to use this facade
    window_frequency: float        # 0..1, chance each window bay gets a recessed window
    width_pitch: float             # meters per window bay/column
    roof_style: str                # 'flat' | 'peaked'
    material_index: int
    lighting: str = "office"       # night-window pattern: 'residential' | 'office' | 'industrial'
    balconies: bool = False        # balcony ribbons on the upper floors (front/back)
    shopfront: bool = False        # awning + sign board over the ground-floor entrance


FACADE_TYPES: Tuple[FacadeType, ...] = (
    FacadeType("glass_tower", ("commercial",), 0.9, 2.5, "flat", 0, "office"),
    FacadeType("office_block", ("commercial",), 0.7, 3.0, "flat", 1, "office"),
    FacadeType("brick_commercial", ("commercial", "residential"), 0.6, 3.5, "flat", 2, "office", False, True),
    FacadeType("apartment_slab", ("residential",), 0.55, 3.2, "flat", 3, "residential", True),
    FacadeType("apartment_tower", ("residential",), 0.5, 3.0, "flat", 4, "residential", True),
    FacadeType("townhouse", ("residential",), 0.4, 3.5, "peaked", 5, "residential"),
    FacadeType("cottage", ("residential",), 0.3, 3.0, "peaked", 6, "residential"),
    FacadeType("shopfront", ("commercial",), 0.8, 2.8, "flat", 7, "office", False, True),
    FacadeType("warehouse", ("industrial",), 0.2, 5.0, "flat", 8, "industrial"),
    FacadeType("factory_hall", ("industrial",), 0.15, 6.0, "peaked", 9, "industrial"),
    FacadeType("industrial_tower", ("industrial",), 0.25, 4.0, "flat", 10, "industrial"),
    FacadeType("mixed_use", ("commercial", "residential"), 0.65, 3.2, "peaked", 11, "residential", True, True),
)


@dataclass(frozen=True)
class SiteRules:
    """How a facade type sits on its lot. Lengths in meters."""
    floors: Tuple[int, int]                # heights it is used for
    bar: Tuple[float, float]               # depth of a plain building
    max_size: Tuple[float, float]          # envelope limits (width, depth)
    shapes: Dict[str, float]               # massing.py shape -> weight
    attached: float = 0.0                  # how readily it stands wall to wall in a closed row
    yard: float = 1.0                      # share of the preset's front yard it keeps


SITE_RULES: Dict[str, SiteRules] = {
    "glass_tower": SiteRules((7, 99), (18, 28), (36, 36), {"bar": 1, "rounded": 3, "octagon": 1.5, "steps": 3, "corner": 0.5}, 0.0, 0.5),
    "office_block": SiteRules((3, 99), (13, 19), (46, 36), {"bar": 2, "L": 1.5, "U": 1, "court": 1.5, "steps": 2, "rounded": 1,
                                                            "corner": 1}, 0.6, 0.3),
    "brick_commercial": SiteRules((2, 12), (12, 16), (42, 34), {"bar": 2, "L": 2, "court": 1.5, "corner": 2, "U": 0.5}, 1.0, 0.0),
    "apartment_slab": SiteRules((3, 99), (11, 14), (46, 34), {"bar": 2, "L": 2, "U": 1.2, "T": 0.8, "court": 1}, 0.5),
    "apartment_tower": SiteRules((5, 99), (14, 20), (27, 27), {"bar": 1.5, "T": 1, "octagon": 1, "rounded": 1, "steps": 1.5}),
    "townhouse": SiteRules((1, 5), (9, 12), (16, 22), {"bar": 3, "L": 1, "T": 0.4}, 1.0, 0.4),
    "cottage": SiteRules((1, 2), (7, 10), (13, 17), {"bar": 2, "L": 1.5, "T": 1}),
    "shopfront": SiteRules((1, 5), (10, 15), (32, 28), {"bar": 2, "L": 1.5, "corner": 2, "rounded": 0.7}, 1.0, 0.0),
    "warehouse": SiteRules((1, 3), (16, 30), (54, 34), {"bar": 3, "L": 1}),
    "factory_hall": SiteRules((1, 3), (18, 30), (54, 34), {"bar": 1}),
    "industrial_tower": SiteRules((3, 12), (14, 20), (24, 24), {"bar": 2, "octagon": 1}),
    "mixed_use": SiteRules((2, 9), (11, 14), (34, 30), {"bar": 2, "L": 2, "corner": 1.5, "U": 0.5}, 1.0, 0.0),
}
_CLOSED_ROWS = 0.15              # openness below which even free-standing types close ranks
LOT_WIDTHS = {"commercial": 1.25, "industrial": 2.0, "residential": 1.0}      # x the preset's lot width


# --- night-window planning (pure Python, unit-tested) ------------------------

_DARK_FLOOR_CHANCE = {"residential": 0.15, "office": 0.3, "industrial": 0.65}
_OFFICE_BAND_CHANCE = 0.55          # lit office floors that are lit wall to wall
_APARTMENT_LIT_CHANCE = 0.55        # apartments (2-3 bays) with the lights on
_APARTMENT_WARM_CHANCE = 0.85       # ... with warm (incandescent) rather than cool light


def plan_floor_lighting(rng: random.Random, lighting: str) -> str:
    """One state per floor: 'dark' (nobody home / unused floor), 'band'
    (every window lit - a working office floor), or 'mixed' (lit and dark
    apartments / scattered offices). Drawn once per floor so the pattern
    is coherent across all four sides instead of per-window noise."""
    if rng.random() < _DARK_FLOOR_CHANCE.get(lighting, 0.3):
        return "dark"
    if lighting == "office" and rng.random() < _OFFICE_BAND_CHANCE:
        return "band"
    if lighting == "industrial":
        return "band" if rng.random() < 0.5 else "dark"
    return "mixed"


def window_lighting(rng: random.Random, columns: int, lighting: str, floor_state: str) -> List[Tuple[float, float]]:
    """(lit, warm) per window column of one floor face. Residential floors
    are split into apartments of 2-3 neighbouring bays that are lit or dark
    *together* (and mostly warm); office floors are lit in runs of bays
    with cool light, or wall to wall for a 'band' floor; industrial floors
    glow dimly and cool or not at all. Returns a list of `columns` pairs."""
    if columns <= 0:
        return []
    if floor_state == "dark":
        return [(0.0, 0.0)] * columns
    if lighting == "industrial":
        return [(0.45, 0.15)] * columns
    if lighting == "office":
        if floor_state == "band":
            return [(1.0, 0.2)] * columns
        result = []
        while len(result) < columns:
            run = rng.randint(2, 6)
            lit = rng.random() < 0.5
            result.extend([(1.0 if lit else 0.0, 0.25)] * run)
        return result[:columns]
    result = []
    while len(result) < columns:
        run = rng.randint(2, 3)
        lit = rng.random() < _APARTMENT_LIT_CHANCE
        warm = 1.0 if rng.random() < _APARTMENT_WARM_CHANCE else 0.0
        level = rng.uniform(0.6, 1.0) if lit else 0.0
        result.extend([(level, warm)] * run)
    return result[:columns]


@dataclass
class BuildingPlan:
    """One planned building.

    `footprint` is its ground outline on the map. `masses` describe its
    shape in its own coordinates, `center` and `angle` where those lie;
    without them the building is a plain prism over the footprint."""
    block_id: int
    footprint: List[Point]
    floors: int
    floor_height: float
    facade: FacadeType
    tint: float = 0.5                                    # 0..1, per-building brightness variation (see materials/city_mat.py)
    masses: Tuple[massing.Mass, ...] = ()
    center: Point = None
    angle: float = None
    uid: int = None                                      # names its random streams; default: the block id
    neighbours: List[Tuple[Box, float]] = field(default_factory=list)   # (box in own coordinates, height) of what stands next to it

    def __post_init__(self):
        if self.uid is None:
            self.uid = self.block_id
        if not self.masses:
            (ax, ay), (bx, by) = self.footprint[:2]
            self.angle = math.atan2(by - ay, bx - ax)
            turned = Box(0.0, 0.0, 0.0, 0.0, self.angle)
            x0, y0, x1, y1 = poly.bounds([turned.local(*p) for p in self.footprint])
            self.center = turned.world((x0 + x1) / 2.0, (y0 + y1) / 2.0)
            ring = tuple(self.frame.local(*p) for p in self.footprint)
            half_x, half_y = (x1 - x0) / 2.0, (y1 - y0) / 2.0
            self.masses = (massing.Mass((ring,), ((-half_x, -half_y, half_x, half_y),), self.floors),)

    @classmethod
    def shaped(cls, block_id, center, angle, masses, floor_height, facade, tint=0.5, uid=None) -> "BuildingPlan":
        """A building from its masses, placed at `center` and turned by `angle`."""
        frame = Box(*center, 0.0, 0.0, angle)
        ground = [mass for mass in masses if mass.base == 0]
        footprint = [frame.world(*p) for p in ground[0].rings[0]] if len(ground) == 1 else [
            frame.world(*p) for p in massing.rect_ring(poly.bounds([p for mass in ground for p in mass.rings[0]]))]
        return cls(block_id, footprint, max(mass.base + mass.floors for mass in masses), floor_height, facade, tint,
                   tuple(masses), tuple(center), angle, uid)

    @property
    def frame(self) -> Box:
        """Its own coordinate system on the map."""
        return Box(*self.center, 0.0, 0.0, self.angle)

    @property
    def rects(self):
        """The rectangles its ground masses cover, in its own coordinates."""
        return [rect for mass in self.masses if mass.base == 0 for rect in mass.rects]

    @property
    def boxes(self) -> List[Box]:
        """The same on the map: what nothing else may touch."""
        frame = self.frame
        return [Box(*frame.world((x0 + x1) / 2.0, (y0 + y1) / 2.0), (x1 - x0) / 2.0, (y1 - y0) / 2.0, self.angle)
                for x0, y0, x1, y1 in self.rects]

    @property
    def extent(self) -> massing.Rect:
        """The rectangle around all its ground masses, in its own coordinates."""
        rects = self.rects
        return min(r[0] for r in rects), min(r[1] for r in rects), max(r[2] for r in rects), max(r[3] for r in rects)

    @property
    def front(self) -> Tuple[Point, Point]:
        """The two ends of the wall with the entrance, in its own coordinates."""
        ring = self.masses[0].rings[0]
        return ring[0], ring[1]

    def moved(self, aside: float, back: float) -> "BuildingPlan":
        """The same building a few meters to the side or further back from its street."""
        x, y = self.frame.world(aside, back)
        dx, dy = x - self.center[0], y - self.center[1]
        return replace(self, center=(self.center[0] + dx, self.center[1] + dy), footprint=[(x + dx, y + dy) for x, y in self.footprint])

    def distance(self, x: float, y: float) -> float:
        """Meters from a map point to the nearest wall, 0 inside."""
        return min(box.distance(x, y) for box in self.boxes)


def detail_rng(uid: int, purpose: str) -> random.Random:
    """A per-building, per-purpose random stream that is stable across
    processes. The previous `hash((block_id, "detail"))` looked
    deterministic but isn't: Python randomizes str hashing per interpreter
    process (PYTHONHASHSEED), so a tuple containing a string hashes
    differently on every Blender launch - the same seed produced different
    rooftop units and furniture rotations on every run. Seeding
    random.Random with a *string* instead uses its own stable SHA-512
    based seeding, which is reproducible everywhere."""
    return random.Random(f"procgen_maps:{uid}:{purpose}")


def lot_width(preset, zone: str) -> float:
    """Meters of street a lot of that zone gets."""
    return preset.lot_width * LOT_WIDTHS.get(zone, 1.0)


def plan_buildings(lots: List[Lot], zone_by_block: Dict[int, str], preset, seed=None, radius: float = None
                   ) -> List[BuildingPlan]:
    """Decide which lots get a building, its shape, height and facade type."""
    rng = random.Random(f"procgen_maps:buildings:{preset.seed if seed is None else seed}")
    radius = radius or preset.radius
    plans = []
    for lot in lots:
        zone = zone_by_block.get(lot.block_id, "residential")
        if zone == "park" or rng.random() > preset.density or not lot.fronts:
            continue
        plan = _plan_on_lot(lot, zone, preset, rng, radius)
        if plan is not None:
            plans.append(plan)
    return plans


def _plan_on_lot(lot, zone, preset, rng, radius):
    # Tall in the middle of the city, lower toward its edge, with outliers everywhere.
    low, high = preset.building_height_range
    middle = 1.15 - 0.85 * min(1.0, math.hypot(*lot.center) / radius)
    height = low + (high - low) * rng.random() ** 1.3 * middle
    floors = max(1, round(height / preset.building_floor_height))

    if zone == "industrial":                # halls spread out, they do not pile up
        floors = max(1, round(floors ** rng.uniform(0.0, 0.7)))
    pool = [f for f in FACADE_TYPES if zone in f.zone_pool] or list(FACADE_TYPES)
    fitting = [f for f in pool if SITE_RULES[f.key].floors[0] <= floors <= SITE_RULES[f.key].floors[1]]
    kind = rng.choice(fitting or pool)
    rules, openness = SITE_RULES[kind.key], preset.openness

    # In a closed row everybody stands wall to wall; the more open the town, the fewer do.
    attached = rng.random() < max(rules.attached * (1.0 - openness), 1.0 - openness / _CLOSED_ROWS)
    yard = SETBACK_MARGIN + openness * rules.yard * rng.uniform(1.5, 6.0)
    side = 0.12 if attached else rng.uniform(1.2, 2.2) + 3.0 * openness * rng.random()
    max_width = rules.max_size[0] * (1.3 if attached else 1.0)
    site = envelope = None
    for front in lot.fronts[:3]:
        site = Site(lot, front)
        corner = site.street_side()
        sides = (yard if corner < 0 else side, yard if corner > 0 else side)
        envelope = site.envelope(yard, sides, 1.0 + 2.0 * openness, max_width, rules.max_size[1])
        if envelope is not None:
            break
    if envelope is None:
        return None
    width, depth = envelope.width, envelope.depth
    bar = rng.uniform(*rules.bar)
    shapes = [shape for shape in massing.possible_shapes(width, depth, floors)
              if shape in rules.shapes and (corner or shape != "corner")]
    weights = [rules.shapes[shape] * (2.5 if shape in ("L", "corner") and corner else 1.0) for shape in shapes]
    shape = rng.choices(shapes, weights)[0]
    if shape in ("bar", "corner", "rounded", "octagon"):
        depth = min(depth, bar)
    # A house too slim for its height would look like a chimney.
    floors = min(floors, max(1, int(4.2 * min(width, depth) / preset.building_floor_height)))
    masses = massing.masses(shape, width, depth, floors, rng, bar, corner)
    x0, y0, x1, y1 = _extent(masses)
    center = site.world((envelope.x0 + envelope.x1) / 2.0, envelope.y0 - y0)

    # Per-building jitter on the facade's own tuning so buildings sharing
    # a facade type don't look like identical copies.
    kind = dataclasses.replace(
        kind, window_frequency=min(1.0, max(0.05, kind.window_frequency + rng.uniform(-1, 1) * _WINDOW_FREQUENCY_JITTER)),
        width_pitch=kind.width_pitch * rng.uniform(1 - _WIDTH_PITCH_JITTER, 1 + _WIDTH_PITCH_JITTER))
    floor_height = preset.building_floor_height * rng.uniform(1 - _FLOOR_HEIGHT_JITTER, 1 + _FLOOR_HEIGHT_JITTER)
    return BuildingPlan.shaped(lot.block_id, center, site.angle, masses, floor_height, kind, rng.random(), uid=lot.id)


def _extent(masses):
    return poly.bounds([p for mass in masses for ring in mass.rings for p in ring])


def link_neighbours(plans: List[BuildingPlan]) -> None:
    """Tell every building what stands within two meters of it: walls behind
    a neighbour get no windows, and roofs do not reach into it."""
    index, owners = poly.BoxIndex(), []
    for number, plan in enumerate(plans):
        frame = plan.frame
        for mass in plan.masses:
            for x0, y0, x1, y1 in mass.rects if mass.base == 0 else ():
                index.add(Box(*frame.world((x0 + x1) / 2.0, (y0 + y1) / 2.0), (x1 - x0) / 2.0, (y1 - y0) / 2.0, plan.angle))
                owners.append((number, mass.floors * plan.floor_height))
    for number, plan in enumerate(plans):
        found, frame = set(), plan.frame
        for box in plan.boxes:
            near = box.grown(2.0)
            found.update(i for i in index.near(box.cx, box.cy, near.radius)
                         if owners[i][0] != number and near.overlaps(index.boxes[i]))
        plan.neighbours = [(index.boxes[i]._replace(cx=x, cy=y, angle=index.boxes[i].angle - plan.angle), owners[i][1])
                           for i in sorted(found) for x, y in [frame.local(index.boxes[i].cx, index.boxes[i].cy)]]


def build_building_meshes(plans: List[BuildingPlan], terrain_params=None, collection=None, detail="STANDARD"):
    """Build each BuildingPlan's shell as a mesh object, plus optional
    rooftop units and a furnished ground-floor interior.

    Returns (building_objects, extra_objects): `building_objects` are the
    actual building-shell meshes only (every one has the same material
    slots, safe for callers like ui/operators.py's _assign_city_material to
    bulk-assign into slot 0); `extra_objects` are the rooftop units, interior
    floor/ceiling slabs, interior lights, and furniture Empties - each of
    those already carries its own material (or, for lights/Empties, none at
    all), so mixing them into `building_objects` would break any caller that
    assumes every entry there is a building mesh."""
    from .. import terrain as terrain_gen
    from ...assets import factory
    from ...materials import city_mat

    building_objects = []
    extra_objects = []
    for index, plan in enumerate(plans):
        cx, cy = plan.center
        base_z = 0.0 if terrain_params is None else terrain_gen.sample_world_height(cx, cy, terrain_params)
        frame = plan.frame

        def spawn(asset_id, x, y, z, rotation):
            extra_objects.append(factory.spawn(asset_id, (*frame.world(x, y), base_z + z), rotation_z=rotation + plan.angle,
                                               collection=collection))

        roof_shape, parapet, roof_index = plan_roof(plan)
        obj = _build_single_building(f"{BUILDINGS_PREFIX}_{index}", plan, parapet=parapet, roof_shape=roof_shape,
                                     detail=getattr(facade, detail))
        obj.location, obj.rotation_euler = (cx, cy, base_z), (0.0, 0.0, plan.angle)
        obj["procgen_maps_frame"] = facade.style_for(plan).white_frames
        # The walls as boxes (min x, min y, min z, max x, max y, max z) in the
        # object's own space: colliders and LOD boxes must not grow with eaves and awnings.
        obj["procgen_maps_boxes"] = [value for x0, y0, z0, x1, y1, z1 in wall_boxes(plan) for value in (x0, y0, z0, x1, y1, z1)]
        obj["procgen_maps_front"] = [value for point in plan.front for value in point]
        obj["procgen_maps_facade_type"] = plan.facade.key
        obj["procgen_maps_material_index"] = city_mat.wall_index(plan.facade.material_index, plan.tint)
        obj["procgen_maps_tint"] = plan.tint
        obj["procgen_maps_block_id"] = plan.block_id
        # Read by materials/city_mat.py: ground-level grime and the floor-slab
        # lines need the building's own base height and floor pitch, and the
        # roof shader picks its gravel/tile color by roof_index.
        obj["procgen_maps_base_z"] = float(base_z)
        obj["procgen_maps_floor_height"] = float(plan.floor_height)
        obj["procgen_maps_roof_index"] = roof_index
        if collection is not None:
            collection.objects.link(obj)
        building_objects.append(obj)

        rng = detail_rng(plan.uid, "detail")
        top = max(plan.masses, key=lambda mass: mass.base + mass.floors)
        if roof_shape == "flat" and not top.roof.strip("flat") and plan.floors >= 2:
            x0, y0, x1, y1 = top.rects[0]
            mx, my, half_w, half_h = (x0 + x1) / 2.0, (y0 + y1) / 2.0, (x1 - x0) / 2.0, (y1 - y0) / 2.0
            roof_z = plan.floors * plan.floor_height - (facade.PARAPET_DROP if parapet or len(plan.masses) > 1 else 0.0)
            if rng.random() < _ROOFTOP_UNIT_CHANCE and min(half_w, half_h) > 3.0:
                spawn("rooftop_unit", mx + rng.uniform(-1.0, 1.0), my + rng.uniform(-1.0, 1.0), roof_z, rng.uniform(0, math.tau))
            # Taller flat roofs get a water tank and/or an antenna mast in a
            # corner, so skylines stop reading as a row of plain boxes.
            if plan.floors >= _ROOFTOP_TANK_MIN_FLOORS and rng.random() < _ROOFTOP_TANK_CHANCE and min(half_w, half_h) > 4.0:
                sx, sy = rng.choice((-1.0, 1.0)), rng.choice((-1.0, 1.0))
                cut = min(half_w, half_h) * 0.3 if len(top.rings[0]) > 4 else 0.0       # clear of cut corners
                spawn("rooftop_tank", mx + sx * (half_w - 2.2 - cut), my + sy * (half_h - 2.2 - cut), roof_z, rng.uniform(0, math.tau))
                if rng.random() < 0.5:
                    spawn("antenna_mast", mx - sx * (half_w - 1.5 - cut), my - sy * (half_h - 1.5 - cut), roof_z, 0.0)

        extra_objects.extend(_build_ground_floor_interior(plan, base_z, index, collection))

    return building_objects, extra_objects


def wall_boxes(plan: BuildingPlan) -> List[Tuple[float, ...]]:
    """(x0, y0, z0, x1, y1, z1) per wing and storey stack, in the building's own coordinates."""
    fh = plan.floor_height
    return [(x0, y0, mass.base * fh if mass.base else -facade.FOUNDATION * 0.35, x1, y1, (mass.base + mass.floors) * fh)
            for mass in plan.masses for x0, y0, x1, y1 in mass.rects]


def plan_roof(plan: BuildingPlan) -> Tuple[str, bool, int]:
    """(roof shape, parapet?, roof color index) of a building, from its own random stream."""
    rng = detail_rng(plan.uid, "roof")
    parapet = plan.facade.roof_style == "flat" and plan.floors >= 2 and rng.random() < _PARAPET_CHANCE
    index = 0 if plan.facade.roof_style == "flat" else rng.randint(1, 3)
    shape = pick_roof_shape(rng, plan.facade)
    if shape != "flat" and (plan.floors > facade.TALL_FLOORS or not all(massing.is_rectangular(mass) for mass in plan.masses)):
        return "flat", True, 0                       # no tiled gable on a high-rise or over a cut corner
    return shape, parapet, index


def pick_roof_shape(rng: random.Random, facade: FacadeType) -> str:
    """'flat' | 'gable' | 'hip' | 'sawtooth' for one building, drawn from the
    building's roof rng: factory halls mostly get a sawtooth, houses a hip
    roof now and then instead of the gable. Pure Python, unit-tested."""
    if facade.roof_style == "flat":
        return "flat"
    if facade.key == "factory_hall":
        return "sawtooth" if rng.random() < _SAWTOOTH_CHANCE else "gable"
    if facade.key in ("townhouse", "cottage"):
        return "hip" if rng.random() < _HIP_ROOF_CHANCE else "gable"
    return "gable"


class _NightLights:
    """The night-light rules of one facade, as facade.build() asks for them."""

    def __init__(self, kind):
        self.kind = kind

    def floor(self, rng):
        """One state for a whole floor, see plan_floor_lighting."""
        return plan_floor_lighting(rng, self.kind)

    def __call__(self, rng, columns, state):
        return window_lighting(rng, columns, self.kind, state)


def _build_single_building(name, plan: BuildingPlan, parapet: bool = False, roof_shape=None,
                           detail: int = facade.STANDARD):
    """One building shell (facade.py's arrays) as a mesh object."""
    import bpy

    from ...materials import city_mat

    if roof_shape is None:
        roof_shape = "flat" if plan.facade.roof_style == "flat" else "gable"
    shell = facade.build(plan, roof_shape, parapet, detail, _NightLights(plan.facade.lighting),
                         lambda purpose: detail_rng(plan.uid, purpose))
    faces = len(shell.slots)
    mesh = bpy.data.meshes.new(name)
    mesh.vertices.add(faces * 4)
    mesh.vertices.foreach_set("co", shell.verts.ravel())
    mesh.loops.add(faces * 4)
    mesh.loops.foreach_set("vertex_index", np.arange(faces * 4, dtype=np.int32))
    mesh.polygons.add(faces)
    mesh.polygons.foreach_set("loop_start", np.arange(0, faces * 4, 4, dtype=np.int32))
    mesh.polygons.foreach_set("material_index", shell.slots)
    mesh.update(calc_edges=True)
    for attribute, values in ((WINDOW_LIT_ATTRIBUTE, shell.lit), (WINDOW_WARM_ATTRIBUTE, shell.warm),
                              (WINDOW_ROOM_ATTRIBUTE, shell.room), (WINDOW_SEED_ATTRIBUTE, shell.seed)):
        mesh.attributes.new(attribute, 'FLOAT', 'FACE').data.foreach_set("value", values)
    for layer, columns in ((PANE_LOW_UV, shell.corner[:, :2]), (PANE_HIGH_UV, shell.corner[:, 2:])):
        mesh.uv_layers.new(name=layer, do_init=False).data.foreach_set("uv", columns.ravel())

    # Slot 0 (wall) is left empty here - ui/operators.py assigns the shared
    # city facade material into it after building every object, so material
    # count stays flat regardless of city size.
    mesh.materials.append(None)
    for material in (city_mat.get_or_create_window_material(), city_mat.get_or_create_roof_material(),
                     city_mat.get_or_create_trim_material(), city_mat.get_or_create_awning_material(),
                     city_mat.get_or_create_stone_material()):
        mesh.materials.append(material)
    obj = bpy.data.objects.new(name, mesh)
    if shell.vents:
        obj["procgen_maps_vents"] = [float(value) for vent in shell.vents for value in vent]
    return obj


_INTERIOR_WALL_MARGIN = 0.3     # meters inset from the exterior shell
_INTERIOR_FURNITURE_SLOTS = ((-0.5, -0.5), (0.5, 0.5), (0.5, -0.5), (-0.5, 0.5))


def _build_ground_floor_interior(plan: BuildingPlan, base_z: float, index: int, collection):
    """Build a simple furnished ground-floor room: a floor slab, a ceiling
    slab, a warm interior point light, and 2-3 facade-appropriate furniture
    pieces (assets/library.py's FURNITURE_BY_FACADE) - visible from outside
    through the transmissive window/entrance glass. Upper floors are left as
    shell-only for performance (a real ceiling-to-ceiling interior per floor
    on a 30-story Metropole tower would add tens of thousands of objects for
    almost no visible payoff at normal camera distances)."""
    import bpy

    from ...assets import factory, library
    from ...materials import prop_mat

    frame = plan.frame
    rooms = [(x0 + _INTERIOR_WALL_MARGIN, y0 + _INTERIOR_WALL_MARGIN, x1 - _INTERIOR_WALL_MARGIN, y1 - _INTERIOR_WALL_MARGIN)
             for x0, y0, x1, y1 in plan.rects]
    rooms = [room for room in rooms if room[2] - room[0] > 1.2 and room[3] - room[1] > 1.2]
    if not rooms:
        return []
    x0, y0, x1, y1 = rooms[0]
    cx, cy, half_w, half_h = (x0 + x1) / 2.0, (y0 + y1) / 2.0, (x1 - x0) / 2.0, (y1 - y0) / 2.0

    created = []
    for part, z in (("Floor", 0.05), ("Ceiling", plan.floor_height - 0.15)):
        created.append(_build_slabs(f"{BUILDINGS_PREFIX}_{index}_Interior{part}", rooms,
                                    prop_mat.get_or_create_prop_material(f"interior_{part.lower()}")))
        created[-1].location, created[-1].rotation_euler = (*plan.center, base_z + z), (0.0, 0.0, plan.angle)

    light_data = bpy.data.lights.new(f"{BUILDINGS_PREFIX}_{index}_InteriorLight", type='POINT')
    light_data.energy = 20.0
    light_data.color = (1.0, 0.92, 0.75)
    light_obj = bpy.data.objects.new(f"{BUILDINGS_PREFIX}_{index}_InteriorLight", light_data)
    light_obj.location = (*frame.world(cx, cy), base_z + plan.floor_height * 0.7)
    created.append(light_obj)
    if collection is not None:
        for obj in created:
            collection.objects.link(obj)

    rng = detail_rng(plan.uid, "furniture")
    furniture_ids = library.FURNITURE_BY_FACADE.get(plan.facade.key, [])
    for slot_index, asset_id in enumerate(furniture_ids):
        slot_x, slot_y = _INTERIOR_FURNITURE_SLOTS[slot_index % len(_INTERIOR_FURNITURE_SLOTS)]
        x, y = frame.world(cx + slot_x * half_w * 0.6, cy + slot_y * half_h * 0.6)
        created.append(factory.spawn(asset_id, (x, y, base_z + 0.05), rotation_z=rng.uniform(0, math.tau), collection=collection))

    return created


def _build_slabs(name, rects, material):
    """Flat quads at z = 0, one per rectangle."""
    import bpy

    verts = [(x, y, 0.0) for rect in rects for x, y in massing.rect_ring(rect)]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], [tuple(range(i, i + 4)) for i in range(0, len(verts), 4)])
    mesh.update(calc_edges=True)
    mesh.materials.append(material)
    return bpy.data.objects.new(name, mesh)


