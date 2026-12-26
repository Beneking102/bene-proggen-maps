"""Compositor post-processing: emissive bloom, color grading and vignette.

    Render -> exposure up -> Bloom -> CDL grade -> saturation -> vignette -> exposure down -> Output

The chain works at the *displayed* brightness: the addon renders with film
exposures between -4.1 EV (midday) and +1 EV (night), and a bloom
threshold in raw scene units would either set the whole day sky glowing or
never catch a street lamp. Bringing the view exposure in first and taking
it out again at the end makes one threshold right for both.

Blender 5.0 rebuilt the compositor (a node group on the scene, options as
sockets, no Composite node); 4.x keeps the tree on the scene. Both are
handled here. A compositor setup made by the user is never touched.
"""
from . import grading

TREE_NAME = "ProcgenMaps_Post"
_NODE_PREFIX = "ProcgenMaps_Post_"
_PASS_THROUGH_NODES = {"CompositorNodeRLayers", "CompositorNodeComposite", "CompositorNodeViewer", "NodeReroute"}
BLOOM_MAXIMUM = 40.0      # display-referred cap, so the sun disc does not flood the frame


def _own_tree(scene):
    """The scene's compositor tree if it is ours (created when the scene
    has none), else None."""
    import bpy

    if hasattr(scene, "compositing_node_group"):       # Blender 5.0+
        tree = scene.compositing_node_group
        if tree is None:
            tree = bpy.data.node_groups.get(TREE_NAME)
            if tree is None:
                tree = bpy.data.node_groups.new(TREE_NAME, "CompositorNodeTree")
                tree.interface.new_socket("Image", in_out='OUTPUT', socket_type='NodeSocketColor')
            scene.compositing_node_group = tree
        return tree if tree.name.startswith(TREE_NAME) else None
    if not scene.use_nodes:
        scene.use_nodes = True
    tree = scene.node_tree
    ours = any(node.name.startswith(_NODE_PREFIX) for node in tree.nodes)
    # A fresh 4.x tree only passes the render on (4.5 adds a viewer): nothing of the user's to lose.
    return tree if ours or {node.bl_idname for node in tree.nodes} <= _PASS_THROUGH_NODES else None


def _set(node, label, value, attribute=None, kind=None):
    """Set an option that is an input socket in newer Blenders and a node
    property in older ones. True if either took the value."""
    for socket in node.inputs:
        if socket.name == label and (kind is None or socket.type == kind):
            try:
                socket.default_value = value
                return True
            except (TypeError, ValueError):
                pass
    if attribute is not None and hasattr(node, attribute):
        try:
            setattr(node, attribute, value)
            return True
        except (TypeError, ValueError):
            pass
    return False


def _set_choice(node, label, attribute, *candidates):
    """`_set` for an enum whose item is spelled differently per version."""
    return any(_set(node, label, candidate, attribute) for candidate in candidates)


def _image(sockets):
    return next(s for s in sockets if s.name == "Image")


def _build(tree):
    tree.nodes.clear()
    links = tree.links

    def new(kind, name):
        node = tree.nodes.new(kind)
        node.name = _NODE_PREFIX + name
        node.location = (len(tree.nodes) * 200, 0)
        return node

    chain = [new("CompositorNodeRLayers", "Render")]
    for kind, name in (("CompositorNodeExposure", "ExposureIn"), ("CompositorNodeGlare", "Bloom"),
                       ("CompositorNodeColorBalance", "Grade"), ("CompositorNodeHueSat", "Saturation")):
        chain.append(new(kind, name))
    for before, after in zip(chain, chain[1:]):
        links.new(_image(before.outputs), _image(after.inputs))

    mask = new("CompositorNodeEllipseMask", "VignetteMask")
    blur = new("CompositorNodeBlur", "VignetteBlur")
    links.new(mask.outputs[0], _image(blur.inputs))
    _set_choice(blur, "Type", "filter_type", "Fast Gaussian", "FAST_GAUSS")
    try:
        mix = new("ShaderNodeMix", "Vignette")
        mix.data_type, mix.blend_type = 'RGBA', 'MULTIPLY'
        factor, first, second, result = mix.inputs[0], mix.inputs[6], mix.inputs[7], mix.outputs[2]
    except RuntimeError:
        mix = new("CompositorNodeMixRGB", "Vignette")
        mix.blend_type = 'MULTIPLY'
        factor, first, second, result = mix.inputs[0], mix.inputs[1], mix.inputs[2], mix.outputs[0]
    factor.default_value = 0.0
    links.new(_image(chain[-1].outputs), first)
    links.new(_image(blur.outputs), second)

    out = new("CompositorNodeExposure", "ExposureOut")
    links.new(result, _image(out.inputs))
    try:
        sink = new("CompositorNodeComposite", "Output")
    except RuntimeError:
        sink = new("NodeGroupOutput", "Output")
    links.new(_image(out.outputs), sink.inputs[0])


def apply(scene, bloom: float, bloom_threshold: float, bloom_size: float, grade_key: str, grade_strength: float,
          vignette: float) -> bool:
    """Build (once) and retune the post chain for the scene's current view
    exposure. Returns False, changing nothing, if the scene has a
    compositor setup that is not this addon's."""
    tree = _own_tree(scene)
    if tree is None:
        return False
    if tree.nodes.get(_NODE_PREFIX + "Bloom") is None:
        _build(tree)

    def node(name):
        return tree.nodes[_NODE_PREFIX + name]

    exposure = scene.view_settings.exposure
    _set(node("ExposureIn"), "Exposure", exposure)
    _set(node("ExposureOut"), "Exposure", -exposure)

    glare = node("Bloom")
    _set_choice(glare, "Type", "glare_type", "Bloom", "BLOOM")
    _set_choice(glare, "Quality", "quality", "High", "HIGH")
    _set(glare, "Threshold", float(bloom_threshold), "threshold")
    _set(glare, "Smoothness", 0.4)
    _set(glare, "Clamp", True)
    _set(glare, "Maximum", BLOOM_MAXIMUM)
    if not _set(glare, "Size", float(bloom_size)):
        _set(glare, "Size", max(1, min(9, round(1 + bloom_size * 8))), "size")
    if not _set(glare, "Strength", float(bloom)):
        _set(glare, "Mix", float(bloom) - 1.0, "mix")     # 4.2/4.3: -1 is the plain image
    glare.mute = bloom <= 0.0

    grade = grading.blended(grade_key, grade_strength)
    slope, offset, power = grading.cdl_parameters(grade)
    balance = node("Grade")
    _set_choice(balance, "Type", "correction_method", "Offset/Power/Slope (ASC-CDL)", "Offset/Power/Slope",
                "OFFSET_POWER_SLOPE")
    # The color sockets clamp at 0, so the offset goes in through the scalar
    # "basis" (the lowest channel) plus a non-negative rest.
    basis = min(offset)
    if not _set(balance, "Offset", basis, None, 'VALUE'):
        _set(balance, "Basis", basis, "offset_basis")
    for label, attribute, values in (("Offset", "offset", tuple(o - basis for o in offset)),
                                     ("Power", "power", power), ("Slope", "slope", slope)):
        if not _set(balance, label, (*values, 1.0), None, 'RGBA'):
            _set(balance, label, values, attribute)
    _set(node("Saturation"), "Saturation", grade.saturation)

    mask = node("VignetteMask")
    if not _set(mask, "Size", (0.80, 0.80)):
        mask.mask_width, mask.mask_height = 0.80, 0.80
    width = scene.render.resolution_x * scene.render.resolution_percentage / 100.0
    blur = node("VignetteBlur")
    if not _set(blur, "Size", (width * 0.16, width * 0.16)):
        blur.size_x = blur.size_y = int(width * 0.16)
    node("Vignette").inputs[0].default_value = float(vignette)
    scene.render.use_compositing = True
    return True
