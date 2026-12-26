"""Leaf, needle and blade geometry for the detailed trees and the ground cover.

Pure Python (no bpy): every function returns plain (verts, faces, normals)
lists, deterministic per seed. Instancing (assets/scatter.py) stores each
mesh once however often it is placed, which is what makes a tree with a
thousand leaves affordable in a forest of five thousand.

Leaf normals point away from the crown's center instead of along each
tiny leaf: the crown then shades like one soft volume, not like confetti.
"""
import math
import random
from typing import List, Tuple

Vec = Tuple[float, float, float]


def _unit(v) -> Vec:
    length = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]) or 1.0
    return v[0] / length, v[1] / length, v[2] / length


def _cross(a, b) -> Vec:
    return a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]


def _add(a, b, scale=1.0) -> Vec:
    return a[0] + b[0] * scale, a[1] + b[1] * scale, a[2] + b[2] * scale


def _random_direction(rng) -> Vec:
    z = rng.uniform(-1.0, 1.0)
    angle = rng.uniform(0.0, math.tau)
    r = math.sqrt(max(0.0, 1.0 - z * z))
    return r * math.cos(angle), r * math.sin(angle), z


class _Leaves:
    def __init__(self):
        self.verts: List[Vec] = []
        self.faces: List[Tuple[int, ...]] = []
        self.normals: List[Vec] = []

    def rhombus(self, base, tip_direction, side_direction, length, width, normal):
        """A pointed quad growing from `base`."""
        start = len(self.verts)
        middle = _add(base, tip_direction, length * 0.45)
        self.verts += [base, _add(middle, side_direction, width / 2.0), _add(base, tip_direction, length),
                       _add(middle, side_direction, -width / 2.0)]
        face = (start, start + 1, start + 2, start + 3)
        # Front side outward: engines flip the normal of a back side, so a
        # leaf seen from behind would be lit from inside the crown.
        facing = _cross(side_direction, tip_direction)
        if facing[0] * normal[0] + facing[1] * normal[1] + facing[2] * normal[2] < 0.0:
            face = face[::-1]
        self.faces.append(face)
        self.normals += [normal] * 4

    def result(self):
        return self.verts, self.faces, self.normals


def leaf_crown(lobes, count: int, leaf_size: float, seed: str):
    """Leaves on the shells of spherical `lobes` [(x, y, z, radius)],
    shared out by surface area; leaves buried in another lobe are skipped."""
    rng = random.Random(f"crown:{seed}")
    leaves = _Leaves()
    weights = [radius * radius for (_x, _y, _z, radius) in lobes]
    center = tuple(sum(lobe[i] * w for lobe, w in zip(lobes, weights)) / sum(weights) for i in range(3))
    for lobe, weight in zip(lobes, weights):
        x, y, z, radius = lobe
        for _ in range(int(count * weight / sum(weights))):
            out = _random_direction(rng)
            point = _add((x, y, z), out, radius * rng.uniform(0.80, 1.08))
            if any(other is not lobe and math.dist(point, other[:3]) < other[3] * 0.72 for other in lobes):
                continue
            tip = _unit(_add(_add(out, _random_direction(rng), 0.85), (0.0, 0.0, -0.35)))
            side = _unit(_cross(tip, _random_direction(rng)))
            size = leaf_size * rng.uniform(0.7, 1.3)
            soft = _unit(_add(_unit(_add(point, center, -1.0)), _random_direction(rng), 0.35))
            leaves.rhombus(point, tip, side, size, size * 0.7, soft)
    return leaves.result()


def box_crown(size: Vec, base_z: float, count: int, leaf_size: float, seed: str):
    """Leaves on the sides and the top of a box standing at `base_z`: a trimmed hedge."""
    rng = random.Random(f"hedge:{seed}")
    leaves = _Leaves()
    sx, sy, sz = size
    sides = (((1.0, 0.0, 0.0), sy * sz), ((-1.0, 0.0, 0.0), sy * sz), ((0.0, 1.0, 0.0), sx * sz),
             ((0.0, -1.0, 0.0), sx * sz), ((0.0, 0.0, 1.0), sx * sy))
    for out, area in sides:
        for _ in range(int(count * area / sum(a for _o, a in sides))):
            spot = [rng.uniform(-0.5, 0.5) if axis == 0.0 else 0.5 * axis * rng.uniform(0.92, 1.06) for axis in out]
            point = (spot[0] * sx, spot[1] * sy, base_z + (spot[2] + 0.5) * sz)
            tip = _unit(_add(out, _random_direction(rng), 0.95))
            side = _unit(_cross(tip, _random_direction(rng)))
            length = leaf_size * rng.uniform(0.7, 1.3)
            leaves.rhombus(point, tip, side, length, length * 0.7, _unit(_add(out, _random_direction(rng), 0.45)))
    return leaves.result()


def crown_lobes(shape: str, radius: float, middle: float, seed: str):
    """Spheres [(x, y, z, radius)] a broadleaf crown is made of: a large one
    and a ring of smaller ones, so the outline is lumpy like a real tree's."""
    rng = random.Random(f"lobes:{seed}")
    round_crown = shape == "sphere"
    lobes = [(0.0, 0.0, middle + radius * 0.1, radius * (0.78 if round_crown else 0.68))]
    count, turn = (5, rng.uniform(0.0, math.tau)) if round_crown else (6, rng.uniform(0.0, math.tau))
    for i in range(count):
        angle = turn + math.tau * i / count + rng.uniform(-0.25, 0.25)
        reach = radius * (rng.uniform(0.42, 0.55) if round_crown else rng.uniform(0.55, 0.78))
        lobes.append((math.cos(angle) * reach, math.sin(angle) * reach, middle + radius * rng.uniform(-0.38, 0.22),
                      radius * rng.uniform(0.40, 0.54)))
    lobes.append((radius * rng.uniform(-0.2, 0.2), radius * rng.uniform(-0.2, 0.2), middle + radius * 0.68, radius * 0.48))
    return lobes


def conifer_crown(radius: float, height: float, base_z: float, count: int, seed: str):
    """Drooping needle sprays in tiers around a trunk: a conifer."""
    rng = random.Random(f"conifer:{seed}")
    leaves = _Leaves()
    tiers = max(6, int(height / 0.38))
    for index in range(count):
        # More sprays low down, where the tiers are wider.
        t = 1.0 - math.sqrt(1.0 - (index + rng.random()) / count * 0.985)
        t = (math.floor(t * tiers) + rng.uniform(0.0, 0.35)) / tiers
        reach = radius * (1.0 - t) * rng.uniform(0.85, 1.08) + 0.06
        angle = rng.uniform(0.0, math.tau)
        out = (math.cos(angle), math.sin(angle), 0.0)
        start = reach * rng.uniform(0.15, 0.55)
        droop = rng.uniform(-0.55, -0.2)
        side = _unit((-out[1], out[0], rng.uniform(-0.25, 0.25)))
        base = (out[0] * start, out[1] * start, base_z + height * t + 0.12)
        length = reach - start + 0.1
        leaves.rhombus(base, _unit((out[0], out[1], droop)), side, length, max(0.12, length * 0.42),
                       _unit((out[0], out[1], 0.55)))
    return leaves.result()


def grass_tuft(blades: int, height: float, spread: float, seed: str):
    """Curved, tapering blades (two segments each) fanning out from one spot."""
    rng = random.Random(f"grass:{seed}")
    verts: List[Vec] = []
    faces: List[Tuple[int, ...]] = []
    normals: List[Vec] = []
    for _ in range(blades):
        angle, r = rng.uniform(0.0, math.tau), spread * math.sqrt(rng.random())
        bx, by = r * math.cos(angle), r * math.sin(angle)
        lean = rng.uniform(0.0, math.tau)
        dx, dy = math.cos(lean), math.sin(lean)
        tall = height * rng.uniform(0.55, 1.15)
        bend = tall * rng.uniform(0.15, 0.6)
        width = rng.uniform(0.005, 0.010)
        start = len(verts)
        # Slightly buried, so a tuft on a slope never floats.
        for along, up, w in ((0.0, -0.04, width), (bend * 0.35, tall * 0.55, width * 0.8)):
            for sign in (-1.0, 1.0):
                verts.append((bx + dx * along - dy * w * sign, by + dy * along + dx * w * sign, up))
        verts.append((bx + dx * bend, by + dy * bend, tall))
        faces += [(start, start + 1, start + 3, start + 2), (start + 2, start + 3, start + 4)]
        # Mostly up: blades then pick up the same light as the ground they stand on.
        normals += [_unit((dx * 0.3, dy * 0.3, 1.0))] * 5
    return verts, faces, normals


def fern(fronds: int, length: float, seed: str):
    """Arching fronds of paired leaflets."""
    rng = random.Random(f"fern:{seed}")
    leaves = _Leaves()
    for index in range(fronds):
        angle = math.tau * index / fronds + rng.uniform(-0.25, 0.25)
        out = (math.cos(angle), math.sin(angle), 0.0)
        side = (-out[1], out[0], 0.0)
        reach = length * rng.uniform(0.75, 1.1)
        for step in range(1, 9):
            t = step / 8.0
            along = reach * t
            point = (out[0] * along, out[1] * along, reach * (0.95 * t - 0.80 * t * t))
            leaflet = reach * 0.30 * math.sin(math.pi * min(0.95, t * 0.85 + 0.12))
            for sign in (-1.0, 1.0):
                tip = _unit((out[0] * 0.5 + side[0] * sign, out[1] * 0.5 + side[1] * sign, -0.15))
                leaves.rhombus(point, tip, out, leaflet, leaflet * 0.36, _unit((out[0] * 0.4, out[1] * 0.4, 1.0)))
    return leaves.result()


def branches(height: float, radius: float, trunk_radius: float, seed: str, twigs: bool = True):
    """A leafless tree as bars [(start, end, radius at the start, radius at
    the end)]: trunk, limbs, branches and - with `twigs` - thin ends."""
    rng = random.Random(f"branches:{seed}")
    bars = []

    def grow(start, direction, length, thick, level):
        bend = _unit(_add(direction, _random_direction(rng), 0.22))
        middle, end = _add(start, direction, length * 0.5), None
        end = _add(middle, bend, length * 0.5)
        bars.append((start, middle, thick, thick * 0.8))
        bars.append((middle, end, thick * 0.8, thick * 0.55))
        if level == (4 if twigs else 3):
            return
        for k in range(3):
            out = _unit(_add(_add(bend, _random_direction(rng), 0.85), (0.0, 0.0, 0.25)))
            grow(end if k else middle, out, length * rng.uniform(0.52, 0.72), thick * 0.46, level + 1)

    fork = height * 0.38
    bars.append(((0.0, 0.0, -0.1), (0.0, 0.0, fork), trunk_radius, trunk_radius * 0.72))
    count, turn = 5, rng.uniform(0.0, math.tau)
    for i in range(count):
        angle = turn + math.tau * i / count + rng.uniform(-0.3, 0.3)
        lean = rng.uniform(0.45, 0.85) if i else 0.12
        way = _unit((math.cos(angle) * lean, math.sin(angle) * lean, 1.0))
        grow((0.0, 0.0, fork * rng.uniform(0.85, 1.0)), way, (radius + height * 0.30) * rng.uniform(0.42, 0.52), trunk_radius * 0.42, 1)
    return bars
