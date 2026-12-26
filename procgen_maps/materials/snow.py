"""Snow cover: a node group between a material's own look and its shader.

White, rough and soft where a surface faces up, broken up by noise at the
edges. The nodes exist only while there is snow: `set_snow(0)` takes them out
of every material again, so a snow-free map pays nothing for the option.
"""
GROUP_NAME = "ProcgenMaps_Snow"
VALUE_NODE_NAME = "ProcgenMaps_SnowAmount"
NODE_PREFIX = "ProcgenMaps_SnowLayer"
SNOW_COLOR = (0.80, 0.84, 0.90, 1.0)

# How much of the snow stays on a material (1 = all of it). Roads are driven
# on and sidewalks swept. Names after the "ProcgenMaps_" prefix.
SHARES = {
    "Terrain": 1.0, "RoadAsphalt": 0.52, "RoadMarkings": 0.50, "RoadMarkingsYellow": 0.50, "Sidewalk": 0.78,
    "CityFacade": 0.7, "CityRoof": 1.0, "CityTrim": 0.9, "CityStone": 0.95, "CityAwning": 0.95,
    "Prop_parking_asphalt": 0.62, "Prop_parking_line": 0.62, "Prop_park_path": 0.72, "Prop_bridge": 0.7,
    "Prop_tree_canopy": 0.7, "Prop_tree_needles": 0.85, "Prop_tree_trunk": 0.75, "Prop_bush_leaf": 0.85,
    "Prop_car": 0.85, "Prop_bench": 0.95, "Prop_lamp_pole": 0.9, "Prop_street_metal": 0.8, "Prop_hydrant_red": 0.8,
    "Prop_rooftop_unit": 1.0, "Prop_rooftop_tank": 0.9, "Prop_fountain_stone": 0.9, "Prop_fountain_water": 0.8,
    "Prop_cover_grass": 0.75, "Prop_cover_fern": 0.8, "Prop_cover_flower_white": 1.0, "Prop_cover_flower_yellow": 0.9,
    "Prop_cover_stone": 0.95,
}
_LOCAL = ("Prop_car",)       # moves: its patches must travel with it


def cover_at(patch: float, amount: float, share: float = 1.0) -> float:
    """Snow (0 ... 1) on level ground where the patch noise is `patch`; the node group's own formula."""
    level = max(0.0, min(1.0, amount)) * share
    return max(0.0, min(1.0, (patch + level - 0.95) * 5.0)) * min(1.0, level * 8.0)


def get_or_create_group():
    """The shared snow group (created once)."""
    import bpy

    from .node_builder import NodeBuilder

    existing = bpy.data.node_groups.get(GROUP_NAME)
    if existing is not None:
        return existing
    group = bpy.data.node_groups.new(GROUP_NAME, "ShaderNodeTree")
    for name, kind in (("Color", "NodeSocketColor"), ("Roughness", "NodeSocketFloat"), ("Normal", "NodeSocketVector"),
                       ("Position", "NodeSocketVector"), ("Share", "NodeSocketFloat")):
        group.interface.new_socket(name, in_out='INPUT', socket_type=kind)
        if name in ("Color", "Roughness", "Normal"):
            group.interface.new_socket(name, in_out='OUTPUT', socket_type=kind)
    nb, links = NodeBuilder(group), group.links
    source, sink = nb.new("NodeGroupInput").outputs, nb.new("NodeGroupOutput").inputs
    amount = nb.new("ShaderNodeValue")
    amount.name = VALUE_NODE_NAME
    amount.outputs[0].default_value = 0.0
    facing = nb.new("ShaderNodeSeparateXYZ")
    links.new(source["Normal"], facing.inputs["Vector"])
    up = nb.map_range(facing.outputs["Z"], 0.30, 0.70, 0.0, 1.0)
    patch = nb.math('ADD', nb.math('MULTIPLY', nb.noise(source["Position"], 0.35, detail=3.0), 0.6),
                    nb.math('MULTIPLY', nb.noise(source["Position"], 4.0, detail=2.0), 0.4))
    level = nb.math('MULTIPLY', amount.outputs[0], source["Share"])
    cover = nb.math('MULTIPLY', nb.math('SUBTRACT', nb.math('ADD', patch, level), 0.95), 5.0)
    cover = nb.math('MINIMUM', nb.math('MAXIMUM', cover, 0.0), 1.0)
    cover = nb.math('MULTIPLY', nb.math('MULTIPLY', cover, nb.math('MINIMUM', nb.math('MULTIPLY', level, 8.0), 1.0)), up)
    links.new(nb.mix_color(cover, source["Color"], SNOW_COLOR), sink["Color"])
    kept = nb.math('MULTIPLY', source["Roughness"], nb.math('SUBTRACT', 1.0, cover))
    links.new(nb.math('ADD', kept, nb.math('MULTIPLY', cover, 0.62)), sink["Roughness"])
    # A blanket hides most of the relief below it.
    soft = nb.new("ShaderNodeMix")
    soft.data_type = 'VECTOR'
    links.new(nb.math('MULTIPLY', cover, 0.7), soft.inputs[0])
    links.new(source["Normal"], soft.inputs[4])
    links.new(nb.new("ShaderNodeNewGeometry").outputs["Normal"], soft.inputs[5])
    links.new(soft.outputs[1], sink["Normal"])
    return group


def _install(material, share, local):
    tree = material.node_tree
    if tree is None or any(node.name.startswith(NODE_PREFIX) for node in tree.nodes):
        return
    bsdf = next((n for n in tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled"), None)
    if bsdf is None:
        return
    layer = tree.nodes.new("ShaderNodeGroup")
    layer.name, layer.node_tree = NODE_PREFIX, get_or_create_group()
    layer.inputs["Share"].default_value = share
    where = tree.nodes.new("ShaderNodeTexCoord" if local else "ShaderNodeNewGeometry")
    where.name = NODE_PREFIX + "_Position"
    tree.links.new(where.outputs["Object" if local else "Position"], layer.inputs["Position"])
    translucent = next((n for n in tree.nodes if n.bl_idname == "ShaderNodeBsdfTranslucent"), None)
    for name, target in (("Color", bsdf.inputs["Base Color"]), ("Roughness", bsdf.inputs["Roughness"]), ("Normal", bsdf.inputs["Normal"])):
        if target.is_linked:
            tree.links.new(target.links[0].from_socket, layer.inputs[name])
        elif name == "Normal":
            normal = where if not local else tree.nodes.new("ShaderNodeNewGeometry")
            normal.name = NODE_PREFIX + ("_Position" if not local else "_Normal")
            tree.links.new(normal.outputs["Normal"], layer.inputs[name])
        else:
            layer.inputs[name].default_value = target.default_value
        tree.links.new(layer.outputs[name], target)
    if translucent is not None and translucent.inputs["Color"].is_linked:
        tree.links.new(layer.outputs["Color"], translucent.inputs["Color"])


def _uninstall(material):
    tree = material.node_tree
    added = [node for node in tree.nodes if node.name.startswith(NODE_PREFIX)] if tree is not None else []
    layer = next((node for node in added if node.name == NODE_PREFIX), None)
    if layer is None:
        return
    for name in ("Color", "Roughness", "Normal"):
        source = layer.inputs[name].links[0].from_socket if layer.inputs[name].is_linked else None
        targets = [link.to_socket for link in layer.outputs[name].links]
        if source is not None and not source.node.name.startswith(NODE_PREFIX):
            for target in targets:
                tree.links.new(source, target)
    for node in added:
        tree.nodes.remove(node)


def set_snow(amount: float):
    """Snow on the whole map: 0 none ... 1 deep winter."""
    import bpy

    amount = max(0.0, min(1.0, float(amount)))
    if amount > 0.0:
        group = get_or_create_group()
        group.nodes[VALUE_NODE_NAME].outputs[0].default_value = amount
        for short, share in SHARES.items():
            material = bpy.data.materials.get(f"ProcgenMaps_{short}")
            if material is not None:
                _install(material, share, short in _LOCAL)
        return
    group = bpy.data.node_groups.get(GROUP_NAME)
    if group is None:
        return
    for material in bpy.data.materials:
        if material.name.startswith("ProcgenMaps_"):
            _uninstall(material)
    if group.users == 0:
        bpy.data.node_groups.remove(group)
