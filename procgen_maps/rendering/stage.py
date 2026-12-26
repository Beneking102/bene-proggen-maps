"""The `ProcgenMaps_Graphics` collection: helper objects that light and
reflect the map (planar probes, the fog volume) but are not part of it.
It sits next to the generated map, not inside it, so a regenerate, the
statistics and the validator never see these objects; exporters take the
whole collection out of the scene with `hidden`."""
from contextlib import contextmanager

COLLECTION_NAME = "ProcgenMaps_Graphics"


def get_or_create_collection():
    """The graphics helper collection, linked to the current scene."""
    import bpy

    collection = bpy.data.collections.get(COLLECTION_NAME) or bpy.data.collections.new(COLLECTION_NAME)
    root = bpy.context.scene.collection
    if root.children.get(COLLECTION_NAME) is None:
        root.children.link(collection)
    return collection


def remove(obj):
    """Delete a helper object and its data block."""
    import bpy

    data = obj.data
    blocks = bpy.data.meshes if obj.type == 'MESH' else bpy.data.lightprobes
    bpy.data.objects.remove(obj, do_unlink=True)
    if data is not None and data.users == 0:
        blocks.remove(data)


@contextmanager
def hidden():
    """Take the helpers out of the scene for the duration of an export."""
    import bpy

    collection = bpy.data.collections.get(COLLECTION_NAME)
    root = bpy.context.scene.collection
    linked = collection is not None and root.children.get(COLLECTION_NAME) is not None
    if linked:
        root.children.unlink(collection)
    try:
        yield
    finally:
        if linked:
            root.children.link(collection)
