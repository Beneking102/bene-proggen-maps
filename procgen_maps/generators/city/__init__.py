"""City generator: orchestrates layout -> zones -> streets -> buildings -> props.

No bpy.types classes live in this package (operators live in ui/operators.py);
register()/unregister() are no-ops kept for the subpackage registration
contract used by procgen_maps/generators/__init__.py.
"""
from dataclasses import dataclass

from . import buildings, countryside, dressing, layout, parking, parks, props, signage, special_buildings, streets, water, zones  # noqa: F401
from .. import ground
from ...materials import pbr

CITY_ROOT_COLLECTION_NAME = "ProcgenMaps_City"


def register():
    pass


def unregister():
    pass


@dataclass
class CityPlan:
    """Everything the pure-Python planning stages decide before any mesh is
    built. `plan_city` produces it; `generate_city` builds it; the
    validator (procgen_maps/validation.py) and the multi-seed fuzz tests
    check it without Blender."""
    layout: layout.CityLayout
    zone_by_block: dict
    street_graph: streets.StreetGraph
    building_plans: list
    special_building_plans: list
    prop_placements: list
    sign_placements: list
    parking_lot_specs: list
    park_specs: list = None
    village_plans: list = None

    @property
    def river(self):
        return self.layout.river

    @property
    def all_building_plans(self):
        return self.building_plans + self.special_building_plans


def plan_city(preset, terrain_params=None, seed=None) -> CityPlan:
    """Run every pure planning stage (layout -> zones -> street graph ->
    special/regular buildings -> parking -> props -> signage) and return
    the plain-data result. No bpy anywhere in here, so this is what the
    pytest suite runs over many seeds."""
    import random

    city_layout = layout.generate_layout(preset, seed=seed)
    # The country road to the map edge and the village along it (v0.14):
    # ordinary street segments / building plans, so every later stage and
    # the validator treat them like the rest of the city.
    world_half = terrain_params.world_size / 2.0 if terrain_params is not None else preset.radius * 2.1
    country_rng = random.Random(f"procgen_maps:country:{preset.seed if seed is None else seed}")
    city_layout.streets.extend(countryside.plan_country_road(city_layout, preset, country_rng, world_half))
    village_plans = countryside.plan_village(city_layout, preset, country_rng)
    zone_by_block = zones.classify_zones(city_layout.blocks, preset, seed=seed)
    street_graph = streets.build_street_graph(city_layout.streets)

    special_plans, reserved_block_ids = special_buildings.plan_special_buildings(
        city_layout.blocks, zone_by_block, preset, seed=seed, street_graph=street_graph)
    regular_blocks = [b for b in city_layout.blocks if b.id not in reserved_block_ids]
    building_plans = buildings.plan_buildings(regular_blocks, zone_by_block, preset, seed=seed,
                                              street_graph=street_graph)
    building_plans.extend(village_plans)
    from .setback import roads_from_graph
    parking_lot_specs = parking.plan_parking_lots_for_supermarkets(
        city_layout.blocks, special_plans, roads=roads_from_graph(street_graph, preset))

    park_specs = parks.plan_parks(city_layout.blocks, zone_by_block, preset, seed=seed,
                                  roads=roads_from_graph(street_graph, preset))

    prop_placements = props.plan_props(street_graph, city_layout.blocks, zone_by_block, preset, seed=seed,
                                        terrain_params=terrain_params,
                                        building_plans=building_plans + special_plans,
                                        city_radius=city_layout.radius,
                                        parking_lot_specs=parking_lot_specs,
                                        river=city_layout.river, park_specs=park_specs)

    sign_placements = signage.plan_signage(street_graph, preset, seed=seed, terrain_params=terrain_params,
                                            building_plans=building_plans + special_plans,
                                            prop_placements=prop_placements)
    if city_layout.river is not None:
        # Signs stand on the ground next to the road; on a bridge or the
        # bank there is no ground at that height, so drop those.
        river = city_layout.river
        sign_placements = [p for p in sign_placements
                           if not river.contains(p.location[0], p.location[1], river.bank_margin)]
    prop_placements += dressing.plan_dressing(
        street_graph, city_layout.blocks, zone_by_block, preset, preset.seed if seed is None else seed,
        building_plans + special_plans, prop_placements, sign_placements, parking_lot_specs, city_layout.river, terrain_params)
    return CityPlan(city_layout, zone_by_block, street_graph, building_plans, special_plans,
                    prop_placements, sign_placements, parking_lot_specs, park_specs, village_plans)


@dataclass(frozen=True)
class SceneOptions:
    """How the planned city is put into the scene (never what is planned)."""
    instancing: bool = False
    lod_distance: float = 140.0
    ground_cover: bool = False
    cover_density: float = 1.0
    cover_distance: float = 80.0
    facade_detail: str = "STANDARD"      # facade.py levels: "SIMPLE" | "STANDARD" | "FULL"


def generate_city(preset, terrain_params=None, seed=None, parent_collection=None, progress=None,
                  options: SceneOptions = SceneOptions()):
    """Run the full layout -> zones -> streets -> buildings -> props pipeline
    and build all resulting meshes into a fresh 'ProcgenMaps_City' collection
    hierarchy, nested under `parent_collection` (defaults to the scene's root
    collection if not given). Returns a dict of the created collections and
    intermediate data, useful for the profiler and for tests. `progress`,
    if given, is called as progress(fraction, label) between stages
    (ui/operators.py feeds it to the window manager's progress cursor)."""
    import bpy

    def report(fraction, label):
        if progress is not None:
            progress(fraction, label)

    report(0.0, "planning")
    plan = plan_city(preset, terrain_params=terrain_params, seed=seed)
    city_layout = plan.layout
    zone_by_block = plan.zone_by_block
    street_graph = plan.street_graph
    building_plans = plan.building_plans
    special_plans = plan.special_building_plans
    prop_placements = plan.prop_placements
    sign_placements = plan.sign_placements
    parking_lot_specs = plan.parking_lot_specs

    _flatten_terrain_under_buildings(terrain_params, building_plans + special_plans, street_graph, preset,
                                     river=city_layout.river,
                                     landscape=(city_layout.radius, preset.seed if seed is None else seed))

    if parent_collection is None:
        parent_collection = bpy.context.scene.collection
    root = _get_or_create_collection(CITY_ROOT_COLLECTION_NAME, parent_collection)
    streets_coll = _get_or_create_collection(f"{CITY_ROOT_COLLECTION_NAME}_Streets", root)
    buildings_coll = _get_or_create_collection(f"{CITY_ROOT_COLLECTION_NAME}_Buildings", root)
    props_coll = _get_or_create_collection(f"{CITY_ROOT_COLLECTION_NAME}_Props", root)
    signage_coll = _get_or_create_collection(f"{CITY_ROOT_COLLECTION_NAME}_Signage", root)
    parking_coll = _get_or_create_collection(f"{CITY_ROOT_COLLECTION_NAME}_Parking", root)
    water_coll = _get_or_create_collection(f"{CITY_ROOT_COLLECTION_NAME}_Water", root)

    report(0.1, "textures")
    pbr.prepare(pbr.CITY_SETS)
    report(0.15, "streets")
    street_objects = streets.build_street_meshes(street_graph, preset, terrain_params, collection=streets_coll)
    water_objects = water.build_water_mesh(city_layout.river, terrain_params, collection=water_coll)
    water_objects += water.build_bridges(street_graph, city_layout.river, preset, terrain_params,
                                         collection=water_coll)
    park_objects = parks.build_park_surfaces(plan.park_specs, terrain_params, collection=props_coll)
    report(0.25, "buildings")
    building_objects, building_extra_objects = buildings.build_building_meshes(
        building_plans, terrain_params, collection=buildings_coll, detail=options.facade_detail)
    special_objects, special_extra_objects = special_buildings.build_special_building_meshes(
        special_plans, terrain_params, collection=buildings_coll, detail=options.facade_detail)
    report(0.8, "props")
    ground.seat_props(prop_placements, ground.VisibleGround.of_scene(terrain_params))
    prop_objects = props.build_props(prop_placements, collection=props_coll, instancing=options.instancing,
                                     lod_distance=options.lod_distance)
    cover_objects = _build_ground_cover(plan, preset, terrain_params, options, props_coll,
                                        preset.seed if seed is None else seed)
    report(0.9, "signage")
    sign_objects = signage.build_signage_meshes(sign_placements, collection=signage_coll)
    parking_objects = []
    for spec in parking_lot_specs:
        parking_objects.extend(parking.build_parking_lot(spec, terrain_params, collection=parking_coll))
    report(1.0, "done")

    return {
        "root_collection": root,
        "plan": plan,
        "layout": city_layout,
        "zone_by_block": zone_by_block,
        "street_graph": street_graph,
        "building_plans": building_plans,
        "special_building_plans": special_plans,
        "prop_placements": prop_placements,
        "sign_placements": sign_placements,
        "parking_lot_specs": parking_lot_specs,
        "street_objects": street_objects,
        # Special buildings merged into the same keys as the 12 generic
        # facades: they share the exact same mesh/material shape (see
        # special_buildings.py), so every existing caller (material
        # assignment, stats counting) already handles both without change.
        "building_objects": building_objects + special_objects,
        "building_extra_objects": building_extra_objects + special_extra_objects,
        "prop_objects": prop_objects,
        "cover_objects": cover_objects,
        "sign_objects": sign_objects,
        "parking_objects": parking_objects,
        "water_objects": water_objects,
        "park_objects": park_objects,
        "park_specs": plan.park_specs,
        "river": city_layout.river,
    }


def _build_ground_cover(plan, preset, terrain_params, options, collection, seed):
    """Mark where cover may grow on the terrain, then scatter it."""
    import bpy

    from .. import terrain as terrain_gen
    from ...assets import scatter

    terrain_obj = bpy.data.objects.get(terrain_gen.TERRAIN_OBJECT_NAME)
    if not options.ground_cover or terrain_params is None or terrain_obj is None:
        return []
    if len(terrain_obj.data.vertices) != terrain_params.resolution ** 2:
        return []   # a terrain from another preset: its grid does not match this plan
    river = plan.layout.river
    segments = list(streets.road_corridors(plan.street_graph, preset))
    if river is not None:
        segments += river.corridors(river.bank_margin * 0.45)
    rects = [(min(p[0] for p in b.footprint), min(p[1] for p in b.footprint),
              max(p[0] for p in b.footprint), max(p[1] for p in b.footprint)) for b in plan.all_building_plans]
    rects += [(s.cx - s.half_width, s.cy - s.half_depth, s.cx + s.half_width, s.cy + s.half_depth)
              for s in plan.parking_lot_specs]
    for spec in plan.park_specs or ():
        rects += [spec.rect] if spec.kind == "plaza" else list(spec.paths)
    terrain_gen.write_ground_cover_attributes(terrain_obj, terrain_params, segments,
                                              streets.node_corridor_discs(plan.street_graph, preset), rects)
    return scatter.build_ground_cover(terrain_obj, collection=collection, density=options.cover_density,
                                      distance=options.cover_distance, seed=seed)


def _flatten_terrain_under_buildings(terrain_params, plans, street_graph=None, preset=None, river=None,
                                     landscape=None):
    """Reshape the visible terrain mesh so every building's flat foundation
    sits flush on the ground, using the exact same base_z formula
    buildings.build_building_meshes uses (footprint-centroid height
    sample) - see generators/terrain.py's flatten_terrain_for_footprints
    for why the mesh needs this at all (a coarse grid can't otherwise
    match the precise continuous height every building/street/prop/sign
    samples directly) - and sink it under every street footprint
    (terrain.lower_terrain_under_corridors) so no ground shows through
    the asphalt."""
    import bpy

    from .. import terrain as terrain_gen
    from ...config import settings as global_settings

    if terrain_params is None:
        return
    terrain_obj = bpy.data.objects.get(terrain_gen.TERRAIN_OBJECT_NAME)
    if terrain_obj is None:
        return
    # Drop the previous city's pads first - otherwise a city-only
    # regenerate leaves flat rectangles where the old buildings stood.
    terrain_gen.reset_terrain_heights(terrain_obj, terrain_params)
    if landscape is not None:
        # The woods / hedgerows the props stage planted come from the
        # city's seed and radius; repaint the ground to match them (a
        # city-only regenerate with a new seed otherwise keeps the old
        # terrain's forest floor under the new trees).
        city_radius, landscape_seed = landscape
        terrain_gen.write_landscape_attributes(terrain_obj, terrain_params, city_radius, landscape_seed)

    footprints_with_target_z = []
    for footprint in (plan.footprint for plan in plans):
        cx = sum(p[0] for p in footprint) / len(footprint)
        cy = sum(p[1] for p in footprint) / len(footprint)
        base_z = terrain_gen.sample_world_height(cx, cy, terrain_params)
        footprints_with_target_z.append((footprint, base_z))
    if footprints_with_target_z:
        terrain_gen.flatten_terrain_for_footprints(terrain_obj, terrain_params, footprints_with_target_z,
                                                    margin=global_settings.TERRAIN_FLATTEN_MARGIN)
    # After the pads: a pad's blend reaches under the neighbouring sidewalk
    # and must not lift the ground back through it.
    if street_graph is not None and preset is not None and street_graph.edges:
        terrain_gen.lower_terrain_under_corridors(
            terrain_obj, terrain_params,
            streets.road_corridors(street_graph, preset), streets.node_corridor_discs(street_graph, preset))
    if river is not None:
        # The riverbed: deeper than a road bed, with the bank as the blend.
        terrain_gen.lower_terrain_under_corridors(
            terrain_obj, terrain_params, river.corridors(), (),
            depth=water.RIVER_DEPTH, margin=river.bank_margin, shallow_depth=water.RIVER_DEPTH, shoulder=0.0)


def clear_city():
    """Remove any existing ProcgenMaps_City collection hierarchy and its objects/meshes, if present."""
    import bpy

    root = bpy.data.collections.get(CITY_ROOT_COLLECTION_NAME)
    if root is not None:
        _remove_collection_recursive(root)


def _remove_collection_recursive(collection):
    import bpy

    collections = [collection, *collection.children_recursive]
    objects = list({obj for part in collections for obj in part.objects})
    data_blocks = {obj.data for obj in objects if obj.type in {'MESH', 'LIGHT', 'FONT'}}
    # One batch: every single remove() walks the whole file for references,
    # which made replacing a Metropole take minutes.
    bpy.data.batch_remove(objects)
    bpy.data.batch_remove([data for data in data_blocks if data.users == 0])
    bpy.data.batch_remove(collections)


def _get_or_create_collection(name, parent):
    import bpy

    existing = bpy.data.collections.get(name)
    if existing is None:
        existing = bpy.data.collections.new(name)
    if parent.children.get(name) is None:
        parent.children.link(existing)
    return existing
