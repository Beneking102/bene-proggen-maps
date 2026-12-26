"""Shader-node construction helper shared by the material modules."""


class NodeBuilder:
    """Tiny helper so shader math reads like arithmetic instead of thirty
    near-identical nodes.new()/links.new() blocks."""

    def __init__(self, node_tree):
        self.nodes = node_tree.nodes
        self.links = node_tree.links
        self._x = -2200
        self._y = 0

    def _place(self, node):
        node.location = (self._x, self._y)
        self._y -= 180
        if self._y < -2600:
            self._y = 0
            self._x += 220
        return node

    def _plug(self, socket, value):
        if isinstance(value, (int, float)):
            socket.default_value = float(value)
        else:
            self.links.new(value, socket)

    def math(self, op, a, b=0.0, c=None):
        node = self._place(self.nodes.new("ShaderNodeMath"))
        node.operation = op
        self._plug(node.inputs[0], a)
        self._plug(node.inputs[1], b)
        if c is not None:
            self._plug(node.inputs[2], c)
        return node.outputs[0]

    def new(self, bl_idname):
        return self._place(self.nodes.new(bl_idname))

    def attribute(self, name):
        node = self.new("ShaderNodeAttribute")
        # Per-face mesh attributes (generators/city/streets.py writes them),
        # not object properties: the whole network is one object since v0.12.
        node.attribute_type = 'GEOMETRY'
        node.attribute_name = name
        return node.outputs["Fac"]

    def uv(self, name):
        node = self.new("ShaderNodeUVMap")
        node.uv_map = name
        sep = self.new("ShaderNodeSeparateXYZ")
        self.links.new(node.outputs["UV"], sep.inputs["Vector"])
        return sep.outputs["X"], sep.outputs["Y"]

    def noise(self, vector, scale, detail=2.0, roughness=0.5):
        node = self.new("ShaderNodeTexNoise")
        node.inputs["Scale"].default_value = scale
        node.inputs["Detail"].default_value = detail
        node.inputs["Roughness"].default_value = roughness
        if vector is not None:
            self.links.new(vector, node.inputs["Vector"])
        return node.outputs["Fac"]

    def mix_color(self, fac, color_a, color_b):
        node = self.new("ShaderNodeMix")
        node.data_type = 'RGBA'
        node.blend_type = 'MIX'
        self._plug(node.inputs[0], fac)
        for index, value in ((6, color_a), (7, color_b)):
            if isinstance(value, tuple):
                node.inputs[index].default_value = value
            else:
                self.links.new(value, node.inputs[index])
        return node.outputs[2]

    def map_range(self, value, from_min, from_max, to_min, to_max):
        node = self.new("ShaderNodeMapRange")
        self._plug(node.inputs["Value"], value)
        node.inputs["From Min"].default_value = from_min
        node.inputs["From Max"].default_value = from_max
        node.inputs["To Min"].default_value = to_min
        node.inputs["To Max"].default_value = to_max
        return node.outputs["Result"]

    def band(self, value, center, half_width):
        """1 where |value - center| < half_width, else 0."""
        return self.math('LESS_THAN', self.math('ABSOLUTE', self.math('SUBTRACT', value, center)), half_width)


def drive_by_frame(socket, expression: str):
    """Animate a socket by the frame number. Expressions this simple run
    without Blender's permission to execute scripts."""
    driver = socket.driver_add("default_value").driver
    driver.type = 'SCRIPTED'
    driver.expression = expression
