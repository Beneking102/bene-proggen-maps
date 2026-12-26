"""The daytime sun as a real light.

The sky texture can contain the sun as a tiny, extremely bright disc.
Cycles samples it, but EEVEE's world lighting misses it completely, so
the viewport and every EEVEE render had no sunlight and no sun shadows.
The sun is therefore a Sun light of exactly the disc's strength and
color (measured in Cycles, see `irradiance`), and the disc itself stays
visible to the camera only (materials/world_mat.py). Both engines now show
the same light, and volumetric light gets something to scatter.
"""
import math

SUN_NAME = "ProcgenMaps_Sun"
SUN_ANGLE = 0.00951      # radians, the sky texture's default disc

# (elevation in radians, RGB irradiance in W/m2 on a surface facing the
# sun) of the sky texture's disc with world_mat.py's air and dust settings.
_IRRADIANCE = (
    (0.00, (0.56, 0.05, 0.0)), (0.03, (15.83, 4.14, 0.0)), (0.06, (39.22, 15.54, 1.49)),
    (0.12, (76.04, 43.12, 13.28)), (0.20, (105.01, 71.40, 33.78)), (0.30, (124.65, 93.35, 54.70)),
    (0.45, (139.94, 111.82, 75.46)), (0.60, (148.12, 122.16, 88.32)), (0.80, (154.30, 130.18, 98.88)),
    (1.05, (158.38, 135.58, 106.29)), (1.30, (160.38, 138.24, 110.02)), (1.5708, (161.02, 139.11, 111.27)),
)


def irradiance(elevation: float):
    """Sunlight (r, g, b) at `elevation` radians above the horizon; black below it."""
    if elevation <= 0.0:
        return 0.0, 0.0, 0.0
    elevation = min(elevation, math.pi - elevation) if elevation > math.pi / 2.0 else elevation
    for (low, a), (high, b) in zip(_IRRADIANCE, _IRRADIANCE[1:]):
        if elevation <= high:
            t = (elevation - low) / (high - low)
            return tuple(x + (y - x) * t for x, y in zip(a, b))
    return _IRRADIANCE[-1][1]


def direction(elevation: float, rotation: float):
    """Unit vector toward the sun, in the sky texture's convention
    (rotation 0 = +Y, increasing clockwise seen from above)."""
    return (math.sin(rotation) * math.cos(elevation), math.cos(rotation) * math.cos(elevation), math.sin(elevation))


def update(elevation: float, rotation: float, strength: float, enabled: bool = True):
    """Create or retune the sun light; `strength` is the world's own."""
    import bpy
    import mathutils

    from . import stage

    obj = bpy.data.objects.get(SUN_NAME)
    if obj is None:
        obj = bpy.data.objects.new(SUN_NAME, bpy.data.lights.new(SUN_NAME, 'SUN'))
        obj.location = (0.0, 0.0, 120.0)
        stage.get_or_create_collection().objects.link(obj)
    light = irradiance(elevation)
    peak = max(light)
    lit = enabled and peak > 0.0
    obj.rotation_euler = mathutils.Vector(direction(elevation, rotation)).to_track_quat('Z', 'Y').to_euler()
    obj.hide_viewport = obj.hide_render = not lit
    obj.data.angle = SUN_ANGLE
    if hasattr(obj.data, "shadow_maximum_resolution"):
        obj.data.shadow_maximum_resolution = 0.02      # meters per shadow texel (EEVEE); finer only costs memory
    obj.data.energy = peak * strength if lit else 0.0
    if lit:
        obj.data.color = tuple(c / peak for c in light)
    return obj
