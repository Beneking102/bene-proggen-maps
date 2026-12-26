"""F-curves without `keyframe_insert`: thousands of keys in one call each."""


def new_curves(obj, name="Motion"):
    """The F-curve collection of a fresh action on `obj` (Blender 4.4
    introduced slots, 5.0 dropped `action.fcurves`)."""
    import bpy

    animation = obj.animation_data or obj.animation_data_create()
    old = animation.action
    action = bpy.data.actions.new(obj.name)
    animation.action = action
    if old is not None and old.users == 0:
        bpy.data.actions.remove(old)
    if not hasattr(action, "slots"):
        return action.fcurves
    slot = action.slots.new(id_type='OBJECT', name=obj.name)
    animation.action_slot = slot
    return action.layers.new(name).strips.new(type='KEYFRAME').channelbag(slot, ensure=True).fcurves


def curves_of(obj):
    """The F-curves that move `obj`."""
    animation = obj.animation_data
    action = animation.action if animation is not None else None
    if action is None:
        return []
    if not hasattr(action, "layers"):
        return list(action.fcurves)
    return [curve for layer in action.layers for strip in layer.strips for bag in strip.channelbags for curve in bag.fcurves]


def write_curves(obj, channels, frames, smooth=False, repeat=False):
    """Replace `obj`'s animation: [(data path, index, values)], one value per frame in `frames`."""
    import numpy as np

    curves = new_curves(obj)
    count = len(frames)
    for path, axis, values in channels:
        curve = curves.new(path, index=axis)
        curve.keyframe_points.add(count)
        curve.keyframe_points.foreach_set("co", np.column_stack([frames, values]).astype(np.float32).ravel())
        curve.keyframe_points.foreach_set("interpolation", np.full(count, 2 if smooth else 1, dtype=np.uint8))   # BEZIER / LINEAR
        if repeat:
            curve.modifiers.new('CYCLES')
        curve.update()
