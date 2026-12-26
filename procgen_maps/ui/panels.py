"""N-panel UI under View3D > Sidebar > Procgen Maps.

One parent panel (preset, seed, Generate All, the last message) and a
sub-panel per concern: Generate (what to build), Lighting, Custom
Presets, Showcase Render, Export, Validate & Stats. Every property the
panels show carries a description (its tooltip) in ui/__init__.py.
"""
import bpy

from ..utils._registry import register_classes, unregister_classes

_CATEGORY = "Procgen Maps"


class _ProcgenPanel:
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = _CATEGORY


class PROCGEN_PT_main_panel(_ProcgenPanel, bpy.types.Panel):
    bl_label = "Procgen Maps"
    bl_idname = "PROCGEN_PT_main_panel"

    def draw(self, context):
        layout = self.layout
        settings = context.scene.procgen_maps

        layout.prop(settings, "preset")
        row = layout.row(align=True)
        row.prop(settings, "seed")
        row.operator("procgen_maps.randomize_seed", text="", icon='FILE_REFRESH')
        layout.operator("procgen_maps.generate_all", icon='PLAY')
        if settings.last_message:
            layout.label(text=settings.last_message, icon='INFO')


class PROCGEN_PT_generate_panel(_ProcgenPanel, bpy.types.Panel):
    bl_label = "Generate"
    bl_idname = "PROCGEN_PT_generate_panel"
    bl_parent_id = "PROCGEN_PT_main_panel"

    def draw(self, context):
        layout = self.layout
        settings = context.scene.procgen_maps

        col = layout.column(align=True)
        col.label(text="City options")
        col.prop(settings, "use_terrain")
        row = col.row(align=True)
        row.prop(settings, "enable_parks", toggle=True)
        row.prop(settings, "enable_commercial", toggle=True)
        row = col.row(align=True)
        row.prop(settings, "enable_cars", toggle=True)
        row.prop(settings, "enable_water", toggle=True)

        row = col.row(align=True)
        row.prop(settings, "enable_outskirts", toggle=True)

        col = layout.column(align=True)
        col.operator("procgen_maps.generate_terrain", icon='MESH_GRID')
        col.operator("procgen_maps.generate_city", icon='HOME')

        col = layout.column(align=True)
        col.label(text="Dungeon")
        row = col.row(align=True)
        row.prop(settings, "dungeon_theme", text="")
        row.prop(settings, "dungeon_levels", text="Levels")
        col.operator("procgen_maps.generate_dungeon", icon='MOD_BUILD')

        layout.separator()
        layout.prop(settings, "night_mode", toggle=True, icon='LIGHT')


class PROCGEN_PT_shape_panel(_ProcgenPanel, bpy.types.Panel):
    bl_label = "City Shape"
    bl_idname = "PROCGEN_PT_shape_panel"
    bl_parent_id = "PROCGEN_PT_main_panel"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout = self.layout
        settings = context.scene.procgen_maps
        custom = settings.layout_mode == "custom"

        layout.prop(settings, "layout_mode")
        col = layout.column(align=True)
        col.enabled = not custom
        col.prop(settings, "city_radius")
        col.prop(settings, "block_size")
        col.prop(settings, "curvature", slider=True)
        col = layout.column(align=True)
        col.prop(settings, "lot_width")
        col.prop(settings, "openness", slider=True)
        col.prop(settings, "density", slider=True)
        col.prop(settings, "height_scale", slider=True)
        col.prop(settings, "traffic", slider=True)
        col = layout.column(align=True)
        col.operator("procgen_maps.edit_streets", icon='CURVE_DATA')
        if custom:
            col.label(text="Edit the curves, then Generate All", icon='INFO')


class PROCGEN_PT_lighting_panel(_ProcgenPanel, bpy.types.Panel):
    bl_label = "Lighting"
    bl_idname = "PROCGEN_PT_lighting_panel"
    bl_parent_id = "PROCGEN_PT_main_panel"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout = self.layout
        settings = context.scene.procgen_maps

        layout.prop(settings, "lighting_preset")
        col = layout.column(align=True)
        col.label(text="Sun")
        col.prop(settings, "sun_elevation")
        col.prop(settings, "sun_rotation")
        col = layout.column(align=True)
        col.label(text="Day")
        row = col.row(align=True)
        row.prop(settings, "sun_energy_day", text="Sky")
        row.prop(settings, "exposure_day", text="Exposure")
        col.prop(settings, "haze_strength", slider=True)

        col = layout.column(align=True)
        col.label(text="Night")
        col.prop(settings, "night_sun_elevation", text="Sun Elevation")
        row = col.row(align=True)
        row.prop(settings, "sun_energy_night", text="Sky")
        row.prop(settings, "exposure_night", text="Exposure")
        col.prop(settings, "window_emission_strength")
        col.prop(settings, "street_lamp_energy")


class PROCGEN_PT_graphics_panel(_ProcgenPanel, bpy.types.Panel):
    bl_label = "Graphics"
    bl_idname = "PROCGEN_PT_graphics_panel"
    bl_parent_id = "PROCGEN_PT_main_panel"

    def draw(self, context):
        layout = self.layout
        settings = context.scene.procgen_maps
        layout.prop(settings, "graphics_level")

        col = layout.column(align=True)
        col.label(text="Facades")
        col.row(align=True).prop(settings, "facade_detail", expand=True)

        col = layout.column(align=True)
        col.label(text="Instancing")
        row = col.row(align=True)
        row.prop(settings, "instancing", toggle=True)
        row.prop(settings, "ground_cover", toggle=True)
        col.prop(settings, "lod_distance")
        cover = col.row(align=True)
        cover.enabled = settings.ground_cover
        cover.prop(settings, "cover_density", text="Cover Density")
        cover.prop(settings, "cover_distance")

        col = layout.column(align=True)
        col.label(text="Surfaces")
        col.prop(settings, "pbr_strength", slider=True)
        col.row(align=True).prop(settings, "pbr_resolution", expand=True)
        col.prop(settings, "wetness", slider=True)
        row = col.row(align=True)
        row.prop(settings, "planar_reflections", toggle=True)
        row.operator("procgen_maps.update_reflections", text="", icon='FILE_REFRESH')

        col = layout.column(align=True)
        col.label(text="Light")
        col.prop(settings, "volumetric_strength", slider=True)
        col.prop(settings, "bloom_strength", slider=True)
        row = col.row(align=True)
        row.enabled = settings.bloom_strength > 0.0
        row.prop(settings, "bloom_threshold")
        row.prop(settings, "bloom_size")

        col = layout.column(align=True)
        col.label(text="Color Grading")
        col.prop(settings, "grading_preset", text="")
        col.prop(settings, "grading_strength", slider=True)
        col.prop(settings, "vignette", slider=True)


class PROCGEN_PT_animation_panel(_ProcgenPanel, bpy.types.Panel):
    bl_label = "Weather & Animation"
    bl_idname = "PROCGEN_PT_animation_panel"
    bl_parent_id = "PROCGEN_PT_main_panel"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout = self.layout
        settings = context.scene.procgen_maps
        col = layout.column(align=True)
        col.row(align=True).prop(settings, "weather", expand=True)
        row = col.row(align=True)
        row.enabled = settings.weather != "CLEAR"
        row.prop(settings, "weather_strength", slider=True)
        col.prop(settings, "clouds", slider=True)
        col.prop(settings, "wetness", slider=True)
        col.prop(settings, "snow_cover", slider=True)
        col.prop(settings, "wind", slider=True)
        layout.row(align=True).prop(settings, "season", expand=True)
        row = layout.row(align=True)
        row.prop(settings, "show_smoke", toggle=True)
        row.prop(settings, "show_birds", toggle=True)

        col = layout.column(align=True)
        col.label(text="Camera Flight")
        col.row(align=True).prop(settings, "flight_kind", expand=True)
        row = col.row(align=True)
        row.prop(settings, "flight_seconds")
        row.prop(settings, "flight_samples")
        col.operator("procgen_maps.create_flight", icon='CAMERA_DATA')
        col.operator("procgen_maps.render_flight", icon='RENDER_ANIMATION')


class PROCGEN_PT_user_presets_panel(_ProcgenPanel, bpy.types.Panel):
    bl_label = "Custom Presets"
    bl_idname = "PROCGEN_PT_user_presets_panel"
    bl_parent_id = "PROCGEN_PT_main_panel"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout = self.layout
        settings = context.scene.procgen_maps

        row = layout.row(align=True)
        row.prop(settings, "user_preset_name", text="")
        row.operator("procgen_maps.save_user_preset", text="Save", icon='FILE_TICK')
        row = layout.row(align=True)
        row.prop(settings, "user_preset_choice", text="")
        row.operator("procgen_maps.load_user_preset", text="Load", icon='IMPORT')
        row.operator("procgen_maps.delete_user_preset", text="", icon='TRASH')
        layout.operator("procgen_maps.open_user_presets_dir", icon='FILE_FOLDER')


class PROCGEN_PT_showcase_panel(_ProcgenPanel, bpy.types.Panel):
    bl_label = "Showcase Render"
    bl_idname = "PROCGEN_PT_showcase_panel"
    bl_parent_id = "PROCGEN_PT_main_panel"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout = self.layout
        settings = context.scene.procgen_maps
        layout.prop(settings, "showcase_angle")
        row = layout.row(align=True)
        row.prop(settings, "showcase_width")
        row.prop(settings, "showcase_height")
        layout.prop(settings, "showcase_samples")
        layout.row(align=True).prop(settings, "showcase_device", expand=True)
        layout.operator("procgen_maps.render_showcase", icon='RENDER_STILL')
        layout.separator()
        layout.operator("procgen_maps.render_interior", icon='CAMERA_DATA')
        layout.label(text="Select a building first to target it", icon='INFO')


class PROCGEN_PT_export_panel(_ProcgenPanel, bpy.types.Panel):
    bl_label = "Export"
    bl_idname = "PROCGEN_PT_export_panel"
    bl_parent_id = "PROCGEN_PT_main_panel"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout = self.layout
        settings = context.scene.procgen_maps
        layout.prop(settings, "export_directory")
        box = layout.box()
        box.label(text="Game Engine (glTF)", icon='MESH_CUBE')
        box.prop(settings, "export_naming")
        row = box.row(align=True)
        row.prop(settings, "export_collision", toggle=True)
        row.prop(settings, "export_lods", toggle=True)
        box.prop(settings, "export_walkable", toggle=True)
        box.prop(settings, "export_animations", toggle=True)
        box.prop(settings, "export_materials", toggle=True)
        col = layout.column(align=True)
        col.operator("procgen_maps.export_gltf", icon='EXPORT')
        col.operator("procgen_maps.export_fbx")
        col.operator("procgen_maps.export_usdz")
        col.operator("procgen_maps.export_svg")
        col.operator("procgen_maps.export_json")
        layout.operator("procgen_maps.export_graphics", icon='TEXTURE')


class PROCGEN_PT_validate_panel(_ProcgenPanel, bpy.types.Panel):
    bl_label = "Validate & Stats"
    bl_idname = "PROCGEN_PT_validate_panel"
    bl_parent_id = "PROCGEN_PT_main_panel"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout = self.layout
        settings = context.scene.procgen_maps
        layout.operator("procgen_maps.validate_map", icon='CHECKMARK')
        if settings.validation_summary:
            layout.label(text=settings.validation_summary,
                         icon='CHECKMARK' if settings.validation_summary.startswith("OK") else 'ERROR')
        col = layout.column(align=True)
        col.label(text=f"Objects: {settings.stat_objects:,}")
        col.label(text=f"Vertices: {settings.stat_vertices:,}")
        col.label(text=f"Faces: {settings.stat_faces:,}")
        col.label(text=f"Last generate: {settings.stat_generate_seconds:.2f} s")


classes = (PROCGEN_PT_main_panel, PROCGEN_PT_generate_panel, PROCGEN_PT_shape_panel, PROCGEN_PT_lighting_panel,
           PROCGEN_PT_graphics_panel, PROCGEN_PT_animation_panel,
           PROCGEN_PT_user_presets_panel, PROCGEN_PT_showcase_panel, PROCGEN_PT_export_panel,
           PROCGEN_PT_validate_panel)


def register():
    register_classes(classes)


def unregister():
    unregister_classes(classes)
