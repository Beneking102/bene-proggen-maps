"""Procedural instancing with Geometry Nodes.

Two objects replace what used to be thousands of Empties:

- `ProcgenMaps_PropScatter` holds one vertex per planned tree, car and
  bench (with asset / rotation / scale attributes) and instances the
  shared asset meshes on them. The node tree picks the detailed or the
  simple mesh by distance from the scene camera and sways the trees from
  the frame number - it replaces two Python drivers *per tree*.
- `ProcgenMaps_GroundCover` scatters grass, flowers, ferns and stones over
  the terrain around the camera. Density comes from the terrain's own
  attributes (generators/landscape.py `ground_cover`), so ploughed fields
  stay bare and nothing grows through a road or a house.

A game engine cannot read a node tree, so exporters call `expand` to get
ordinary collection instances back for the duration of an export.
"""
import math

PROP_SCATTER_NAME = "ProcgenMaps_PropScatter"
GROUND_COVER_NAME = "ProcgenMaps_GroundCover"
SCATTER_PROPERTY = "procgen_maps_scatter"          # "props" | "cover"
ASSET_LIST_PROPERTY = "procgen_maps_scatter_assets"
INSTANCED_CATEGORIES = ("tree", "car", "bench", "greenery", "street")    # lamps keep their Empties: each one owns a night light

_SOURCE_PREFIX = "ProcgenMaps_AssetSrc_Scatter_"
_COVER_SOURCE = "ProcgenMaps_AssetSrc_Cover"
DEFAULT_LOD_DISTANCE = 140.0
DEFAULT_COVER_DISTANCE = 80.0
COVER_PER_SQM = 16.0          # tufts per square meter next to the camera at density 1
GROUND_COVER_CLEARANCE = 0.3  # meters cover keeps from roads, walls and paving

_SWAY_FREQUENCY = (0.02, 0.04)       # radians per frame
_SWAY_AMPLITUDE = (0.012, 0.027)     # radians


def split_placements(placements):
    """(instanced, individual) placements by asset category. Pure Python."""
    from . import library

    instanced, individual = [], []
    for placement in placements:
        target = instanced if library.get_asset(placement.asset_id).category in INSTANCED_CATEGORIES else individual
        target.append(placement)
    return instanced, individual


# --- node tree helpers ----------------------------------------------------------

class _Tree:
    """Shorthand for building a geometry node group."""

    def __init__(self, name, inputs):
        import bpy

        self.group = bpy.data.node_groups.new(name, "GeometryNodeTree")
        face = self.group.interface
        face.new_socket("Geometry", in_out='INPUT', socket_type='NodeSocketGeometry')
        for label, kind, default in inputs:
            socket = face.new_socket(label, in_out='INPUT', socket_type=kind)
            if default is not None:
                socket.default_value = default
        face.new_socket("Geometry", in_out='OUTPUT', socket_type='NodeSocketGeometry')
        self.source = self.new("NodeGroupInput").outputs
        self.sink = self.new("NodeGroupOutput").inputs
        self._column = 0

    def new(self, bl_idname, **properties):
        node = self.group.nodes.new(bl_idname)
        count = len(self.group.nodes)
        node.location = ((count // 8) * 220, -(count % 8) * 170)
        for key, value in properties.items():
            setattr(node, key, value)
        return node

    def plug(self, value, socket):
        if hasattr(value, "links"):
            self.group.links.new(value, socket)
        else:
            socket.default_value = value

    def math(self, operation, a, b=0.0):
        node = self.new("ShaderNodeMath", operation=operation)
        self.plug(a, node.inputs[0])
        self.plug(b, node.inputs[1])
        return node.outputs[0]

    def compare(self, a, operation, b):
        """Boolean from a float comparison: 1 where a > b or a < b."""
        return self.math('GREATER_THAN' if operation == '>' else 'LESS_THAN', a, b)

    def attribute(self, name, data_type='FLOAT'):
        node = self.new("GeometryNodeInputNamedAttribute", data_type=data_type)
        node.inputs["Name"].default_value = name
        return next(s for s in node.outputs if s.name == "Attribute" and s.enabled)

    def random(self, low, high, seed):
        node = self.new("FunctionNodeRandomValue", data_type='FLOAT')
        low_socket, high_socket = [s for s in node.inputs if s.name in ("Min", "Max") and s.enabled][:2]
        low_socket.default_value, high_socket.default_value = low, high
        node.inputs["Seed"].default_value = seed
        return next(s for s in node.outputs if s.enabled)

    def camera_place(self):
        """(position, viewing direction) of the scene camera."""
        info = self.new("GeometryNodeObjectInfo", transform_space='RELATIVE')
        try:
            self.plug(self.new("GeometryNodeInputActiveCamera").outputs[0], info.inputs["Object"])
        except RuntimeError:
            pass   # Blender before 4.3 has no Active Camera node
        turn = self.new("FunctionNodeRotateVector")
        turn.inputs["Vector"].default_value = (0.0, 0.0, -1.0)
        self.plug(info.outputs["Rotation"], turn.inputs["Rotation"])
        return info.outputs["Location"], turn.outputs[0]

    def camera_distance(self, flat=False):
        """Distance of a point to the scene camera (horizontal if `flat`).
        Without a camera the map's center stands in for it."""
        offset = self.new("ShaderNodeVectorMath", operation='SUBTRACT')
        self.plug(self.new("GeometryNodeInputPosition").outputs[0], offset.inputs[0])
        try:
            camera = self.new("GeometryNodeInputActiveCamera")
            info = self.new("GeometryNodeObjectInfo", transform_space='RELATIVE')
            self.plug(camera.outputs[0], info.inputs["Object"])
            self.plug(info.outputs["Location"], offset.inputs[1])
        except RuntimeError:
            pass   # Blender before 4.3 has no Active Camera node
        flatten = self.new("ShaderNodeVectorMath", operation='MULTIPLY')
        self.plug(offset.outputs[0], flatten.inputs[0])
        flatten.inputs[1].default_value = (1.0, 1.0, 0.0 if flat else 1.0)
        length = self.new("ShaderNodeVectorMath", operation='LENGTH')
        self.plug(flatten.outputs[0], length.inputs[0])
        return length.outputs["Value"]

    def rotation(self, x, y, z):
        combine = self.new("ShaderNodeCombineXYZ")
        for index, value in enumerate((x, y, z)):
            self.plug(value, combine.inputs[index])
        return combine.outputs[0]

    def instances(self, points, collection, index, rotation, scale, selection=None):
        info = self.new("GeometryNodeCollectionInfo", transform_space='ORIGINAL')
        self.plug(collection, info.inputs["Collection"])
        info.inputs["Separate Children"].default_value = True
        info.inputs["Reset Children"].default_value = True
        node = self.new("GeometryNodeInstanceOnPoints")
        self.plug(points, node.inputs["Points"])
        self.plug(info.outputs[0], node.inputs["Instance"])
        node.inputs["Pick Instance"].default_value = True
        self.plug(index, node.inputs["Instance Index"])
        self.plug(rotation, node.inputs["Rotation"])
        self.plug(scale, node.inputs["Scale"])
        if selection is not None:
            self.plug(selection, node.inputs["Selection"])
        return node.outputs[0]


def _prop_scatter_group():
    import bpy

    existing = bpy.data.node_groups.get(PROP_SCATTER_NAME)
    if existing is not None:
        return existing
    t = _Tree(PROP_SCATTER_NAME, (("Detailed", 'NodeSocketCollection', None), ("Simple", 'NodeSocketCollection', None),
                                  ("Detail Distance", 'NodeSocketFloat', DEFAULT_LOD_DISTANCE), ("Wind", 'NodeSocketFloat', 1.0)))
    points = t.new("GeometryNodeMeshToPoints")
    t.plug(t.source["Geometry"], points.inputs["Mesh"])
    asset = t.attribute("scatter_asset", 'INT')
    scale = t.attribute("scatter_scale")
    frame = t.new("GeometryNodeInputSceneTime").outputs["Frame"]
    is_tree = t.math('MULTIPLY', t.attribute("scatter_sway"), t.source["Wind"])

    def sway(seed):
        phase = t.math('ADD', t.math('MULTIPLY', frame, t.random(*_SWAY_FREQUENCY, seed)), t.random(0.0, math.tau, seed + 1))
        return t.math('MULTIPLY', t.math('MULTIPLY', t.math('SINE', phase), t.random(*_SWAY_AMPLITUDE, seed + 2)), is_tree)

    rotation = t.rotation(sway(1), sway(11), t.attribute("scatter_rotation"))
    near = t.compare(t.camera_distance(), '<', t.source["Detail Distance"])
    join = t.new("GeometryNodeJoinGeometry")
    for collection, selection in (("Detailed", near), ("Simple", t.math('SUBTRACT', 1.0, near))):
        t.plug(t.instances(points.outputs[0], t.source[collection], asset, rotation, scale, selection), join.inputs[0])
    t.plug(join.outputs[0], t.sink["Geometry"])
    return t.group


def _ground_cover_group():
    import bpy

    from . import cover

    existing = bpy.data.node_groups.get(GROUND_COVER_NAME)
    if existing is not None:
        return existing
    t = _Tree(GROUND_COVER_NAME, (("Terrain", 'NodeSocketObject', None), ("Cover", 'NodeSocketCollection', None),
                                  ("Density", 'NodeSocketFloat', 1.0),
                                  ("Distance", 'NodeSocketFloat', DEFAULT_COVER_DISTANCE),
                                  ("Seed", 'NodeSocketInt', 0)))
    ground = t.new("GeometryNodeObjectInfo", transform_space='RELATIVE')
    t.plug(t.source["Terrain"], ground.inputs["Object"])
    # Thin out toward the cover distance (squared: most tufts where they are visible).
    fade = t.math('MAXIMUM', t.math('SUBTRACT', 1.0, t.math('DIVIDE', t.camera_distance(flat=True), t.source["Distance"])), 0.0)
    density = t.math('MULTIPLY', t.math('MULTIPLY', t.math('MULTIPLY', fade, fade), t.attribute("procgen_maps_cover")),
                     t.math('MULTIPLY', t.source["Density"], COVER_PER_SQM))
    spread = t.new("GeometryNodeDistributePointsOnFaces", distribute_method='RANDOM')
    t.plug(ground.outputs["Geometry"], spread.inputs["Mesh"])
    t.plug(density, next(s for s in spread.inputs if s.name == "Density" and s.enabled))
    t.plug(t.source["Seed"], spread.inputs["Seed"])
    # The clearance is a distance in meters, so it interpolates exactly
    # between the terrain's 2 m vertices - a density mask would not.
    clear = t.new("GeometryNodeDeleteGeometry", domain='POINT')
    t.plug(spread.outputs["Points"], clear.inputs["Geometry"])
    t.plug(t.compare(t.attribute("procgen_maps_clearance"), '<', GROUND_COVER_CLEARANCE), clear.inputs["Selection"])

    # cover.COVER_ASSETS lists grass variants first; the rarer kinds follow with their share.
    grass = sum(1 for asset in cover.COVER_ASSETS if asset.kind == "grass")
    index = t.math('FLOOR', t.random(0.0, grass - 1e-3, 21))
    pick = t.random(0.0, 1.0, 22)
    threshold = 1.0
    for number, asset in enumerate(cover.COVER_ASSETS[grass:], start=grass):
        chosen = t.math('MULTIPLY', t.compare(pick, '<', threshold), t.compare(pick, '>', threshold - asset.share))
        index = t.math('ADD', t.math('MULTIPLY', index, t.math('SUBTRACT', 1.0, chosen)), t.math('MULTIPLY', chosen, number))
        threshold -= asset.share
    rotation = t.rotation(t.random(-0.12, 0.12, 23), t.random(-0.12, 0.12, 24), t.random(0.0, math.tau, 25))
    t.plug(t.instances(clear.outputs[0], t.source["Cover"], index, rotation, t.random(0.65, 1.35, 26)), t.sink["Geometry"])
    return t.group


def _set_input(modifier, identifier, value):
    """Blender 5.2 moved node modifier inputs from ID properties to typed RNA."""
    properties = getattr(modifier, "properties", None)
    if properties is not None and hasattr(properties, "inputs"):
        getattr(properties.inputs, identifier).value = value
    else:
        modifier[identifier] = value


def _set_modifier(obj, group, values):
    """Attach (or retune) `obj`'s node modifier; `values` by input label."""
    modifier = next((m for m in obj.modifiers if m.type == 'NODES'), None)
    if modifier is None:
        modifier = obj.modifiers.new("Procgen Maps", 'NODES')
    if modifier.node_group is not group:
        modifier.node_group = group
    for item in group.interface.items_tree:
        if item.item_type == 'SOCKET' and item.in_out == 'INPUT' and item.name in values:
            _set_input(modifier, item.identifier, values[item.name])
    # Writing an ID property does not tag the object by itself.
    obj.update_tag()
    return modifier


# --- sources ----------------------------------------------------------------------

def _source_collection(name, meshes):
    """An unlinked collection with one object per mesh. Collection Info
    hands children out in name order, hence the numbered names."""
    import bpy

    collection = bpy.data.collections.get(name)
    if collection is None:
        collection = bpy.data.collections.new(name)
    if len(collection.objects) != len(meshes):
        for obj in list(collection.objects):
            bpy.data.objects.remove(obj, do_unlink=True)
        for number, mesh in enumerate(meshes):
            collection.objects.link(bpy.data.objects.new(f"ProcgenMaps_AssetMaster_{name[-6:]}_{number:03d}", mesh))
    return collection


def _prop_sources():
    from . import factory, library

    ids = [a.asset_id for a in library.ASSET_DEFS.values() if a.category in INSTANCED_CATEGORIES]
    collections = [_source_collection(_SOURCE_PREFIX + detail,
                                      [factory.get_or_build_mesh(asset_id, detail) for asset_id in ids])
                   for detail in ("high", "low")]
    return ids, collections


# --- objects ----------------------------------------------------------------------

def _new_object(name, mesh, kind, collection):
    import bpy

    obj = bpy.data.objects.new(name, mesh)
    obj[SCATTER_PROPERTY] = kind
    (collection if collection is not None else bpy.context.scene.collection).objects.link(obj)
    return obj


def build_prop_scatter(placements, collection=None, lod_distance=DEFAULT_LOD_DISTANCE):
    """One instancing object for all `placements`; returns [object] ([] if there are none)."""
    import bpy
    import numpy as np

    from . import library

    if not placements:
        return []
    ids, (detailed, simple) = _prop_sources()
    number = {asset_id: index for index, asset_id in enumerate(ids)}
    mesh = bpy.data.meshes.new(PROP_SCATTER_NAME)
    mesh.vertices.add(len(placements))
    mesh.vertices.foreach_set("co", np.array([p.location for p in placements], dtype=np.float32).ravel())
    columns = (("scatter_asset", 'INT', np.int32, [number[p.asset_id] for p in placements]),
               ("scatter_rotation", 'FLOAT', np.float32, [p.rotation_z for p in placements]),
               ("scatter_scale", 'FLOAT', np.float32, [p.scale for p in placements]),
               ("scatter_sway", 'FLOAT', np.float32,
                [1.0 if library.get_asset(p.asset_id).category == "tree" else 0.0 for p in placements]))
    for name, data_type, dtype, values in columns:
        mesh.attributes.new(name, data_type, 'POINT').data.foreach_set("value", np.array(values, dtype=dtype))
    mesh.update()
    obj = _new_object(PROP_SCATTER_NAME, mesh, "props", collection)
    obj[ASSET_LIST_PROPERTY] = ";".join(ids)
    _set_modifier(obj, _prop_scatter_group(), {"Detailed": detailed, "Simple": simple, "Detail Distance": float(lod_distance)})
    return [obj]


def build_ground_cover(terrain_obj, collection=None, density=1.0, distance=DEFAULT_COVER_DISTANCE, seed=0):
    """The ground cover object for `terrain_obj` (which must carry the
    ground cover attributes); returns [object]."""
    import bpy

    from . import cover

    if terrain_obj is None or "procgen_maps_cover" not in terrain_obj.data.attributes:
        return []
    obj = _new_object(GROUND_COVER_NAME, bpy.data.meshes.new(GROUND_COVER_NAME), "cover", collection)
    obj.visible_shadow = False     # shadows of single blades: barely visible, but the bulk of EEVEE's shadow memory
    source = _source_collection(_COVER_SOURCE, cover.get_or_build_meshes())
    _set_modifier(obj, _ground_cover_group(), {"Terrain": terrain_obj, "Cover": source, "Density": float(density),
                                               "Distance": float(distance), "Seed": int(seed)})
    return [obj]


def scatter_objects(kind=None):
    """The scatter objects currently in the file, optionally of one kind."""
    import bpy

    return [obj for obj in bpy.data.objects if obj.get(SCATTER_PROPERTY) is not None
            and (kind is None or obj[SCATTER_PROPERTY] == kind)]


def set_season(bare: bool):
    """Swap all trees, instanced or not, for leafless ones (or back)."""
    import bpy

    from . import factory, library

    factory.set_bare_trees(bare)
    for asset in library.ASSET_DEFS.values():
        for detail in ("high", "medium", "low") if asset.category == "tree" else ():
            for suffix in ("", "_bare"):
                old = bpy.data.meshes.get(factory.mesh_name(asset.asset_id, detail) + suffix)
                mesh = factory.get_or_build_mesh(asset.asset_id, detail) if old is not None else None
                if mesh is not old:
                    old.user_remap(mesh)
                    bpy.data.meshes.remove(old)
    leaves = bpy.data.materials.get("ProcgenMaps_Prop_tree_canopy")
    if leaves is not None and leaves.users == 0:
        bpy.data.materials.remove(leaves)


def retune(cover_visible=True, density=None, distance=None, lod_distance=None, wind=None):
    """Apply the Graphics panel's instancing settings to existing scatter objects."""
    for obj in scatter_objects():
        if obj[SCATTER_PROPERTY] == "props":
            values = {"Detail Distance": lod_distance, "Wind": wind}
            _set_modifier(obj, _prop_scatter_group(), {k: float(v) for k, v in values.items() if v is not None})
            continue
        obj.hide_viewport = obj.hide_render = not cover_visible
        values = {"Density": density, "Distance": distance}
        _set_modifier(obj, _ground_cover_group(), {k: float(v) for k, v in values.items() if v is not None})


def purge_unused():
    """Remove the node groups and mesh sources once no scatter object uses them."""
    import bpy

    for name in (PROP_SCATTER_NAME, GROUND_COVER_NAME):
        group = bpy.data.node_groups.get(name)
        if group is not None and group.users == 0:
            bpy.data.node_groups.remove(group)
    sources = [c for c in bpy.data.collections if c.users == 0 and (c.name == _COVER_SOURCE or c.name in
               (_SOURCE_PREFIX + "high", _SOURCE_PREFIX + "low"))]
    masters = [obj for source in sources for obj in source.objects]
    meshes = {obj.data for obj in masters}
    bpy.data.batch_remove(masters)
    bpy.data.batch_remove([mesh for mesh in meshes if mesh.users == 0])
    bpy.data.batch_remove(sources)


def read_placements(obj):
    """[(asset_id, (x, y, z), rotation_z, scale)] stored in a prop scatter object."""
    import numpy as np

    mesh = obj.data
    count = len(mesh.vertices)
    ids = obj[ASSET_LIST_PROPERTY].split(";")
    coords = np.empty(count * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", coords)

    def column(name, dtype):
        values = np.empty(count, dtype=dtype)
        mesh.attributes[name].data.foreach_get("value", values)
        return values.tolist()

    return [(ids[asset], tuple(location), rotation, scale) for asset, location, rotation, scale in
            zip(column("scatter_asset", np.int32), coords.reshape(-1, 3).tolist(),
                column("scatter_rotation", np.float32), column("scatter_scale", np.float32))]


def expand(as_meshes=False):
    """Swap every scatter object for plain collection instances - or, with
    `as_meshes`, all props of the scene for ordinary objects sharing one mesh
    per asset. Returns (created objects, [(object, collection it was
    unlinked from)], [(asset id, detail) sources the factory built for it]);
    the caller undoes all three. Ground cover is render dressing and is left out."""
    import bpy

    from . import factory

    known = set(factory._source_collection_cache)
    created, unlinked = [], []
    for obj in scatter_objects():
        collections = list(obj.users_collection)
        if obj[SCATTER_PROPERTY] == "props" and collections:
            for asset_id, location, rotation_z, scale in read_placements(obj):
                if as_meshes:
                    source = factory._get_or_build_instance_source(asset_id, "high")
                    created.append(_mesh_copy(f"{asset_id}_inst", source, collections[:1]))
                    created[-1].location = location
                    created[-1].rotation_euler = (0.0, 0.0, rotation_z)
                    created[-1].scale = (scale,) * 3
                else:
                    created.append(factory.spawn(asset_id, location, rotation_z=rotation_z, scale=scale,
                                                 collection=collections[0], sway=False))
        for collection in collections:
            collection.objects.unlink(obj)
            unlinked.append((obj, collection))
    if as_meshes:
        for obj in list(bpy.context.scene.objects):
            source = obj.instance_collection if obj.type == 'EMPTY' else None
            if source is None or obj.get("procgen_maps_asset_id") is None or len(source.objects) != 1:
                continue
            collections = list(obj.users_collection)
            created.append(_mesh_copy(obj.name, source, collections))
            created[-1].matrix_world = obj.matrix_world.copy()
            for collection in collections:
                collection.objects.unlink(obj)
                unlinked.append((obj, collection))
    return created, unlinked, [key for key in factory._source_collection_cache if key not in known]


def _mesh_copy(name, source, collections):
    import bpy

    obj = bpy.data.objects.new(name, source.objects[0].data)
    for collection in collections:
        collection.objects.link(obj)
    return obj


class expanded:
    """Context manager around `expand` for exporters without scene surgery of their own."""

    def __init__(self, as_meshes=False):
        self.as_meshes = as_meshes

    def __enter__(self):
        self.created, self.unlinked, self.built = expand(self.as_meshes)
        return self

    def __exit__(self, *exc):
        import bpy

        from . import factory

        bpy.data.batch_remove(self.created)
        factory.release_sources(self.built)
        for obj, collection in self.unlinked:
            collection.objects.link(obj)
        return False
