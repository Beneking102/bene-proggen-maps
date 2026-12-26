"""Real glTF materials for the game export.

The addon's shaders are procedural node trees; glTF can only store a color
and image textures, so a plain export of them arrives gray in every
engine. For the duration of an export each object's materials are swapped
(per object, the meshes keep theirs) for simple Principled ones:

    base color   = palette color x albedo detail texture (AO baked in)
    roughness    = texture (glTF's G channel)
    normal       = texture made from the height map
    emission     = kept where it is a constant (lamps, signs)

with UVs in tile units, so bricks keep their real size on every wall.
Buildings take their facade and roof color from the palette index they
were generated with. `install` records every change in the export's
`_Surgery`, which undoes them.
"""
TEXTURE_SIZE = 512
UV_NAME = "ProcgenMaps_Export"
MATERIAL_PREFIX = "PM_"
TINT_STEPS = 3               # facade brightness variants per color; more would cost draw calls


def tint_level(tint: float) -> int:
    """The brightness step (0 .. TINT_STEPS-1) of a building's 0..1 tint."""
    return max(0, min(TINT_STEPS - 1, int(tint * TINT_STEPS)))


def tinted(color, level: int):
    """`color` (r, g, b) at a brightness step, over the shader's own 0.85..1.15 range."""
    factor = 0.85 + 0.30 * (level + 0.5) / TINT_STEPS
    return tuple(min(1.0, c * factor) for c in color[:3])


def detail_texture(albedo, ao, ao_weight: float, gray: bool):
    """(linear texture 0..1, gain): the albedo relative to its own average,
    scaled to fit an 8-bit image. color x texture x gain is what the
    shader computes. Pure numpy."""
    import numpy as np

    ratio = np.asarray(albedo, dtype=np.float32)
    if gray:
        ratio = np.repeat((ratio @ np.array((0.2126, 0.7152, 0.0722), dtype=np.float32))[..., None], 3, axis=-1)
    ratio = ratio / np.maximum(ratio.reshape(-1, 3).mean(axis=0), 0.01)
    ratio = ratio * (1.0 - ao_weight + ao_weight * np.asarray(ao, dtype=np.float32))[..., None]
    gain = max(float(np.percentile(ratio, 99.5)), 1e-3)
    return np.clip(ratio / gain, 0.0, 1.0), gain


def tile_coordinates(points, normals, slope):
    """(n, 2) texture coordinates in meters for points with face normals:
    horizontal faces map x/y; steep ones - and with `slope` every tilted
    one - map (level direction, up the slope), like pbr.slope_coordinates."""
    import numpy as np

    points, normals = np.asarray(points, dtype=np.float64), np.asarray(normals, dtype=np.float64)
    level = np.stack((-normals[:, 1], normals[:, 0], np.zeros(len(normals))), axis=1)
    length = np.linalg.norm(level, axis=1)
    steep = np.where(np.asarray(slope, dtype=bool), length > 0.02, length > 0.72)
    level /= np.maximum(length, 1e-9)[:, None]
    up = np.cross(normals, level)
    result = points[:, :2].copy()
    result[steep, 0] = np.einsum("ij,ij->i", points, level)[steep]
    result[steep, 1] = np.einsum("ij,ij->i", points, up)[steep]
    return result


# --- bpy half ----------------------------------------------------------------

class _Library:
    """The export materials and images made so far."""

    def __init__(self, surgery):
        self.surgery = surgery
        self.materials = {}
        self.images = {}

    def _image(self, name, pixels, colorspace):
        import bpy
        import numpy as np

        size = pixels.shape[0]
        image = bpy.data.images.new(f"{MATERIAL_PREFIX}{name}", size, size, alpha=False)
        image.colorspace_settings.name = colorspace
        rgba = np.ones((size, size, 4), dtype=np.float32)
        rgba[..., :3] = pixels
        image.pixels.foreach_set(rgba.ravel())
        image.update()
        image.pack()
        self.surgery.created_images.append(image)
        return image

    def texture_set(self, name):
        """(albedo image, gain, metal/rough image, normal image, meters)."""
        import numpy as np

        from ..materials import pbr, pbr_textures

        if name not in self.images:
            maps = pbr_textures.build(name, TEXTURE_SIZE)
            detail, gain = detail_texture(maps.albedo, maps.ao, pbr.AO_WEIGHT, name in pbr._TINT_ONLY)
            packed = np.stack((np.ones_like(maps.roughness), maps.roughness,
                               np.full_like(maps.roughness, maps.metallic)), axis=-1)
            self.images[name] = (self._image(f"{name}_Albedo", pbr_textures.linear_to_srgb(detail), "sRGB"), gain,
                                 self._image(f"{name}_MetallicRoughness", packed, "Non-Color"),
                                 self._image(f"{name}_Normal", maps.normal(), "Non-Color"), maps.meters)
        return self.images[name]

    def material(self, name, color, roughness, set_name=None, emission=None, metallic=0.0):
        import bpy

        if name in self.materials:
            return self.materials[name]
        mat = bpy.data.materials.new(name)
        mat.use_nodes = True
        nodes, links = mat.node_tree.nodes, mat.node_tree.links
        bsdf = next(n for n in nodes if n.bl_idname == "ShaderNodeBsdfPrincipled")
        color = (*color[:3], 1.0)
        bsdf.inputs["Roughness"].default_value = roughness
        bsdf.inputs["Metallic"].default_value = metallic
        if emission is not None:
            bsdf.inputs["Emission Color"].default_value = (*emission[0][:3], 1.0)
            bsdf.inputs["Emission Strength"].default_value = emission[1]
        if set_name is None:
            bsdf.inputs["Base Color"].default_value = color
        else:
            albedo, gain, packed, normal, _meters = self.texture_set(set_name)
            uv = nodes.new("ShaderNodeUVMap")
            uv.uv_map = UV_NAME

            def texture(image):
                node = nodes.new("ShaderNodeTexImage")
                node.image = image
                links.new(uv.outputs["UV"], node.inputs["Vector"])
                return node.outputs["Color"]

            tint = nodes.new("ShaderNodeMix")
            tint.data_type, tint.blend_type = 'RGBA', 'MULTIPLY'
            tint.inputs[0].default_value = 1.0
            links.new(texture(albedo), tint.inputs[6])
            tint.inputs[7].default_value = (*(min(1.0, c * gain) for c in color[:3]), 1.0)
            links.new(tint.outputs[2], bsdf.inputs["Base Color"])
            channels = nodes.new("ShaderNodeSeparateColor")
            links.new(texture(packed), channels.inputs["Color"])
            links.new(channels.outputs["Green"], bsdf.inputs["Roughness"])
            links.new(channels.outputs["Blue"], bsdf.inputs["Metallic"])
            bump = nodes.new("ShaderNodeNormalMap")
            bump.uv_map = UV_NAME
            links.new(texture(normal), bump.inputs["Color"])
            links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
        self.materials[name] = mat
        self.surgery.created_materials.append(mat)
        return mat


def _describe(material):
    """(color, roughness, texture set, emission, metallic) of an addon material, read from its nodes."""
    from ..materials import pbr

    color, roughness, set_name, emission, metallic = tuple(material.diffuse_color), 0.8, None, None, 0.0
    if material.use_nodes and material.node_tree is not None:
        for node in material.node_tree.nodes:
            if node.bl_idname == "ShaderNodeGroup" and node.node_tree is not None \
                    and node.node_tree.name.startswith(pbr.GROUP_PREFIX) and set_name is None:
                set_name = node.node_tree.name[len(pbr.GROUP_PREFIX):].rsplit("_", 1)[0]
        bsdf = next((n for n in material.node_tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled"), None)
        if bsdf is not None:
            if not bsdf.inputs["Base Color"].is_linked:
                color = tuple(bsdf.inputs["Base Color"].default_value)
            if not bsdf.inputs["Roughness"].is_linked:
                roughness = bsdf.inputs["Roughness"].default_value
            metallic = bsdf.inputs["Metallic"].default_value
            strength = bsdf.inputs["Emission Strength"]
            value = strength.default_value
            if strength.is_linked and strength.links[0].from_node.bl_idname == "ShaderNodeValue":
                value = strength.links[0].from_node.outputs[0].default_value
                linked = False
            else:
                linked = strength.is_linked
            glow = bsdf.inputs["Emission Color"]
            if value > 0.0 and not linked and not glow.is_linked and max(glow.default_value[:3]) > 0.0:
                emission = (tuple(glow.default_value), value)
    return color, roughness, set_name, emission, metallic


def _replacement(library, material, obj):
    """The export material for `material` on `obj`."""
    from ..materials import city_mat, terrain_mat

    short = material.name.replace("ProcgenMaps_", "")
    if material.name == city_mat.CITY_MATERIAL_NAME and obj.get("procgen_maps_material_index") is not None:
        index = int(obj["procgen_maps_material_index"]) % len(city_mat._FACADE_COLORS)
        level = tint_level(float(obj.get("procgen_maps_tint", 0.5)))
        kind = ("brick" if index in city_mat.BRICK_FACADES else
                "concrete" if index in city_mat.CONCRETE_FACADES else "plaster")
        return library.material(f"{MATERIAL_PREFIX}Facade_{index:02d}_{level}",
                                tinted(city_mat._FACADE_COLORS[index], level), 0.8, kind)
    if material.name == city_mat.ROOF_MATERIAL_NAME:
        index = int(obj.get("procgen_maps_roof_index", 0)) % len(city_mat._ROOF_COLORS)
        return library.material(f"{MATERIAL_PREFIX}Roof_{index}", city_mat._ROOF_COLORS[index], 0.85,
                                "roof_tiles" if index else "gravel")
    if material.name == city_mat.WINDOW_MATERIAL_NAME:
        return library.material(f"{MATERIAL_PREFIX}Window", material.diffuse_color, 0.08)
    color, roughness, set_name, emission, metallic = _describe(material)
    if material.name == terrain_mat.TERRAIN_MATERIAL_NAME:
        color, set_name = [(a + b) / 2.0 for a, b in zip(terrain_mat.GRASS_DARK, terrain_mat.GRASS_LIGHT)], "grass"
    return library.material(MATERIAL_PREFIX + short.replace("Prop_", ""), color, roughness, set_name, emission, metallic)


def _add_uvs(mesh, scales, slopes):
    """A UV layer in tile units: every face scaled by its own material's tile size."""
    import numpy as np

    loops, faces, count = len(mesh.loops), len(mesh.polygons), len(mesh.vertices)
    if loops == 0:
        return
    points = np.empty(count * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", points)
    corner = np.empty(loops, dtype=np.int32)
    mesh.loops.foreach_get("vertex_index", corner)
    normals = np.empty(faces * 3, dtype=np.float32)
    mesh.polygons.foreach_get("normal", normals)
    sizes, slots = np.empty(faces, dtype=np.int32), np.empty(faces, dtype=np.int32)
    mesh.polygons.foreach_get("loop_total", sizes)
    mesh.polygons.foreach_get("material_index", slots)
    slots = np.minimum(slots, len(scales) - 1)
    face = np.repeat(np.arange(faces), sizes)
    uv = tile_coordinates(points.reshape(-1, 3)[corner], normals.reshape(-1, 3)[face], np.array(slopes)[slots][face])
    uv *= np.array(scales, dtype=np.float64)[slots][face][:, None]
    layer = mesh.uv_layers.new(name=UV_NAME)
    layer.data.foreach_set("uv", uv.astype(np.float32).ravel())


def install(surgery, objects) -> int:
    """Swap the materials of every object in `objects` (meshes, sign texts). Returns the
    number of export materials made."""
    from ..materials import city_mat

    library = _Library(surgery)
    prepared = {}      # original mesh name -> mesh with export UVs
    for obj in objects:
        if not any(slot.material for slot in obj.material_slots):
            continue
        swapped = [_replacement(library, slot.material, obj) if slot.material else None for slot in obj.material_slots]
        textured = {}
        for slot, new in zip(obj.material_slots, swapped):
            image = next((n for n in new.node_tree.nodes if n.bl_idname == "ShaderNodeTexImage"), None) if new else None
            if image is not None:
                set_name = next(k for k, v in library.images.items() if image.image in v[:4])
                textured[slot.slot_index] = 1.0 / library.images[set_name][4]
        original = obj.data
        if textured and obj.type == 'MESH':
            # UVs go on a copy: it also drops the road shader's own helper UV
            # maps, which would otherwise take the engine's first UV channel.
            mesh = prepared.get(original.name)
            if mesh is None:
                mesh = original.copy()
                while mesh.uv_layers:
                    mesh.uv_layers.remove(mesh.uv_layers[0])
                scales = [textured.get(i, 1.0) for i in range(len(swapped))]
                slopes = [slot.material is not None and slot.material.name in
                          (city_mat.CITY_MATERIAL_NAME, city_mat.ROOF_MATERIAL_NAME) for slot in obj.material_slots]
                _add_uvs(mesh, scales, slopes)
                prepared[original.name] = mesh
                surgery.created_meshes.append(mesh)
            surgery.mesh_swaps.append((obj, original))
            obj.data = mesh
        for slot, new in zip(obj.material_slots, swapped):
            surgery.slot_links.append((obj, slot.slot_index, slot.link))
            slot.link = 'OBJECT'
            slot.material = new
    return len(library.materials)
