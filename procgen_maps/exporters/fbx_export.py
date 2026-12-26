"""FBX export, wrapping Blender's built-in io_scene_fbx exporter."""


def is_fbx_available() -> bool:
    """Whether Blender's FBX exporter operator is registered (the io_scene_fbx add-on)."""
    import bpy

    return hasattr(bpy.ops.export_scene, "fbx")


def export_fbx(filepath: str) -> None:
    """Export the whole scene to `filepath` with Blender's FBX exporter."""
    import bpy

    from ..assets import scatter
    from ..generators.city import traffic
    from ..rendering import stage

    # Objects sharing a mesh instead of collection instances: for every instance
    # Blender's exporter walks through all the others, minutes for a village.
    with stage.hidden(), traffic.without_beams(), scatter.expanded(as_meshes=True):
        bpy.ops.export_scene.fbx(filepath=filepath, use_selection=False,
                                 apply_unit_scale=True, apply_scale_options='FBX_SCALE_ALL',
                                 # One take over the scene's frame range. By default Blender tries every
                                 # car's keyframes on every object, which takes minutes for a village.
                                 bake_anim_use_all_actions=False, bake_anim_use_nla_strips=False, bake_anim_step=5.0)
