"""The ground as it looks in the finished scene.

`terrain.sample_world_height` is the smooth height field everything is
planned on. The visible ground differs from it: building pads are
flattened into the terrain mesh, street corridors are sunk, and sidewalks
and plazas lie on top. Whatever stands in a yard or on a sidewalk has to
be placed - and checked (validation.py) - against this surface.
"""
import numpy as np

SEAT_TOLERANCE = 0.10      # meters a planned prop may hover before it is moved
_SINK = 0.2                # meters it may stand below the surface: a tree's roots under the pavement
_STRICT = ("greenery", "street")
_HEDGE_REACH = 0.85        # meters from a hedge's middle to where its ends are probed


def grid_heights(z, world_size, x, y):
    """Bilinear height of a square (res, res) grid of heights, rows along Y, centred on the origin."""
    res = z.shape[0]
    scale = (res - 1) / world_size
    fx = np.clip((np.asarray(x, dtype=np.float64) + world_size / 2.0) * scale, 0.0, res - 1.0)
    fy = np.clip((np.asarray(y, dtype=np.float64) + world_size / 2.0) * scale, 0.0, res - 1.0)
    col, row = np.minimum(fx.astype(int), res - 2), np.minimum(fy.astype(int), res - 2)
    tx, ty = fx - col, fy - row
    low = z[row, col] * (1.0 - tx) + z[row, col + 1] * tx
    high = z[row + 1, col] * (1.0 - tx) + z[row + 1, col + 1] * tx
    return low * (1.0 - ty) + high * ty


def seated_height(category, planned, surface):
    """The height a prop should stand at. Greenery and street furniture
    always touch the ground; everything else (trees with their roots a
    little under the pavement, cars) keeps its planned height unless it
    visibly hovers or a building's raised yard would bury it."""
    if category in _STRICT or planned > surface + SEAT_TOLERANCE:
        return surface
    return max(planned, surface - _SINK)


class VisibleGround:
    """Height of the topmost walkable surface: terrain mesh, streets, plazas."""

    def __init__(self, terrain_obj, terrain_params, covers=()):
        res = terrain_params.resolution
        coords = np.empty(len(terrain_obj.data.vertices) * 3, dtype=np.float32)
        terrain_obj.data.vertices.foreach_get("co", coords)
        self.z = coords.reshape(res, res, 3)[:, :, 2].astype(np.float64)
        self.world_size = terrain_params.world_size
        self.covers = _bvh(covers)

    @classmethod
    def of_scene(cls, terrain_params):
        """None if there is no terrain, or one that belongs to other settings."""
        import bpy

        from . import terrain as terrain_gen

        terrain_obj = bpy.data.objects.get(terrain_gen.TERRAIN_OBJECT_NAME)
        if terrain_params is None or terrain_obj is None:
            return None
        if len(terrain_obj.data.vertices) != terrain_params.resolution ** 2:
            return None
        covers = [obj for obj in bpy.data.objects if obj.type == 'MESH' and
                  (obj.get("procgen_maps_street_class") is not None or obj.get("procgen_maps_parks") is not None)]
        return cls(terrain_obj, terrain_params, covers)

    def heights(self, x, y):
        from mathutils import Vector

        z = grid_heights(self.z, self.world_size, x, y)
        if self.covers is None:
            return z
        top, down = float(self.z.max()) + 100.0, Vector((0.0, 0.0, -1.0))
        for index, (px, py) in enumerate(zip(np.asarray(x).tolist(), np.asarray(y).tolist())):
            hit = self.covers.ray_cast(Vector((px, py, top)), down)[0]
            if hit is not None and hit.z > z[index]:
                z[index] = hit.z
        return z


def _bvh(objects):
    from mathutils.bvhtree import BVHTree

    verts, faces, offset = [], [], 0
    for obj in objects:
        mesh = obj.data
        coords = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
        mesh.vertices.foreach_get("co", coords)
        coords = coords.reshape(-1, 3) + np.array(obj.location, dtype=np.float32)
        verts.extend(coords.tolist())
        faces.extend(tuple(v + offset for v in poly.vertices) for poly in mesh.polygons)
        offset += len(coords)
    return BVHTree.FromPolygons(verts, faces) if faces else None


def seat_props(placements, ground):
    """Move planned props onto the visible ground. Returns how many moved."""
    from ..assets import library

    if ground is None or not placements:
        return 0
    x, y, planned = np.array([p.location for p in placements], dtype=np.float64).T
    surface = ground.heights(x, y)
    hedges = [i for i, p in enumerate(placements) if p.asset_id == "hedge"]
    if hedges:
        # A hedge is two meters long: on a slope its lower end decides.
        angle = np.array([placements[i].rotation_z for i in hedges])
        dx, dy = np.cos(angle) * _HEDGE_REACH, np.sin(angle) * _HEDGE_REACH
        ends = np.minimum(ground.heights(x[hedges] + dx, y[hedges] + dy), ground.heights(x[hedges] - dx, y[hedges] - dy))
        surface[hedges] = np.clip(ends, surface[hedges] - 0.2, surface[hedges])
    moved = 0
    for placement, px, py, z, top in zip(placements, x.tolist(), y.tolist(), planned.tolist(), surface.tolist()):
        seated = seated_height(library.get_asset(placement.asset_id).category, z, top)
        if seated != z:
            placement.location = (px, py, seated)
            moved += 1
    return moved
