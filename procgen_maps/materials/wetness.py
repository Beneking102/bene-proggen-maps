"""Rain on the ground: one shared node group that darkens a surface, makes it
glossy and fills its low spots with mirror-flat puddles.

Roads, sidewalks, parking lots and park paths route color, roughness and
normal through it; `set_wetness` retunes all of them at once (the Graphics
panel's *Wetness* slider, 0 = dry and exactly the old look). The puddles
are what gives the planar reflections (rendering/reflections.py) something
to show; Cycles traces the same reflections without any probe.
"""
GROUP_NAME = "ProcgenMaps_Wetness"
VALUE_NODE_NAME = "ProcgenMaps_WetnessValue"
PUDDLE_ROUGHNESS = 0.015
PUDDLE_SCALE = 0.22          # noise frequency per meter: puddles a few meters across

_state = {"wetness": 0.0}


def puddle_threshold(wetness: float) -> float:
    """Noise value above which a point is under water: nothing when dry,
    roughly a third of the ground in heavy rain. Pure Python."""
    return 0.78 - 0.26 * max(0.0, min(1.0, wetness))


def get_or_create_group():
    """The shared wetness node group (created once)."""
    import bpy

    from .node_builder import NodeBuilder

    existing = bpy.data.node_groups.get(GROUP_NAME)
    if existing is not None:
        return existing
    group = bpy.data.node_groups.new(GROUP_NAME, "ShaderNodeTree")
    for direction in ('INPUT', 'OUTPUT'):
        for name, kind in (("Color", "NodeSocketColor"), ("Roughness", "NodeSocketFloat"), ("Normal", "NodeSocketVector")):
            group.interface.new_socket(name, in_out=direction, socket_type=kind)
    nb = NodeBuilder(group)
    links = group.links
    group_in, group_out = nb.new("NodeGroupInput"), nb.new("NodeGroupOutput")
    wet_node = nb.new("ShaderNodeValue")
    wet_node.name = VALUE_NODE_NAME
    wet_node.label = "Wetness"
    wet_node.outputs[0].default_value = _state["wetness"]
    wet = wet_node.outputs[0]

    geometry = nb.new("ShaderNodeNewGeometry")
    facing = nb.new("ShaderNodeSeparateXYZ")
    links.new(geometry.outputs["True Normal"], facing.inputs["Vector"])
    level = nb.map_range(facing.outputs["Z"], 0.95, 0.99, 0.0, 1.0)     # no puddles on curbs and ramps
    basin = nb.noise(geometry.outputs["Position"], PUDDLE_SCALE, detail=3.0, roughness=0.45)
    # Same line as puddle_threshold(), as nodes.
    threshold = nb.math('SUBTRACT', 0.78, nb.math('MULTIPLY', wet, 0.26))
    fill = nb.math('MULTIPLY', nb.math('SUBTRACT', basin, threshold), 28.0)
    fill = nb.math('MINIMUM', nb.math('MAXIMUM', fill, 0.0), 1.0)
    # The last factor kills puddles entirely as the slider reaches 0.
    puddle = nb.math('MULTIPLY', nb.math('MULTIPLY', fill, level), nb.math('MINIMUM', nb.math('MULTIPLY', wet, 8.0), 1.0))

    darken = nb.math('SUBTRACT', 1.0, nb.math('MAXIMUM', nb.math('MULTIPLY', wet, 0.42), nb.math('MULTIPLY', puddle, 0.6)))
    tinted = nb.new("ShaderNodeVectorMath")
    tinted.operation = 'SCALE'
    links.new(group_in.outputs["Color"], tinted.inputs[0])
    links.new(darken, tinted.inputs["Scale"])
    links.new(tinted.outputs["Vector"], group_out.inputs["Color"])

    def lerp(a, b, factor):
        return nb.math('ADD', nb.math('MULTIPLY', a, nb.math('SUBTRACT', 1.0, factor)), nb.math('MULTIPLY', b, factor))

    damp = lerp(group_in.outputs["Roughness"], nb.math('MULTIPLY', group_in.outputs["Roughness"], 0.38), wet)
    links.new(lerp(damp, PUDDLE_ROUGHNESS, puddle), group_out.inputs["Roughness"])

    # Water levels the surface: blend the bumped normal back to the plain one.
    flat = nb.new("ShaderNodeMix")
    flat.data_type = 'VECTOR'
    links.new(puddle, flat.inputs[0])
    links.new(group_in.outputs["Normal"], flat.inputs[4])
    links.new(geometry.outputs["Normal"], flat.inputs[5])
    links.new(flat.outputs[1], group_out.inputs["Normal"])
    return group


def apply(material):
    """Route a Principled material's color, roughness and normal through
    the wetness group. Call it after every other layer is in place."""
    tree = material.node_tree
    bsdf = next((n for n in tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled"), None)
    if bsdf is None or any(n.bl_idname == "ShaderNodeGroup" and n.node_tree is not None
                           and n.node_tree.name == GROUP_NAME for n in tree.nodes):
        return material
    node = tree.nodes.new("ShaderNodeGroup")
    node.node_tree = get_or_create_group()
    for name, target in (("Color", "Base Color"), ("Roughness", "Roughness"), ("Normal", "Normal")):
        socket = bsdf.inputs[target]
        if socket.is_linked:
            tree.links.new(socket.links[0].from_socket, node.inputs[name])
        elif name == "Normal":
            tree.links.new(tree.nodes.new("ShaderNodeNewGeometry").outputs["Normal"], node.inputs[name])
        else:
            node.inputs[name].default_value = socket.default_value
        tree.links.new(node.outputs[name], socket)
    return material


def set_wetness(wetness: float):
    """Retune the shared group: 0 dry ... 1 heavy rain."""
    import bpy

    _state["wetness"] = max(0.0, min(1.0, float(wetness)))
    group = bpy.data.node_groups.get(GROUP_NAME)
    node = group.nodes.get(VALUE_NODE_NAME) if group is not None else None
    if node is not None:
        node.outputs[0].default_value = _state["wetness"]
