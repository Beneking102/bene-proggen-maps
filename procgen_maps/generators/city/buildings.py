"""Procedural building generation: 12 facade archetypes over block footprints.

`plan_buildings` is pure Python: decides which blocks get a building, how
tall, and which facade type, from a data table of facade parameters, with
per-building jitter on window frequency/pitch/floor height so buildings
sharing a facade type don't look identical. `build_building_meshes` is the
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
from dataclasses import dataclass
from typing import Dict, List, Tuple

import numpy as np

from . import facade
from .layout import Block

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
    """One planned building: block id, footprint polygon, floors, floor height, facade, tint."""
    block_id: int
    footprint: List[Tuple[float, float]]
    floors: int
    floor_height: float
    facade: FacadeType
    tint: float = 0.5  # 0..1, per-building brightness variation (see materials/city_mat.py)


def plan_buildings(blocks: List[Block], zone_by_block: Dict[int, str], preset, seed=None,
                   street_graph=None) -> List[BuildingPlan]:
    """Decide which blocks get a building, how tall, and which facade type.

    With `street_graph` (a streets.StreetGraph), every footprint is also
    pulled back from the surrounding roads so a sidewalk plus a strip of
    ground fits between the asphalt and the wall - see setback.py for why
    the block-fraction shrink alone left most buildings standing in the
    road."""
    from . import setback

    rng = np.random.default_rng(preset.seed if seed is None else seed)
    plans: List[BuildingPlan] = []
    roads = setback.roads_from_graph(street_graph, preset) if street_graph is not None else []

    for block in blocks:
        zone = zone_by_block.get(block.id, "residential")
        if zone == "park":
            continue
        if rng.random() > preset.density:
            continue

        pool = [f for f in FACADE_TYPES if zone in f.zone_pool] or list(FACADE_TYPES)
        facade = pool[rng.integers(0, len(pool))]

        # Per-building jitter on the facade's own tuning so buildings sharing
        # a facade type don't look like identical copies.
        jittered_frequency = float(np.clip(
            facade.window_frequency + rng.uniform(-_WINDOW_FREQUENCY_JITTER, _WINDOW_FREQUENCY_JITTER), 0.05, 1.0))
        jittered_pitch = facade.width_pitch * float(rng.uniform(1 - _WIDTH_PITCH_JITTER, 1 + _WIDTH_PITCH_JITTER))
        facade = dataclasses.replace(facade, window_frequency=jittered_frequency, width_pitch=jittered_pitch)

        min_h, max_h = preset.building_height_range
        height = rng.uniform(min_h, max_h)
        floors = max(1, round(height / preset.building_floor_height))
        floor_height = preset.building_floor_height * float(
            rng.uniform(1 - _FLOOR_HEIGHT_JITTER, 1 + _FLOOR_HEIGHT_JITTER))

        shrink = rng.uniform(0.75, 0.95)
        cx, cy = block.center
        hw = block.half_size[0] * shrink
        hh = block.half_size[1] * shrink
        if roads:
            limit_w, limit_h = setback.shrink_footprint_for_setback(
                block.center, block.half_size, setback.roads_near(block.center, block.half_size, roads))
            hw, hh = min(hw, limit_w), min(hh, limit_h)
        footprint = [(cx - hw, cy - hh), (cx + hw, cy - hh), (cx + hw, cy + hh), (cx - hw, cy + hh)]
        tint = float(rng.random())

        plans.append(BuildingPlan(block.id, footprint, floors, floor_height, facade, tint))

    return plans


def detail_rng(block_id: int, purpose: str) -> random.Random:
    """A per-building, per-purpose random stream that is stable across
    processes. The previous `hash((block_id, "detail"))` looked
    deterministic but isn't: Python randomizes str hashing per interpreter
    process (PYTHONHASHSEED), so a tuple containing a string hashes
    differently on every Blender launch - the same seed produced different
    rooftop units and furniture rotations on every run. Seeding
    random.Random with a *string* instead uses its own stable SHA-512
    based seeding, which is reproducible everywhere."""
    return random.Random(f"procgen_maps:{block_id}:{purpose}")


def build_building_meshes(plans: List[BuildingPlan], terrain_params=None, collection=None, detail="STANDARD"):
    """Extrude each BuildingPlan's footprint into a mesh object, plus an
    optional rooftop unit and a furnished ground-floor interior.

    Returns (building_objects, extra_objects): `building_objects` are the
    actual building-shell meshes only (every one has the same 2 material
    slots, safe for callers like ui/operators.py's _assign_city_material to
    bulk-assign into slot 0); `extra_objects` are the rooftop units, interior
    floor/ceiling slabs, interior lights, and furniture Empties - each of
    those already carries its own material (or, for lights/Empties, none at
    all), so mixing them into `building_objects` would break any caller that
    assumes every entry there is a building mesh."""
    from .. import terrain as terrain_gen
    from ...assets import factory

    building_objects = []
    extra_objects = []
    for index, plan in enumerate(plans):
        base_z = 0.0
        cx = sum(p[0] for p in plan.footprint) / len(plan.footprint)
        cy = sum(p[1] for p in plan.footprint) / len(plan.footprint)
        if terrain_params is not None:
            base_z = terrain_gen.sample_world_height(cx, cy, terrain_params)

        roof_rng = detail_rng(plan.block_id, "roof")
        parapet = plan.facade.roof_style == "flat" and plan.floors >= 2 and roof_rng.random() < _PARAPET_CHANCE
        roof_index = 0 if plan.facade.roof_style == "flat" else roof_rng.randint(1, 3)
        roof_shape = pick_roof_shape(roof_rng, plan.facade)
        if plan.floors > facade.TALL_FLOORS and roof_shape != "flat":
            roof_shape, roof_index, parapet = "flat", 0, True       # no tiled gable on a high-rise

        obj = _build_single_building(f"{BUILDINGS_PREFIX}_{index}", plan, base_z, parapet=parapet,
                                     roof_shape=roof_shape, detail=getattr(facade, detail))
        obj["procgen_maps_frame"] = facade.style_for(plan).white_frames
        # The footprint's half size: colliders and LOD boxes must not grow with eaves and awnings.
        obj["procgen_maps_half_x"] = (max(p[0] for p in plan.footprint) - min(p[0] for p in plan.footprint)) / 2.0
        obj["procgen_maps_half_y"] = (max(p[1] for p in plan.footprint) - min(p[1] for p in plan.footprint)) / 2.0
        obj["procgen_maps_facade_type"] = plan.facade.key
        obj["procgen_maps_material_index"] = plan.facade.material_index
        obj["procgen_maps_tint"] = plan.tint
        obj["procgen_maps_block_id"] = plan.block_id
        # Read by materials/city_mat.py: ground-level grime and the floor-slab
        # lines need the building's own base height and floor pitch, and the
        # roof shader picks its gravel/tile color by roof_index.
        obj["procgen_maps_base_z"] = float(base_z)
        obj["procgen_maps_floor_height"] = float(plan.floor_height)
        # Where base_z was sampled: balconies/awnings shift the mesh's
        # bounding box, so validation.py reads this instead of the bbox.
        obj["procgen_maps_center_x"] = float(cx)
        obj["procgen_maps_center_y"] = float(cy)
        obj["procgen_maps_roof_index"] = roof_index
        if collection is not None:
            collection.objects.link(obj)
        building_objects.append(obj)

        rng = detail_rng(plan.block_id, "detail")
        if plan.facade.roof_style == "flat" and plan.floors >= 2:
            roof_z = base_z + plan.floors * plan.floor_height - (facade.PARAPET_DROP if parapet else 0.0)
            if rng.random() < _ROOFTOP_UNIT_CHANCE:
                unit = factory.spawn("rooftop_unit", (cx + rng.uniform(-1.0, 1.0), cy + rng.uniform(-1.0, 1.0), roof_z),
                                      rotation_z=rng.uniform(0, math.tau), collection=collection)
                extra_objects.append(unit)
            # Taller flat roofs get a water tank and/or an antenna mast in a
            # corner, so skylines stop reading as a row of plain boxes.
            if plan.floors >= _ROOFTOP_TANK_MIN_FLOORS and rng.random() < _ROOFTOP_TANK_CHANCE:
                half_w = (max(p[0] for p in plan.footprint) - min(p[0] for p in plan.footprint)) / 2.0
                half_h = (max(p[1] for p in plan.footprint) - min(p[1] for p in plan.footprint)) / 2.0
                if half_w > 4.0 and half_h > 4.0:
                    sx, sy = rng.choice((-1.0, 1.0)), rng.choice((-1.0, 1.0))
                    extra_objects.append(factory.spawn(
                        "rooftop_tank", (cx + sx * (half_w - 2.2), cy + sy * (half_h - 2.2), roof_z),
                        rotation_z=rng.uniform(0, math.tau), collection=collection))
                    if rng.random() < 0.5:
                        extra_objects.append(factory.spawn(
                            "antenna_mast", (cx - sx * (half_w - 1.5), cy - sy * (half_h - 1.5), roof_z),
                            collection=collection))

        extra_objects.extend(_build_ground_floor_interior(plan, base_z, index, collection))

    return building_objects, extra_objects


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


def _build_single_building(name, plan: BuildingPlan, base_z: float, parapet: bool = False, roof_shape=None,
                           detail: int = facade.STANDARD):
    """One building shell (facade.py's arrays) as a mesh object."""
    import bpy

    from ...materials import city_mat

    if roof_shape is None:
        roof_shape = "flat" if plan.facade.roof_style == "flat" else "gable"
    shell = facade.build(plan, base_z, roof_shape, parapet, detail, _NightLights(plan.facade.lighting),
                         lambda purpose: detail_rng(plan.block_id, purpose))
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
    return bpy.data.objects.new(name, mesh)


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

    min_x = min(p[0] for p in plan.footprint)
    max_x = max(p[0] for p in plan.footprint)
    min_y = min(p[1] for p in plan.footprint)
    max_y = max(p[1] for p in plan.footprint)
    cx, cy = (min_x + max_x) / 2.0, (min_y + max_y) / 2.0
    half_w = (max_x - min_x) / 2.0 - _INTERIOR_WALL_MARGIN
    half_h = (max_y - min_y) / 2.0 - _INTERIOR_WALL_MARGIN
    if half_w <= 0.6 or half_h <= 0.6:
        return []

    floor_z = base_z + 0.05
    ceiling_z = base_z + plan.floor_height - 0.15

    floor_obj = _build_flat_quad(f"{BUILDINGS_PREFIX}_{index}_InteriorFloor", cx, cy, half_w, half_h, floor_z,
                                  prop_mat.get_or_create_prop_material("interior_floor"))
    ceiling_obj = _build_flat_quad(f"{BUILDINGS_PREFIX}_{index}_InteriorCeiling", cx, cy, half_w, half_h, ceiling_z,
                                   prop_mat.get_or_create_prop_material("interior_ceiling"))

    light_data = bpy.data.lights.new(f"{BUILDINGS_PREFIX}_{index}_InteriorLight", type='POINT')
    light_data.energy = 20.0
    light_data.color = (1.0, 0.92, 0.75)
    light_obj = bpy.data.objects.new(f"{BUILDINGS_PREFIX}_{index}_InteriorLight", light_data)
    light_obj.location = (cx, cy, base_z + plan.floor_height * 0.7)

    created = [floor_obj, ceiling_obj, light_obj]
    if collection is not None:
        for obj in created:
            collection.objects.link(obj)

    rng = detail_rng(plan.block_id, "furniture")
    furniture_ids = library.FURNITURE_BY_FACADE.get(plan.facade.key, [])
    for slot_index, asset_id in enumerate(furniture_ids):
        slot_x, slot_y = _INTERIOR_FURNITURE_SLOTS[slot_index % len(_INTERIOR_FURNITURE_SLOTS)]
        x = cx + slot_x * half_w * 0.6
        y = cy + slot_y * half_h * 0.6
        empty = factory.spawn(asset_id, (x, y, floor_z), rotation_z=rng.uniform(0, math.tau), collection=collection)
        created.append(empty)

    return created


def _build_flat_quad(name, cx, cy, half_w, half_h, z, material):
    import bpy

    verts = [(cx - half_w, cy - half_h, z), (cx + half_w, cy - half_h, z),
             (cx + half_w, cy + half_h, z), (cx - half_w, cy + half_h, z)]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], [(0, 1, 2, 3)])
    mesh.update(calc_edges=True)
    mesh.materials.append(material)
    return bpy.data.objects.new(name, mesh)
