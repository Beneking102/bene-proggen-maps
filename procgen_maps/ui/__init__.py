"""Scene-level property group + registration entrypoint for the N-panel UI.

Every property carries a `description` - it is the tooltip the panels
show - and the ones that retune the scene live (lighting, night mode)
do so through an `update=` callback into ui/operators.py.
"""
import math

import bpy

from ..config.graphics import GRAPHICS_LEVELS
from ..config.presets import PRESETS
from ..rendering.grading import GRADES
from ..utils._registry import register_classes, unregister_classes
from . import operators, panels

_PRESET_ITEMS = [(key, preset.name, f"{preset.name}: {preset.radius:.0f} m radius, {preset.layout_mode} streets, "
                                     f"{preset.building_height_range[0]:.0f}-{preset.building_height_range[1]:.0f} m buildings")
                 for key, preset in PRESETS.items()]


def _on_night_mode_update(self, context):
    operators.apply_night_mode(context, self.night_mode)


def _on_sun_setting_update(self, context):
    operators.apply_sun_settings(context)


def _on_window_emission_update(self, context):
    operators.apply_window_emission(context, self.window_emission_strength)


def _on_street_lamp_energy_update(self, context):
    operators.apply_street_lamp_energy(context, self.street_lamp_energy)


def _on_lighting_preset_update(self, context):
    operators.apply_lighting_preset(context, self.lighting_preset)


def _on_graphics_update(self, context):
    operators.apply_graphics(context)


def _on_graphics_level_update(self, context):
    operators.apply_graphics_level(context, self.graphics_level)


def _on_weather_update(self, context):
    operators.apply_weather(context, self.weather)


def _on_season_update(self, context):
    operators.apply_season(context, self.season)


_GRADE_ITEMS = [(key, grade.label, grade.description) for key, grade in GRADES.items()]
_BALANCED = GRAPHICS_LEVELS["BALANCED"]

# Lighting presets: (sun elevation rad, sun rotation rad, world strength, film exposure EV).
# The procedural sky is physically bright, so every daytime preset carries a
# negative exposure; the showcase render and the viewport both use it.
LIGHTING_PRESETS = {
    "MIDDAY": (1.05, 2.4, 1.0, -4.1),
    "AFTERNOON": (0.6, 2.4, 1.0, -3.9),
    "GOLDEN_HOUR": (0.12, 3.6, 1.0, -2.2),
    "OVERCAST_SOFT": (0.75, 2.4, 0.35, -2.4),
}

_LAYOUT_ITEMS = (
    ("grid", "Grid", "Even rows and columns of blocks"),
    ("raster", "Uneven Grid", "Rows and columns of uneven width, some blocks merged"),
    ("organic", "Organic", "Every row has its own cross streets, bent by the Curvature setting"),
    ("radial", "Radial", "Rings and avenues around a market square, with a ring canal"),
    ("custom", "Own Streets", "The curves in the collection ProcgenMaps_StreetCurves; Edit Streets fills it"),
)
_LAYOUT_NUMBERS = {item[0]: number for number, item in enumerate(_LAYOUT_ITEMS)}
# Settings that start out as the chosen preset's value and may then be changed.
CITY_SHAPE_FIELDS = {"layout_mode": "layout_mode", "city_radius": "radius", "block_size": "block_size", "curvature": "curvature",
                     "lot_width": "lot_width", "openness": "openness", "density": "density", "enable_outskirts": "outskirts",
                     "traffic": "traffic"}
_DEFAULT_PRESET = PRESETS["METROPOLE"]


def _on_preset_update(self, context):
    preset = PRESETS[self.preset]
    for setting, attribute in CITY_SHAPE_FIELDS.items():
        self[setting] = _LAYOUT_NUMBERS[preset.layout_mode] if setting == "layout_mode" else getattr(preset, attribute)
    self["height_scale"] = 1.0
    self["enable_water"] = preset.water != "none"


# The dynamic enum's item tuples must outlive the callback (Blender keeps
# only references to the strings), hence this module-level cache.
_USER_PRESET_ITEMS_CACHE = []
_NO_USER_PRESETS = ("", "(no saved presets)", "Save the current settings first")


def _user_preset_items(self, context):
    from ..config import user_presets

    _USER_PRESET_ITEMS_CACHE.clear()
    try:
        names = user_presets.list_presets(user_presets.user_presets_dir(create=False))
    except (OSError, RuntimeError):
        names = []
    for name in names:
        _USER_PRESET_ITEMS_CACHE.append((name, name, f"Custom preset '{name}'"))
    if not _USER_PRESET_ITEMS_CACHE:
        _USER_PRESET_ITEMS_CACHE.append(_NO_USER_PRESETS)
    return _USER_PRESET_ITEMS_CACHE


class ProcgenMapsSettings(bpy.types.PropertyGroup):
    preset: bpy.props.EnumProperty(
        name="Preset", items=_PRESET_ITEMS, default="METROPOLE", update=_on_preset_update,
        description="City archetype: streets, size, building heights, zone mix and prop density; resets the City Shape settings")
    seed: bpy.props.IntProperty(
        name="Seed", default=0, min=0,
        description="Random seed shared by terrain, city and dungeon; the same seed and preset always give the same map")
    validation_summary: bpy.props.StringProperty(
        name="Validation", default="",
        description="Result of the last Validate Map run (full report in the system console)")
    last_message: bpy.props.StringProperty(
        name="Last Message", default="",
        description="What the last generate / export / render did")
    use_terrain: bpy.props.BoolProperty(
        name="Terrain", default=True,
        description="Generate All builds the terrain first and the city follows its surface; off, the city sits on z = 0")
    layout_mode: bpy.props.EnumProperty(
        name="Streets", items=_LAYOUT_ITEMS, default=_DEFAULT_PRESET.layout_mode,
        description="How the street network is laid out")
    city_radius: bpy.props.FloatProperty(
        name="City Radius", default=_DEFAULT_PRESET.radius, min=60.0, max=600.0, subtype='DISTANCE',
        description="Size of the city; the terrain around it grows along")
    block_size: bpy.props.FloatProperty(
        name="Block Size", default=_DEFAULT_PRESET.block_size, min=30.0, max=160.0, subtype='DISTANCE',
        description="Average distance between two parallel streets")
    curvature: bpy.props.FloatProperty(
        name="Curvature", default=_DEFAULT_PRESET.curvature, min=0.0, max=1.0, subtype='FACTOR',
        description="How far the streets swing away from straight lines")
    lot_width: bpy.props.FloatProperty(
        name="Lot Width", default=_DEFAULT_PRESET.lot_width, min=9.0, max=60.0, subtype='DISTANCE',
        description="Street front per lot; small lots give many small houses, large ones few big buildings")
    openness: bpy.props.FloatProperty(
        name="Openness", default=_DEFAULT_PRESET.openness, min=0.0, max=1.0, subtype='FACTOR',
        description="0: closed rows of houses right at the sidewalk; 1: detached houses with front yards and gardens")
    density: bpy.props.FloatProperty(
        name="Built Lots", default=_DEFAULT_PRESET.density, min=0.0, max=1.0, subtype='FACTOR',
        description="Share of the lots that get a building; the others become gardens, groves and meadows")
    height_scale: bpy.props.FloatProperty(
        name="Height", default=1.0, min=0.3, max=3.0,
        description="Multiplies the preset's building heights")
    enable_outskirts: bpy.props.BoolProperty(
        name="Country Road", default=_DEFAULT_PRESET.outskirts,
        description="A road from the city to the edge of the map with a few houses along it")
    traffic: bpy.props.FloatProperty(
        name="Traffic", default=_DEFAULT_PRESET.traffic, min=0.0, max=1.0, subtype='FACTOR',
        description="How many cars drive around (0 = none). They move when the timeline plays and never collide")
    enable_parks: bpy.props.BoolProperty(
        name="Parks", default=True,
        description="Keep the preset's park blocks (paths, fountain, benches, trees); off, those blocks get buildings")
    enable_commercial: bpy.props.BoolProperty(
        name="Commercial", default=True,
        description="Keep the preset's commercial zones (shopfronts, offices); off, they become residential/industrial")
    enable_cars: bpy.props.BoolProperty(
        name="Parked Cars", default=True,
        description="Parked cars in the kerbside lane of local streets (never in the Dorf preset)")
    enable_water: bpy.props.BoolProperty(
        name="River", default=True,
        description="Run a river through the city (a ring canal in radial cities); streets that cross it become bridges")
    night_mode: bpy.props.BoolProperty(
        name="Night Mode", default=False, update=_on_night_mode_update,
        description="Lit windows (apartments and office floors), street lamp lights, and the sun dipped below the horizon")
    dungeon_theme: bpy.props.EnumProperty(
        name="Dungeon Theme",
        items=(("crypt", "Crypt", "Grey stone, iron gates, sarcophagi, cool fill light"),
               ("cave", "Cave", "Brown rock, no doors, boulders"),
               ("castle", "Castle", "Sandstone and timber, oak doors, banners, warm fill light")),
        default="crypt",
        description="Materials, doors and props of the generated dungeon")
    dungeon_levels: bpy.props.IntProperty(
        name="Dungeon Levels", default=2, min=1, max=4,
        description="Stacked levels joined by staircases (the boss hall is on the lowest one)")

    # Lighting: live-tunable sun/night-mode/window-glow/street-lamp values,
    # see ui/panels.py's Lighting subpanel. Each mirrors night_mode's own
    # update-callback pattern instead of a separate "Apply" button, since
    # these are cheap in-place property writes (not a full regenerate).
    sun_elevation: bpy.props.FloatProperty(
        name="Sun Elevation", subtype='ANGLE', unit='ROTATION', default=0.6, min=-math.pi / 2, max=math.pi / 2,
        update=_on_sun_setting_update,
        description="Height of the sun above the horizon in day mode (0 = horizon, 90 degrees = zenith)")
    sun_rotation: bpy.props.FloatProperty(
        name="Sun Rotation", subtype='ANGLE', unit='ROTATION', default=2.4, min=0.0, max=2 * math.pi,
        update=_on_sun_setting_update,
        description="Compass direction the sun shines from")
    night_sun_elevation: bpy.props.FloatProperty(
        name="Night Sun Elevation", subtype='ANGLE', unit='ROTATION', default=-0.05, min=-math.pi / 2, max=math.pi / 2,
        update=_on_sun_setting_update,
        description="Sun elevation in night mode; slightly below the horizon keeps a twilight glow")
    sun_energy_day: bpy.props.FloatProperty(
        name="Sky Strength (Day)", default=1.0, min=0.0, max=10.0, update=_on_sun_setting_update,
        description="Brightness of the sky world in day mode")
    sun_energy_night: bpy.props.FloatProperty(
        name="Sky Strength (Night)", default=0.05, min=0.0, max=10.0, update=_on_sun_setting_update,
        description="Brightness of the sky world in night mode")
    # Night defaults retuned for v0.10's AgX/exposure pipeline: +1 EV at
    # night, a lower window glow (0.25 clipped every lit pane to white) and
    # stronger lamps so their pools actually read on the ground.
    window_emission_strength: bpy.props.FloatProperty(
        name="Window Glow", default=0.28, min=0.0, max=5.0, update=_on_window_emission_update,
        description="Emission strength of the lit window panes in night mode")
    street_lamp_energy: bpy.props.FloatProperty(
        name="Street Lamp Energy", default=550.0, min=0.0, max=5000.0, update=_on_street_lamp_energy_update,
        description="Power (W) of the point light at every street lamp in night mode")
    lighting_preset: bpy.props.EnumProperty(
        name="Lighting Preset",
        description="Sets sun elevation/rotation, sky strength and film exposure together; "
                    "the fields below stay editable afterwards",
        items=(
            ("AFTERNOON", "Afternoon", "Mid-height sun, neutral daylight (the default look)"),
            ("MIDDAY", "Midday", "High sun, short shadows"),
            ("GOLDEN_HOUR", "Golden Hour", "Low warm sun, long shadows, warm haze"),
            ("OVERCAST_SOFT", "Soft Overcast", "Dimmer sky, lower contrast"),
        ),
        default="AFTERNOON", update=_on_lighting_preset_update)
    haze_strength: bpy.props.FloatProperty(
        name="Haze", default=0.3, min=0.0, max=1.0,
        description="Aerial perspective: how strongly distant geometry fades toward the sky color",
        update=_on_sun_setting_update)
    clouds: bpy.props.FloatProperty(
        name="Clouds", default=0.35, min=0.0, max=1.0, subtype='FACTOR', update=_on_sun_setting_update,
        description="Cloud cover: 0 a clear sky, 0.35 some white clouds, 1 an overcast sky without shadows. They drift with the timeline")
    exposure_day: bpy.props.FloatProperty(
        name="Exposure (Day)", default=-3.9, min=-8.0, max=4.0,
        description="Film exposure (EV) applied in day mode",
        update=_on_sun_setting_update)
    exposure_night: bpy.props.FloatProperty(
        name="Exposure (Night)", default=1.5, min=-8.0, max=4.0,
        description="Film exposure (EV) applied in night mode",
        update=_on_sun_setting_update)

    # Graphics (Graphics panel). Everything but `instancing` retunes the
    # scene live; the defaults are the BALANCED level.
    graphics_level: bpy.props.EnumProperty(
        name="Quality", default="BALANCED", update=_on_graphics_level_update,
        items=(("PERFORMANCE", "Performance", "No ground cover, reflections or fog; small textures"),
               ("BALANCED", "Balanced", "Ground cover, 1K textures, river reflections, light bloom (the default look)"),
               ("CINEMATIC", "Cinematic", "Dense ground cover, 2K textures, volumetric light, film look"),
               ("RAIN", "Rain", "Wet reflecting streets, volumetric light and strong bloom; best with Night Mode")),
        description="Sets all graphics options together; each stays editable afterwards")
    facade_detail: bpy.props.EnumProperty(
        name="Facades", default=_BALANCED["facade_detail"],
        items=(("SIMPLE", "Simple", "Flat walls with windows, no decoration: about a third of the geometry"),
               ("STANDARD", "Standard", "Recessed windows, doors, balconies, cornices, shutters; high floors are simplified"),
               ("FULL", "Full", "Every floor modelled alike, for shots close to tall buildings")),
        description="How much of the buildings is modelled (applies on the next Generate)")
    instancing: bpy.props.BoolProperty(
        name="Instancing", default=True,
        description="Place all trees, cars and benches through one Geometry Nodes object instead of thousands of "
                    "single objects: faster to generate and to view, and the basis of the ground cover (applies on the next Generate)")
    lod_distance: bpy.props.FloatProperty(
        name="Detail Distance", default=_BALANCED["lod_distance"], min=0.0, soft_max=1000.0, subtype='DISTANCE',
        update=_on_graphics_update,
        description="Distance from the camera up to which trees show their individual leaves")
    ground_cover: bpy.props.BoolProperty(
        name="Ground Cover", default=True, update=_on_graphics_update,
        description="Grass, flowers, ferns and stones around the camera, never on roads or in buildings")
    cover_density: bpy.props.FloatProperty(
        name="Density", default=_BALANCED["cover_density"], min=0.0, max=8.0, soft_max=3.0, update=_on_graphics_update,
        description="Ground cover density (1 = about 16 plants per square meter next to the camera)")
    cover_distance: bpy.props.FloatProperty(
        name="Distance", default=_BALANCED["cover_distance"], min=1.0, soft_max=300.0, subtype='DISTANCE',
        update=_on_graphics_update, description="Distance from the camera at which the ground cover has thinned out")
    pbr_strength: bpy.props.FloatProperty(
        name="PBR Detail", default=1.0, min=0.0, max=1.0, update=_on_graphics_update,
        description="Surface textures (color, roughness, relief, occlusion) on every material; 0 = flat colors")
    pbr_resolution: bpy.props.EnumProperty(
        name="Texture Size", default="1024", update=_on_graphics_update,
        items=(("512", "512", "512 px per tile"), ("1024", "1K", "1024 px per tile"), ("2048", "2K", "2048 px per tile")),
        description="Resolution of the generated textures")
    wetness: bpy.props.FloatProperty(
        name="Wetness", default=0.0, min=0.0, max=1.0, update=_on_graphics_update,
        description="Rain: dark, glossy streets with reflecting puddles")
    planar_reflections: bpy.props.BoolProperty(
        name="Planar Reflections", default=True, update=_on_graphics_update,
        description="Mirror probes on the river and on wet roads near the camera (EEVEE; Cycles always reflects)")
    bloom_strength: bpy.props.FloatProperty(
        name="Bloom", default=_BALANCED["bloom_strength"], min=0.0, max=1.0, update=_on_graphics_update,
        description="Glow around bright lights: lit windows, street lamps, traffic lights, sun glints")
    bloom_threshold: bpy.props.FloatProperty(
        name="Threshold", default=1.6, min=0.0, soft_max=10.0, update=_on_graphics_update,
        description="Displayed brightness above which a pixel glows (1 = a white surface)")
    bloom_size: bpy.props.FloatProperty(
        name="Size", default=0.5, min=0.0, max=1.0, update=_on_graphics_update,
        description="How far the glow spreads")
    volumetric_strength: bpy.props.FloatProperty(
        name="Volumetric Light", default=0.0, min=0.0, max=1.0, update=_on_graphics_update,
        description="Fog that catches light: sun shafts by day, light cones under street lamps at night. "
                    "Costs render time")
    grading_preset: bpy.props.EnumProperty(
        name="Look", items=_GRADE_ITEMS, default="NATURAL", update=_on_graphics_update,
        description="Color grading look (also exported as a LUT for game engines)")
    grading_strength: bpy.props.FloatProperty(
        name="Look Strength", default=1.0, min=0.0, max=1.0, update=_on_graphics_update,
        description="Blends the color grading look in")
    vignette: bpy.props.FloatProperty(
        name="Vignette", default=_BALANCED["vignette"], min=0.0, max=1.0, update=_on_graphics_update,
        description="Darkens the corners of the image")

    # Animation panel: everything here moves with the timeline (rendering/effects.py, rendering/flight.py).
    show_smoke: bpy.props.BoolProperty(
        name="Smoke", default=True, update=_on_graphics_update,
        description="Smoke from factory stacks and from some of the houses' chimneys")
    show_birds: bpy.props.BoolProperty(
        name="Birds", default=True, update=_on_graphics_update, description="A few flocks of birds circling over the roofs")
    wind: bpy.props.FloatProperty(
        name="Wind", default=0.4, min=0.0, max=1.0, subtype='FACTOR', update=_on_graphics_update,
        description="Moves trees, smoke, rain and snow")
    weather: bpy.props.EnumProperty(
        name="Weather", default="CLEAR", update=_on_weather_update,
        items=(("CLEAR", "Clear", "Dry streets, no precipitation"),
               ("RAIN", "Rain", "Falling rain and wet, reflecting streets"),
               ("SNOW", "Snow", "Falling snow and a snow cover")),
        description="Sets precipitation, wetness and snow cover together; wetness and cover stay editable afterwards")
    weather_strength: bpy.props.FloatProperty(
        name="Intensity", default=0.6, min=0.0, max=1.0, subtype='FACTOR', update=_on_graphics_update,
        description="How densely it rains or snows (in a box around the scene camera)")
    season: bpy.props.EnumProperty(
        name="Season", default="SUMMER", update=_on_season_update,
        items=(("SUMMER", "Summer", "Green trees"), ("AUTUMN", "Autumn", "Broad-leaved trees in red, orange and yellow"),
               ("WINTER", "Winter", "Bare broad-leaved trees and a snow cover")),
        description="What the trees look like")
    snow_cover: bpy.props.FloatProperty(
        name="Snow Cover", default=0.0, min=0.0, max=1.0, subtype='FACTOR', update=_on_graphics_update,
        description="Snow on roofs, ground, trees and cars; streets stay partly clear")
    flight_kind: bpy.props.EnumProperty(
        name="Path", default="FLYOVER",
        items=(("FLYOVER", "Flyover", "From the edge of the map low over the roofs and out on the other side"),
               ("ORBIT", "Orbit", "Once around the city, a seamless loop"),
               ("DRIVE", "Drive", "Behind one of the moving cars through the streets (needs Traffic)")),
        description="Where the flight camera goes")
    flight_seconds: bpy.props.FloatProperty(
        name="Seconds", default=12.0, min=2.0, max=120.0, description="Length of the flight")
    flight_samples: bpy.props.IntProperty(
        name="Samples", default=32, min=1, max=256, description="EEVEE samples per frame of the video")

    # Custom presets (config/user_presets.py): JSON files in the user config dir.
    user_preset_name: bpy.props.StringProperty(
        name="Preset Name", default="My Preset",
        description="Name for saving the current settings as a custom preset (letters, digits, space, - _ .)")
    user_preset_choice: bpy.props.EnumProperty(
        name="Saved Preset", items=_user_preset_items,
        description="A custom preset saved earlier; Load applies it, the trash button deletes its file")

    export_directory: bpy.props.StringProperty(
        name="Export Directory", subtype='DIR_PATH', default="//procgen_maps_export/",
        description="Where exports and showcase renders are written ('//' is next to the .blend file)")
    # Game-engine export (exporters/game_export.py): all applied inside the
    # glTF export only, the Blender scene itself is left as it is.
    export_collision: bpy.props.BoolProperty(
        name="Collision Meshes", default=True,
        description="Box colliders for every building and prop, trimesh colliders for ground, streets, "
                    "bridges and dungeon rooms (named for the engine's importer, see Naming)")
    export_naming: bpy.props.EnumProperty(
        name="Naming",
        items=(("GODOT", "Godot", "-col / -colonly / -navmesh suffixes Godot's scene importer turns into "
                                  "StaticBody3D colliders and NavigationRegion3D"),
               ("UNITY", "Unity", "_col suffix under a Collision group, _LOD0/_LOD1 siblings for automatic "
                                  "LODGroups, a _navmesh walkable mesh")),
        default="GODOT",
        description="Which game engine's import conventions the glTF's object names follow")
    export_lods: bpy.props.BoolProperty(
        name="LODs", default=True,
        description="Every building becomes <name>/<name>_LOD0 (full facade) + _LOD1 (box), every prop "
                    "instance expands to its high and low detail meshes as _LOD0/_LOD1")
    export_materials: bpy.props.BoolProperty(
        name="PBR Materials", default=True,
        description="Convert the procedural shaders to textured glTF materials (color, roughness, normal map, "
                    "tiled UVs) that every engine can show")
    export_walkable: bpy.props.BoolProperty(
        name="Walkable Ground", default=True,
        description="One navmesh-friendly mesh per map: downsampled terrain + streets + park paths "
                    "(Ground_Walkable) and the dungeon floors (Dungeon_Walkable)")
    export_animations: bpy.props.BoolProperty(
        name="Moving Cars", default=True,
        description="Export the traffic with one looping clip per car; without it the cars stand still on the road")

    showcase_angle: bpy.props.EnumProperty(
        name="Angle",
        items=(
            ("overview", "Overview", "Wide, elevated three-quarter view of the whole generated area"),
            ("close", "Close-up", "Zoomed in on one corner/building cluster"),
            ("low", "Low Angle", "Low, more dramatic street-level-ish angle"),
        ),
        default="overview",
        description="Where the auto-framed showcase camera stands")
    showcase_width: bpy.props.IntProperty(
        name="Width", default=3840, min=64, max=8192, description="Showcase render width in pixels")
    showcase_height: bpy.props.IntProperty(
        name="Height", default=2160, min=64, max=8192, description="Showcase render height in pixels")
    showcase_samples: bpy.props.IntProperty(
        name="Samples", default=128, min=1, max=4096,
        description="Cycles samples per pixel for the showcase/interior renders (denoised, so 64-256 "
                    "is plenty; lower it for quick previews)")

    showcase_device: bpy.props.EnumProperty(
        name="Device", default="CPU",
        items=(("CPU", "CPU", "Works everywhere, same result on every machine"),
               ("GPU", "GPU", "Much faster on a supported graphics card; falls back to the CPU without one")),
        description="What renders the showcase and interior images")

    stat_objects: bpy.props.IntProperty(name="Objects", default=0, description="Objects created by the last generate")
    stat_vertices: bpy.props.IntProperty(name="Vertices", default=0, description="Mesh vertices created by the last generate")
    stat_faces: bpy.props.IntProperty(name="Faces", default=0, description="Mesh faces created by the last generate")
    stat_generate_seconds: bpy.props.FloatProperty(
        name="Last Generate Seconds", default=0.0, description="Wall-clock time of the last generate")


_CLASSES = (ProcgenMapsSettings,)


def register():
    register_classes(_CLASSES)
    bpy.types.Scene.procgen_maps = bpy.props.PointerProperty(type=ProcgenMapsSettings)
    operators.register()
    panels.register()


def unregister():
    panels.unregister()
    operators.unregister()
    del bpy.types.Scene.procgen_maps
    unregister_classes(_CLASSES)
