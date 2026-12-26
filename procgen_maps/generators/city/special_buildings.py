"""Special buildings: supermarket, police station, hospital, fire station,
school, church and town hall - unique, zone-targeted building types placed
by explicit selection logic (a fixed number per city, on suitable blocks)
rather than the random per-lot facade pick of buildings.plan_buildings.

They run first and take the lot they need out of a block; what is left of
the block (`rest`) is divided into ordinary lots afterwards.

Reuses buildings.BuildingPlan/FacadeType directly (identical shape, so the
exact same mesh construction applies): each special type is just a
FacadeType with its own material_index (extended range 12-18 in
materials/city_mat.py's facade color ramp) and a fixed floor count/height
instead of one randomly rolled per building.
`build_special_building_meshes` calls buildings.build_building_meshes for
the shared shell/window/roof/interior construction, then adds an
illuminated sign (a real Blender Text object, not a texture) and, for
hospitals, a rooftop helipad marking.
"""
import math
import random
from dataclasses import dataclass
from typing import Dict, List, Tuple

from ...utils.polygon import Point
from . import buildings, facade, lots as lot_planning, massing
from .buildings import BuildingPlan, FacadeType
from .layout import Block
from .parking import ParkingLotSpec
from .setback import SETBACK_MARGIN

SPECIAL_BUILDINGS_PREFIX = "ProcgenMaps_Special"
SPECIAL_UID_BASE = 200000          # their random streams, clear of every lot id
_PARKING_DEPTH = 15.5              # meters of parking lot in front of a supermarket: two rows and an aisle


@dataclass(frozen=True)
class SpecialBuildingSpec:
    """One special building kind: facade, size, shape, sign text, which zone it wants."""
    facade: FacadeType
    sign_text: str                      # "" = no sign
    sign_color: Tuple[float, float, float, float]
    floors: int
    floor_height: float
    size: Tuple[float, float]           # the largest envelope it uses (width, depth)
    shapes: Tuple[str, ...]             # massing.py shapes, best first; the first that fits is used
    min_blocks_required: int            # skip this type entirely in cities smaller than this
    per_blocks: int = 0                 # one more for every so many blocks
    central: bool = False               # stands near the middle of the city instead of on the largest block
    bar: float = 14.0                   # depth of its main wing


SPECIAL_BUILDING_SPECS: Tuple[SpecialBuildingSpec, ...] = (
    SpecialBuildingSpec(
        FacadeType("church", ("residential", "commercial"), 0.9, 4.2, "peaked", 17),
        "", (1.0, 1.0, 1.0, 1.0), 6, 3.6, (14.0, 34.0), ("church",), 5, 60, True),
    SpecialBuildingSpec(
        FacadeType("town_hall", ("commercial", "residential"), 0.8, 3.0, "peaked", 18),
        "", (1.0, 1.0, 1.0, 1.0), 3, 3.8, (30.0, 16.0), ("town_hall",), 10, 0, True),
    SpecialBuildingSpec(
        FacadeType("supermarket", ("commercial",), 0.35, 4.0, "flat", 12),
        "SUPERMARKET", (0.1, 0.65, 0.25, 1.0), 1, 5.5, (40.0, 24.0 + _PARKING_DEPTH), ("bar",), 6, 45, bar=24.0),
    SpecialBuildingSpec(
        FacadeType("police_station", ("commercial", "residential"), 0.5, 3.2, "flat", 13),
        "POLICE", (0.1, 0.3, 0.9, 1.0), 2, 3.4, (34.0, 28.0), ("L", "bar"), 18),
    SpecialBuildingSpec(
        FacadeType("hospital", ("commercial", "residential"), 0.6, 3.0, "flat", 14),
        "HOSPITAL", (0.9, 0.1, 0.1, 1.0), 5, 3.4, (58.0, 40.0), ("U", "T", "L", "bar"), 24, bar=20.0),
    SpecialBuildingSpec(
        FacadeType("fire_station", ("commercial", "industrial"), 0.3, 3.5, "flat", 15),
        "FIRE STATION", (0.95, 0.15, 0.1, 1.0), 1, 5.0, (30.0, 20.0), ("bar",), 18, bar=18.0),
    SpecialBuildingSpec(
        FacadeType("school", ("residential", "commercial"), 0.55, 3.2, "flat", 16),
        "SCHOOL", (0.95, 0.75, 0.15, 1.0), 2, 3.2, (56.0, 40.0), ("forecourt", "U", "L", "bar"), 14),
)

SPECIAL_SPEC_BY_KEY: Dict[str, SpecialBuildingSpec] = {spec.facade.key: spec for spec in SPECIAL_BUILDING_SPECS}


@dataclass
class SpecialSites:
    """What the special buildings take: plans, their lots, parking, and the rest of their blocks."""
    plans: List[BuildingPlan]
    lots: List[lot_planning.Lot]
    parking: List[ParkingLotSpec]
    rest: Dict[int, List[List[Point]]]          # block id -> polygons still free


def plan_special_buildings(blocks: List[Block], zone_by_block: Dict[int, str], preset, seed=None) -> SpecialSites:
    """Give every special building type its lot: on the largest block of an
    allowed zone, or for a church and a town hall the one nearest to the
    middle of the city. One special building per block."""
    rng = random.Random(f"procgen_maps:special:{preset.seed if seed is None else seed}")
    sites = SpecialSites([], [], [], {})
    free = [block for block in blocks if zone_by_block.get(block.id) != "park"]
    for spec in SPECIAL_BUILDING_SPECS:
        if len(blocks) < spec.min_blocks_required:
            continue
        wanted = 1 + (len(blocks) // spec.per_blocks if spec.per_blocks else 0)
        order = sorted((block for block in free if block.id not in sites.rest),
                       key=lambda b: (zone_by_block.get(b.id) not in spec.facade.zone_pool,
                                      math.hypot(*b.center) if spec.central else -b.area))
        for block in order[:12]:
            if wanted == 0:
                break
            wanted -= _place(spec, block, preset, rng, sites)
    return sites


def _place(spec, block, preset, rng, sites) -> bool:
    """Put one `spec` on `block`; False if it does not fit there."""
    width = min(spec.size) * 0.5 + max(spec.size) * 0.5 + 4.0
    pieces = lot_planning.divide(block.polygon, width, rng)
    best = None
    for index, polygon in enumerate(pieces):
        lot = lot_planning.Lot(SPECIAL_UID_BASE + len(sites.plans), block.id, polygon,
                               lot_planning.street_fronts(polygon, block.polygon))
        for front in lot.fronts[:2]:
            site = lot_planning.Site(lot, front)
            envelope = site.envelope(SETBACK_MARGIN + 0.6, (1.2, 1.2), 1.0, *spec.size, min_width=11.0, min_depth=9.0)
            if envelope is not None and (best is None or envelope.width * envelope.depth > best[0]):
                best = (envelope.width * envelope.depth, index, site, envelope)
    if best is None or best[0] < 0.25 * spec.size[0] * spec.size[1]:
        return False
    _size, index, site, envelope = best
    width, depth, y0 = envelope.width, envelope.depth, envelope.y0
    key = spec.facade.key
    if key == "supermarket":
        if depth < _PARKING_DEPTH + 10.0:
            return False
        center = site.world((envelope.x0 + envelope.x1) / 2.0, y0 + (_PARKING_DEPTH - 1.5) / 2.0)
        sites.parking.append(ParkingLotSpec(block.id, *center, width / 2.0, (_PARKING_DEPTH - 1.5) / 2.0, site.angle))
        depth, y0 = depth - _PARKING_DEPTH, y0 + _PARKING_DEPTH
    if key == "church":
        masses = massing.church(width, depth, rng)
    elif key == "town_hall":
        masses = massing.town_hall(width, min(depth, spec.bar), spec.floors, rng)
    else:
        possible = massing.possible_shapes(width, depth, spec.floors)
        shape = next(shape for shape in spec.shapes if shape in possible)
        masses = massing.masses(shape, width, depth, spec.floors, rng, spec.bar, site.street_side())
    bottom = min(y for mass in masses for _x, y in mass.rings[0])
    center = site.world((envelope.x0 + envelope.x1) / 2.0, y0 - bottom)
    sites.plans.append(BuildingPlan.shaped(block.id, center, site.angle, masses, spec.floor_height, spec.facade, rng.random(),
                                           uid=site.lot.id))
    sites.lots.append(site.lot)
    sites.rest[block.id] = [polygon for i, polygon in enumerate(pieces) if i != index]
    return True


def build_special_building_meshes(plans: List[BuildingPlan], terrain_params=None, collection=None, detail="STANDARD"):
    """Builds the shells via buildings.build_building_meshes (identical
    construction to regular buildings - same windows/roof/interior/material
    slots), then adds an illuminated sign Text object per building and a
    rooftop helipad marking for hospitals.

    Returns (building_objects, extra_objects) in the same shape as
    buildings.build_building_meshes."""
    building_objects, extra_objects = buildings.build_building_meshes(plans, terrain_params, collection=collection,
                                                                      detail=detail)

    for index, (plan, obj) in enumerate(zip(plans, building_objects)):
        spec = SPECIAL_SPEC_BY_KEY.get(plan.facade.key)
        if spec is None:
            continue
        obj["procgen_maps_special_type"] = plan.facade.key
        base_z = obj.location.z

        if spec.sign_text:
            sign_obj = _build_sign(f"{SPECIAL_BUILDINGS_PREFIX}_{index}_Sign", plan, spec, base_z)
            if collection is not None:
                collection.objects.link(sign_obj)
            extra_objects.append(sign_obj)

        if plan.facade.key == "hospital":
            for helipad_part in _build_helipad(f"{SPECIAL_BUILDINGS_PREFIX}_{index}_Helipad", plan, base_z):
                if collection is not None:
                    collection.objects.link(helipad_part)
                extra_objects.append(helipad_part)

    return building_objects, extra_objects


def _build_sign(name, plan: BuildingPlan, spec: SpecialBuildingSpec, base_z: float):
    """A real Blender Text object (not a texture) mounted on the entrance
    wall, so the building type is actually readable."""
    import bpy

    (ax, ay), (bx, by) = plan.front
    length = math.dist((ax, ay), (bx, by))
    # Gates reach up to 62 % of the ground floor: their sign goes on the wall above.
    above_gates = facade.style_for(plan).front == "gate"
    sign_z = base_z + spec.floor_height * (0.79 if above_gates else 0.65)

    curve = bpy.data.curves.new(name, type='FONT')
    curve.body = spec.sign_text
    curve.size = min(1.1, length / max(6, len(spec.sign_text)))
    curve.align_x = 'CENTER'
    curve.align_y = 'CENTER'
    curve.extrude = 0.04
    curve.materials.append(_get_or_create_sign_material(plan.facade.key, spec.sign_color))

    obj = bpy.data.objects.new(name, curve)
    outward = 0.2 / length
    obj.location = (*plan.frame.world((ax + bx) / 2.0 + (by - ay) * outward, (ay + by) / 2.0 - (bx - ax) * outward), sign_z)
    # A Font object's local +Z (front, the side you read) starts facing
    # world +Z with +Y as "up the page" - rotating 90 degrees around X
    # points +Z at world -Y (toward someone standing at the entrance
    # looking back at the building) while +Y (up-page) maps to world +Z,
    # so the text ends up upright and readable, not sideways or backwards.
    obj.rotation_euler = (math.pi / 2.0, 0.0, plan.angle + math.atan2(by - ay, bx - ax))
    return obj


def _build_helipad(name, plan: BuildingPlan, base_z: float):
    """A circular landing pad with a flat 'H' marking on the hospital's
    roof - built the same way as generators/city/streets.py's intersection
    fans (a vertex-fan disc)."""
    import bpy

    x0, y0, x1, y1 = plan.rects[0]
    cx, cy = plan.frame.world((x0 + x1) / 2.0, (y0 + y1) / 2.0)
    roof_z = base_z + plan.floors * plan.floor_height + 0.05
    radius = min(x1 - x0, y1 - y0) * 0.28

    sides = 16
    verts = [(cx, cy, roof_z)]
    for i in range(sides):
        angle = (2 * math.pi * i) / sides
        verts.append((cx + radius * math.cos(angle), cy + radius * math.sin(angle), roof_z))
    faces = [(0, i + 1, (i + 1) % sides + 1) for i in range(sides)]

    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    mesh.update(calc_edges=True)
    mesh.materials.append(_get_or_create_helipad_material())
    pad_obj = bpy.data.objects.new(name, mesh)

    label_curve = bpy.data.curves.new(name + "_Label", type='FONT')
    label_curve.body = "H"
    label_curve.size = radius * 0.8
    label_curve.align_x = 'CENTER'
    label_curve.align_y = 'CENTER'
    label_curve.extrude = 0.02
    label_curve.materials.append(_get_or_create_sign_material("helipad_h", (1.0, 1.0, 1.0, 1.0)))
    label_obj = bpy.data.objects.new(name + "_Label", label_curve)
    # Lying flat facing up (+Z) is the Font object's default orientation,
    # which is already correct for a marking read from directly above.
    label_obj.location, label_obj.rotation_euler = (cx, cy, roof_z + 0.03), (0.0, 0.0, plan.angle)

    return [pad_obj, label_obj]


def _get_or_create_sign_material(key, color):
    import bpy

    name = f"ProcgenMaps_Sign_{key}"
    existing = bpy.data.materials.get(name)
    if existing is not None:
        return existing

    from ...materials import atmosphere

    mat = bpy.data.materials.new(name)
    mat.diffuse_color = color
    mat.use_nodes = True
    bsdf = next((n for n in mat.node_tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled"), None)
    if bsdf is not None:
        bsdf.inputs["Base Color"].default_value = color
        bsdf.inputs["Emission Color"].default_value = color
        bsdf.inputs["Emission Strength"].default_value = 1.2
    atmosphere.apply_haze(mat)
    return mat


def _get_or_create_helipad_material():
    import bpy

    name = "ProcgenMaps_Helipad"
    existing = bpy.data.materials.get(name)
    if existing is not None:
        return existing

    from ...materials import atmosphere

    color = (0.85, 0.15, 0.15, 1.0)
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = color
    mat.use_nodes = True
    bsdf = next((n for n in mat.node_tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled"), None)
    if bsdf is not None:
        bsdf.inputs["Base Color"].default_value = color
        bsdf.inputs["Roughness"].default_value = 0.6
    atmosphere.apply_haze(mat)
    return mat
