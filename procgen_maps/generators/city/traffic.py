"""Moving traffic: cars that drive round and round without ever meeting.

Neighbouring blocks are joined into groups, and every group gets a loop
around it: the lane next to the group, driven with the group on the right.
A lane borders on exactly one block, so it belongs to exactly one loop, and
a loop only ever turns along its own group. No two loops cross, at any
junction, at any time. On one loop all vehicles follow the same speed
profile a fixed time apart, slower in the bends, so they never close up on
each other either.

`plan_traffic` is pure Python. `build_traffic` makes one object per vehicle
with ordinary location / rotation keyframes that repeat forever, which any
exporter understands.
"""
import math
import random
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Dict, List, Tuple

import numpy as np

from ...assets.vehicles import size_of
from ...utils import polygon as poly
from ...utils.animation import write_curves
from ...utils.polygon import Point
from .layout import street_width

TRAFFIC_PREFIX = "ProcgenMaps_Traffic"
FRAMES_PER_SECOND = 24.0
_GROUP_SIZES = (1, 2, 2, 3, 3, 4, 5)
_TOP_SPEED = {"local": 8.5, "arterial": 13.0}       # m/s
_TURN_SPEED = 4.2
_ACCELERATION = 2.2
_CORNER_CUT = 4.0                                   # meters before and after a corner that become the bend
_TIGHTEST_CUT = 1.8                                 # ... and at least so much of it, however narrow the street
_CAR_HALF_WIDTH = 1.0
_STEP = 1.5                                         # meters between two points of a lane
_HEADWAY = (3.0, 8.0)                               # seconds between two vehicles, dense ... sparse traffic
_KEY_STEP = 9.0                                     # at least one keyframe per so many meters
_SMALLER = {"bus": "estate", "van": "estate", "estate": "sedan", "sedan": "compact", "compact": ""}
_CHECKED_SECONDS, _CHECK_STEP, _SPARE = 240.0, 0.2, 0.08
_FARTHEST_TOUCH = 8.5                               # meters between the middles of a bus and an estate that touch
PARKING_CLEARANCE = 1.95                            # meters from the lane's middle to that of a parked car


@dataclass
class TrafficLoop:
    """One closed lane and what drives on it."""
    points: List[Point]                 # closed: the last one is followed by the first one again
    times: List[float]                  # seconds at which a car that starts at points[0] reaches each point
    period: float                       # seconds per lap
    vehicles: List[Tuple[str, float]]   # (asset id, seconds it is ahead of the start)

    @property
    def length(self) -> float:
        """Meters per lap."""
        return poly.path_length(self.points + self.points[:1])

    def at(self, seconds: float) -> Tuple[float, float, float]:
        """(x, y, heading) of a car `seconds` after it passed the start."""
        seconds %= self.period
        index = max(i for i, t in enumerate(self.times) if t <= seconds)
        (ax, ay), (bx, by) = self.points[index], self.points[(index + 1) % len(self.points)]
        begin, end = self.times[index], self.times[index + 1] if index + 1 < len(self.times) else self.period
        t = (seconds - begin) / max(end - begin, 1e-9)
        return ax + (bx - ax) * t, ay + (by - ay) * t, math.atan2(by - ay, bx - ax)


def plan_traffic(layout, preset, seed=None, density: float = 1.0) -> List[TrafficLoop]:
    """The loops of a city with their vehicles. `density` 0 ... 1."""
    if density <= 0.0 or not layout.faces:
        return []
    rng = random.Random(f"procgen_maps:traffic:{preset.seed if seed is None else seed}")
    loops = []
    for group in _groups(layout.faces, rng):
        outline = _outline([layout.faces[i] for i in group])
        lane = _lane(outline, preset) if outline else []
        if not lane:
            continue
        points, limits = lane
        times, period = _drive(points, limits)
        headway = _HEADWAY[1] + (_HEADWAY[0] - _HEADWAY[1]) * density
        count = int(period / headway)
        if count < 1:
            continue
        start = rng.uniform(0.0, period)
        main_street = sum(cls == "arterial" for _p, cls in outline) * 2 >= len(outline)
        vehicles = []
        for k in range(count):
            if k and rng.random() > 0.35 + 0.55 * density:
                continue                                       # gaps: traffic is never evenly spaced
            kind = "bus" if main_street and rng.random() < 0.10 else rng.choice(
                ("sedan", "compact", "estate", "sedan", "compact", "estate", "van"))
            vehicles.append((f"traffic_{kind}", (start + period * k / count) % period))
        loops.append(TrafficLoop(points, times, period, vehicles))
    _keep_apart(loops)
    return loops


def _edge_key(p):
    return round(p[0], 2), round(p[1], 2)


def _groups(faces, rng) -> List[List[int]]:
    """All blocks in connected groups of one to five."""
    owner, neighbours = {}, defaultdict(list)
    for index, face in faces.items():
        corners = [_edge_key(p) for p, _cls in face]
        for a, b in zip(corners, corners[1:] + corners[:1]):
            owner[(a, b)] = index
    for (a, b), index in owner.items():
        other = owner.get((b, a))
        if other is not None and other not in neighbours[index]:
            neighbours[index].append(other)
    free, groups = set(faces), []
    for index in sorted(faces):
        if index not in free:
            continue
        size, group = rng.choice(_GROUP_SIZES), [index]
        free.discard(index)
        while len(group) < size:
            candidates = sorted({n for g in group for n in neighbours[g] if n in free})
            if not candidates:
                break
            group.append(rng.choice(candidates))
            free.discard(group[-1])
        groups.append(group)
    return groups


def _outline(faces) -> List[Tuple[Point, str]]:
    """The outer boundary of a few joined faces, counter-clockwise; [] if it touches itself."""
    edges = {}
    for face in faces:
        for (a, cls), (b, _next) in zip(face, face[1:] + face[:1]):
            edges[(_edge_key(a), _edge_key(b))] = (a, cls)
    follow = {}
    for (a, b), (point, cls) in edges.items():
        if (b, a) in edges:
            continue
        if a in follow:
            return []
        follow[a] = (b, point, cls)
    loops = []
    while follow:
        start = node = min(follow)
        loop = []
        while node in follow:
            node, point, cls = follow.pop(node)
            loop.append((point, cls))
        if node != start:
            return []
        loops.append(loop)
    return max(loops, key=lambda loop: poly.area([p for p, _cls in loop]), default=[])


def _keep_apart(loops) -> None:
    """Swap vehicles that would touch an oncoming one in a tight bend for smaller ones, or leave them out.

    Two loops never cross, but where both turn at one junction the fronts of
    long vehicles swing out. Checked for the first minutes; the laps differ,
    so there is no moment after which everything repeats."""
    clock = np.arange(0.0, _CHECKED_SECONDS, _CHECK_STEP)
    cars, spots, turns = [], [], []                            # cars: (loop index, vehicle index)
    for index, loop in enumerate(loops):
        points = np.array(loop.points + loop.points[:1])
        times = np.array(loop.times + [loop.period])
        ahead = np.diff(points, axis=0)
        ahead /= np.linalg.norm(ahead, axis=1)[:, None]
        for number, (_kind, start) in enumerate(loop.vehicles):
            now = (clock + start) % loop.period
            cars.append((index, number))
            spots.append(np.stack([np.interp(now, times, points[:, 0]), np.interp(now, times, points[:, 1])], axis=1))
            turns.append(ahead[np.searchsorted(times, now, side="right") - 1])
    if not cars:
        return
    spots, turns, loop_of = np.array(spots, dtype=np.float32), np.array(turns, dtype=np.float32), np.array([index for index, _n in cars])
    east = spots[:, :, 0].copy()
    bounds = [poly.bounds(loop.points) for loop in loops]
    meetings = []                                              # (car, other car, moment) closer than any two could touch
    for i, (ax0, ay0, ax1, ay1) in enumerate(bounds):
        for j in range(i + 1, len(bounds)):
            bx0, by0, bx1, by1 = bounds[j]
            if max(ax0, bx0) - min(ax1, bx1) > _FARTHEST_TOUCH or max(ay0, by0) - min(ay1, by1) > _FARTHEST_TOUCH:
                continue
            here, there = np.flatnonzero(loop_of == i), np.flatnonzero(loop_of == j)
            if len(here) and len(there):
                pair, moment = np.divmod(np.flatnonzero(np.abs(east[here][:, None] - east[there][None]) < _FARTHEST_TOUCH), len(clock))
                a, b = here[pair // len(there)], there[pair % len(there)]
                close = np.abs(spots[a, moment, 1] - spots[b, moment, 1]) < _FARTHEST_TOUCH
                meetings.append(np.stack([a[close], b[close], moment[close]]))
    if not meetings:
        return
    first, second, moment = np.concatenate(meetings, axis=1)
    away, u, v = spots[second, moment] - spots[first, moment], turns[first, moment], turns[second, moment]
    cosine, sine = np.abs((u * v).sum(axis=1)), np.abs(u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0])
    kinds = [loops[index].vehicles[number][0].removeprefix("traffic_") for index, number in cars]
    for _round in range(8):
        half = np.array([(size_of(kind)[0] / 2.0, size_of(kind)[1] / 2.0) if kind else (-99.0, -99.0) for kind in kinds])
        apart = np.zeros(len(first), dtype=bool)               # the separating axes of two rectangles
        for axis, own, theirs in ((u, half[first], half[second]), (v, half[second], half[first])):
            along, across = np.abs((away * axis).sum(axis=1)), np.abs(away[:, 0] * axis[:, 1] - away[:, 1] * axis[:, 0])
            apart |= along > own[:, 0] + theirs[:, 0] * cosine + theirs[:, 1] * sine + _SPARE
            apart |= across > own[:, 1] + theirs[:, 0] * sine + theirs[:, 1] * cosine + _SPARE
        touching = sorted(set(zip(first[~apart].tolist(), second[~apart].tolist())))
        if not touching:
            break
        changed = set()
        for pair in touching:
            if not changed.intersection(pair):
                longer = max(pair, key=lambda car: size_of(kinds[car])[0])
                kinds[longer] = _SMALLER[kinds[longer]]
                changed.add(longer)
    for index, loop in enumerate(loops):
        loop.vehicles = [(f"traffic_{kind}", loop.vehicles[number][1]) for (of, number), kind in zip(cars, kinds) if of == index and kind]


def _nearest_piece(points, outline):
    """For the middle of every piece of the closed line `points`: the index of the nearest side of `outline`."""
    points, start = np.array(points), np.array(outline)
    middle = ((points + np.roll(points, -1, axis=0)) / 2.0)[:, None]
    along = np.roll(start, -1, axis=0) - start
    share = np.clip(((middle - start) * along).sum(axis=2) / np.maximum((along * along).sum(axis=1), 1e-12), 0.0, 1.0)
    away = middle - start - along * share[..., None]
    return (away * away).sum(axis=2).argmin(axis=1).tolist()


def _lane(outline, preset):
    """(points, speed limit per point) of the lane around the outline, driven clockwise."""
    offsets = [street_width(preset, cls) * (0.375 if cls == "arterial" else 0.25) for _p, cls in outline]
    corners = poly.inset([p for p, _cls in outline], offsets)
    if len(corners) < 3:
        return []
    corners = corners[::-1]                                    # clockwise: the group is on the right
    beside = [street_width(preset, cls) / 2.0 - offset for (_p, cls), offset in zip(outline, offsets)]
    apart = np.array(corners)[:, None] - np.array([p for p, _cls in outline])
    rooms = [(min(beside[k], beside[k - 1]), min(offsets[k], offsets[k - 1]))        # per corner: lane to curb, lane to middle
             for k in (apart * apart).sum(axis=2).argmin(axis=1)]
    count, points, turning = len(corners), [], []
    for i, corner in enumerate(corners):
        before, after = corners[i - 1], corners[(i + 1) % count]
        a, b = math.dist(before, corner), math.dist(corner, after)
        turn = math.remainder(math.atan2(after[1] - corner[1], after[0] - corner[0])
                              - math.atan2(corner[1] - before[1], corner[0] - before[0]), math.tau)
        # Keep the wheels off the curb, or in a bend to the left on this side of the street.
        room, turn = rooms[i][turn > 0.0], abs(turn)
        lean = max(math.cos(turn / 2.0), 0.3)
        cut = min(_CORNER_CUT * min(1.0, turn / 1.2), 0.45 * a, 0.45 * b,
                  max(_TIGHTEST_CUT, 2.0 * (room / lean - _CAR_HALF_WIDTH) / lean))
        first = tuple(c + (p - c) * cut / a for c, p in zip(corner, before))
        last = tuple(c + (p - c) * cut / b for c, p in zip(corner, after))
        steps = max(1, round(turn / 0.22))
        for k in range(steps + 1):
            t = k / steps
            points.append(tuple((1 - t) ** 2 * p + 2 * t * (1 - t) * c + t * t * q for p, c, q in zip(first, corner, last)))
            turning.append(turn > 0.5)
    fine, limits = [], []
    nearest = _nearest_piece(points, [p for p, _cls in outline])
    for i, a in enumerate(points):
        b = points[(i + 1) % len(points)]
        length = math.dist(a, b)
        pieces = max(1, round(length / _STEP))
        if length < 0.05:
            continue
        cls = outline[nearest[i]][1]
        slow = turning[i] and turning[(i + 1) % len(points)] and length < 2.5
        for k in range(pieces):
            fine.append((a[0] + (b[0] - a[0]) * k / pieces, a[1] + (b[1] - a[1]) * k / pieces))
            limits.append(_TURN_SPEED if slow else _TOP_SPEED[cls])
    return (fine, limits) if len(fine) >= 8 else []


def _drive(points, limits) -> Tuple[List[float], float]:
    """Arrival time at each point and the time of a lap, braking before bends and speeding up after them."""
    count = len(points)
    gaps = [math.dist(points[i], points[(i + 1) % count]) for i in range(count)]
    speed = list(limits)
    for _round in range(2):                                    # twice around, so the start sees the end
        for i in range(count):
            speed[i] = min(speed[i], math.sqrt(speed[i - 1] ** 2 + 2.0 * _ACCELERATION * gaps[i - 1]))
        for i in reversed(range(count)):
            speed[i] = min(speed[i], math.sqrt(speed[(i + 1) % count] ** 2 + 2.0 * _ACCELERATION * gaps[i]))
    times, now = [], 0.0
    for i in range(count):
        times.append(now)
        now += gaps[i] * 2.0 / (speed[i] + speed[(i + 1) % count])
    return times, now


def lane_index(loops) -> Dict[Tuple[int, int], List[Point]]:
    """The lanes' points in 4 m cells, for `blocks_lane`."""
    cells = defaultdict(list)
    for loop in loops:
        for x, y in loop.points if loop.vehicles else ():
            cells[(math.floor(x / 4.0), math.floor(y / 4.0))].append((x, y))
    return cells


def blocks_lane(cells, x: float, y: float) -> bool:
    """Whether a car parked with its middle at (x, y) would stand in a lane that is driven on."""
    i, j = math.floor(x / 4.0), math.floor(y / 4.0)
    return any(math.dist((x, y), p) < PARKING_CLEARANCE for di in (-1, 0, 1) for dj in (-1, 0, 1) for p in cells.get((i + di, j + dj), ()))


# --- Blender --------------------------------------------------------------------------------

def _keys(loop: TrafficLoop):
    """Indices of the points that need a keyframe: every bend, and one now and then on straights."""
    count, keys, last = len(loop.points), [0], 0
    headings = [math.atan2(loop.points[(i + 1) % count][1] - y, loop.points[(i + 1) % count][0] - x) for i, (x, y) in enumerate(loop.points)]
    travelled = 0.0
    for i in range(1, count):
        travelled += math.dist(loop.points[i], loop.points[i - 1])
        if travelled > _KEY_STEP or abs(math.remainder(headings[i] - headings[last], math.tau)) > 0.05:
            keys.append(i)
            last, travelled = i, 0.0
    return keys


def build_traffic(loops: List[TrafficLoop], terrain_params=None, collection=None, fps: float = FRAMES_PER_SECOND):
    """One animated object per vehicle; all vehicles of a kind share a mesh."""
    import bpy
    import numpy as np

    from .. import terrain as terrain_gen
    from ...assets import factory
    from .streets import ROAD_LIFT

    objects = []
    for loop in loops:
        if not loop.vehicles:
            continue
        keys = _keys(loop)
        spots = np.array([loop.points[i] for i in keys])
        # Pitch from the road half a wheelbase ahead and behind.
        following = np.array([loop.points[(i + 1) % len(loop.points)] for i in keys])
        ahead = following - spots
        ahead /= np.linalg.norm(ahead, axis=1, keepdims=True)
        headings = np.unwrap(np.arctan2(ahead[:, 1], ahead[:, 0]))
        if terrain_params is None:
            heights = slopes = np.zeros(len(keys))
        else:
            front, back = (terrain_gen.sample_world_height(*(spots + ahead * d).T, terrain_params) for d in (1.4, -1.4))
            heights, slopes = (front + back) / 2.0, np.arctan2(front - back, 2.8)
        times = np.array([loop.times[i] for i in keys])
        channels = np.stack([spots[:, 0], spots[:, 1], heights + ROAD_LIFT, -slopes, headings])
        for number, (asset_id, offset) in enumerate(loop.vehicles):
            obj = bpy.data.objects.new(f"{TRAFFIC_PREFIX}_{len(objects):03d}", factory.get_or_build_mesh(asset_id, "high"))
            obj["procgen_maps_traffic"] = asset_id
            _animate(obj, channels, times, loop.period, offset, fps)
            if collection is not None:
                collection.objects.link(obj)
            objects.append(obj)
    return objects


@contextmanager
def without_beams():
    """The vehicles without the light their headlights throw on the road: exporters would turn it into a solid plate."""
    import bpy

    from ...assets import factory

    known = set(bpy.data.meshes)
    swapped = [(obj, obj.data) for obj in bpy.data.objects if obj.get("procgen_maps_traffic") is not None]
    for obj, _mesh in swapped:
        obj.data = factory.get_or_build_mesh(obj["procgen_maps_traffic"], "medium")
    try:
        yield
    finally:
        for obj, mesh in swapped:
            obj.data = mesh
        bpy.data.batch_remove([mesh for mesh in set(bpy.data.meshes) - known if mesh.users == 0])


def _animate(obj, channels, times, period, offset, fps):
    """Keyframes for one lap that starts `offset` seconds into the loop, repeated forever."""
    import numpy as np

    # Two laps in a row, cut out from `offset` to `offset` + one lap.
    turn = math.tau * round((channels[4, -1] - channels[4, 0]) / math.tau)
    once = np.zeros((5, 1))
    once[4] = turn
    lap = np.concatenate([times, times + period, [2.0 * period]])
    states = np.hstack([channels, channels + once, channels[:, :1] + 2.0 * once])
    inside = (lap > offset + 1e-6) & (lap < offset + period - 1e-6)
    begin = np.array([np.interp(offset, lap, row) for row in states])
    rows = np.hstack([begin[:, None], states[:, inside], begin[:, None] + once])
    frames = np.concatenate([[0.0], lap[inside] - offset, [period]]) * fps + 1.0
    paths = (("location", 0), ("location", 1), ("location", 2), ("rotation_euler", 1), ("rotation_euler", 2))
    write_curves(obj, [(path, axis, row) for (path, axis), row in zip(paths, rows)], frames, repeat=True)
    obj.location, obj.rotation_euler = begin[:3], (0.0, begin[3], begin[4])

