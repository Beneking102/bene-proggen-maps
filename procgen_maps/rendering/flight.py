"""Camera flights through the map: the path (pure Python) and the keyframes.

ORBIT circles the city once, FLYOVER comes in from the edge of the map over
the roofs and leaves on the other side, DRIVE follows one of the moving cars
through the streets.
"""
import math
from typing import List, Tuple

CAMERA_NAME = "ProcgenMaps_FlightCamera"
KEYS_PER_SECOND = 2.0
Key = Tuple[float, Tuple[float, float, float], Tuple[float, float, float]]      # seconds, eye, target


def _ease(t: float) -> float:
    return t * t * (3.0 - 2.0 * t)


def orbit(center, radius: float, height: float, seconds: float) -> List[Key]:
    """Once around, closed: the last key equals the first."""
    count = max(12, round(seconds * KEYS_PER_SECOND))
    keys = []
    for k in range(count + 1):
        angle = math.tau * k / count - 1.1
        eye = (center[0] + radius * math.cos(angle), center[1] + radius * math.sin(angle), center[2] + height)
        keys.append((seconds * k / count, eye, (center[0], center[1], center[2] + height * 0.08)))
    return keys


def flyover(center, radius: float, ceiling, seconds: float, heading: float = 0.9, clearance: float = 9.0) -> List[Key]:
    """Straight across with a gentle swing, low over the roofs in the middle.
    `ceiling(x, y)`: the highest point near (x, y); the camera stays `clearance` above it."""
    count = max(8, round(seconds * KEYS_PER_SECOND))
    along, across = (math.cos(heading), math.sin(heading)), (-math.sin(heading), math.cos(heading))

    def spot(t):
        s, d = radius * (2.3 * t - 1.25), radius * 0.16 * math.sin(math.tau * t)
        return center[0] + along[0] * s + across[0] * d, center[1] + along[1] * s + across[1] * d

    floors = [max(ceiling(*spot(k / count)) + clearance, center[2] + clearance) for k in range(count + 1)]
    high = center[2] + radius * 0.42
    levels = []
    for k in range(count + 1):
        t = k / count
        dive = _ease(min(1.0, t / 0.45)) * _ease(min(1.0, (1.0 - t) / 0.35))
        levels.append(max(high + (min(floors) - high) * dive, floors[k]))
    for _round in range(6):                       # no sudden climbs: raise the neighbours of a peak instead
        levels = [max(levels[k], sum(levels[max(0, k - 1):k + 2]) / len(levels[max(0, k - 1):k + 2])) for k in range(count + 1)]
    keys = []
    for k in range(count + 1):
        x, y = spot(k / count)
        ahead = spot(min(1.12, k / count + 0.10))
        keys.append((seconds * k / count, (x, y, levels[k]), (*ahead, levels[k] - radius * 0.055 - (levels[k] - center[2]) * 0.22)))
    return keys


def chase(path, seconds: float, behind: float = 1.15, above: float = 2.7) -> List[Key]:
    """Follow a car: `path(t)` gives its (x, y, z) at any time; the camera is `behind` seconds late."""
    count = max(8, round(seconds * KEYS_PER_SECOND * 3.0))
    keys = []
    for k in range(count + 1):
        now = seconds * k / count
        around = [path(now - behind + shift) for shift in (-0.35, 0.0, 0.35)]
        eye = [sum(p[i] for p in around) / 3.0 for i in range(3)]
        look = path(now + 0.1)
        keys.append((now, (eye[0], eye[1], eye[2] + above), (look[0], look[1], look[2] + 1.0)))
    return keys


# --- Blender ------------------------------------------------------------------------------------

def _city_shape():
    """(center, radius, ceiling function) from the building objects."""
    import bpy
    import numpy as np

    rows = [(obj.location.x, obj.location.y, obj.location.z, obj.location.z + max(list(obj["procgen_maps_boxes"])[5::6]))
            for obj in bpy.data.objects if obj.get("procgen_maps_boxes") is not None]
    if not rows:
        return None
    data = np.array(rows)
    reach = np.sort(np.hypot(data[:, 0], data[:, 1]))[int(len(data) * 0.85)]

    def ceiling(x, y):
        near = np.hypot(data[:, 0] - x, data[:, 1] - y) < 34.0
        return float(data[near, 3].max()) if near.any() else float(np.median(data[:, 2]))

    return (0.0, 0.0, float(np.median(data[:, 2]))), float(max(reach, 60.0)), ceiling


def _car_path(fps):
    """`path(seconds)` of the car with the longest round, or None without traffic."""
    import bpy

    from ..utils.animation import curves_of

    best = None
    for obj in bpy.data.objects:
        if obj.get("procgen_maps_traffic") is None or obj.get("procgen_maps_traffic").endswith("bus"):
            continue
        curves = {(c.data_path, c.array_index): c for c in curves_of(obj)}
        line = [curves.get(("location", i)) for i in range(3)]
        if None in line:
            continue
        length = line[0].keyframe_points[-1].co.x
        if best is None or length > best[0]:
            best = (length, line)
    if best is None:
        return None
    return lambda seconds: tuple(curve.evaluate(1.0 + seconds * fps) for curve in best[1])


def create(scene, kind: str, seconds: float):
    """Build the flight camera, make it the scene camera and set the frame range. Returns it, or None if there is nothing to fly over."""
    import bpy
    import mathutils

    from ..utils.animation import write_curves

    fps = scene.render.fps / scene.render.fps_base
    shape = _city_shape()
    if shape is None:
        return None
    center, radius, ceiling = shape
    path = _car_path(fps) if kind == "DRIVE" else None
    if path is not None:
        keys, lens = chase(path, seconds), 24.0
    elif kind == "ORBIT":
        keys, lens = orbit(center, radius * 1.55, max(radius * 0.62, ceiling(0.0, 0.0) - center[2] + 25.0), seconds), 32.0
    else:
        keys, lens = flyover(center, radius, ceiling, seconds), 26.0
    camera = bpy.data.objects.get(CAMERA_NAME)
    if camera is None:
        camera = bpy.data.objects.new(CAMERA_NAME, bpy.data.cameras.new(CAMERA_NAME))
        scene.collection.objects.link(camera)
    camera.data.lens, camera.data.clip_end = lens, 20000.0
    camera.rotation_mode = 'XYZ'
    rows, before = [], None
    for _time, eye, target in keys:
        turn = (mathutils.Vector(target) - mathutils.Vector(eye)).to_track_quat('-Z', 'Y')
        euler = turn.to_euler('XYZ', before) if before is not None else turn.to_euler('XYZ')
        before = euler
        rows.append((*eye, *euler))
    frames = [1.0 + time * fps for time, _eye, _target in keys]
    columns = list(zip(*rows))
    write_curves(camera, [(("location", "rotation_euler")[i // 3], i % 3, columns[i]) for i in range(6)], frames, smooth=True)
    camera.location, camera.rotation_euler = rows[0][:3], rows[0][3:]
    scene.camera = camera
    scene.frame_start, scene.frame_end = 1, max(2, round(seconds * fps) - (1 if kind == "ORBIT" else 0))
    scene.frame_set(1)
    return camera


def configure_video(scene, filepath: str, resolution=(1920, 1080), samples: int = 32):
    """EEVEE to an MP4 file."""
    scene.render.engine = next(name for name in ('BLENDER_EEVEE', 'BLENDER_EEVEE_NEXT') if _engine_exists(scene, name))
    scene.eevee.taa_render_samples = samples
    scene.render.resolution_x, scene.render.resolution_y = (side - side % 2 for side in resolution)
    scene.render.resolution_percentage = 100
    scene.render.filepath = filepath
    image = scene.render.image_settings
    if hasattr(image, "media_type"):              # Blender 5
        image.media_type = 'VIDEO'
    image.file_format = 'FFMPEG'
    video = scene.render.ffmpeg
    video.format, video.codec, video.constant_rate_factor, video.ffmpeg_preset = 'MPEG4', 'H264', 'HIGH', 'GOOD'


def _engine_exists(scene, name):
    try:
        scene.render.engine = name
        return True
    except TypeError:
        return False
