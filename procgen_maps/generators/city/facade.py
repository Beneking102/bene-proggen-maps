"""Building geometry: walls with real window openings, doors, bands,
cornices, roofs with eaves, dormers, chimneys and rooftop gear.

Pure numpy (no bpy). `build(plan, ...)` returns a `BuildingMesh` of plain
arrays that buildings.py writes into a Blender mesh in one go. Everything
is made of three primitives, collected as rows and turned into vertices at
the very end, so a tower costs array math instead of thousands of bmesh
calls:

- a rectangle in a wall's plane,
- an opening (four reveal faces and a pane set back into the wall),
- a box in a wall's frame, whose ends can be mitred to meet the box on the
  neighbouring wall without overlapping it.

A frame has its origin at a wall's lower left corner seen from outside,
`s` along the wall, `d` outward from it and `z` up.

What a facade looks like is data: one `FacadeStyle` per facade type.
"""
import math
from dataclasses import dataclass, replace
from typing import Dict, List, NamedTuple

import numpy as np

# Material slots of a building mesh.
WALL, WINDOW, ROOF, TRIM, PAINT, STONE = range(6)

ROOF_PITCH = 0.42            # ridge height per meter of the short span
EAVE, GABLE_OVERHANG = 0.45, 0.35
ROOF_THICKNESS = 0.16
PARAPET_WIDTH, PARAPET_DROP = 0.4, 0.5
FOUNDATION = 0.35            # meters the plinth reaches below the ground
SILL_FLOORS = 6              # single window sills up to this height, bands above
SIMPLE, STANDARD, FULL = range(3)    # detail levels, see build()
DEEP_FLOORS = 10             # STANDARD: from this floor up panes sit on the wall, nobody sees the reveal from the street
FLUSH = -0.03                # "depth" of a pane that sits on an uncut wall


@dataclass(frozen=True)
class FacadeStyle:
    """The look of one facade type. Lengths in meters."""
    side: float = 0.55           # wall on each side of a window, within its bay
    sill: float = 0.85           # window sill above the floor
    head: float = 0.45           # lintel height below the next floor
    reveal: float = 0.18         # how deep the pane sits in the wall
    max_width: float = 9.0
    front: str = "lobby"         # ground floor of the front: 'shop' | 'lobby' | 'house' | 'gate'
    sills: bool = False
    shutters: bool = False
    bands: bool = False          # a stone band at every floor
    cornice: float = 0.0         # how far the top cornice sticks out
    piers: str = ""              # 'corners' | 'bays' | 'fins'
    plinth: float = 0.45
    white_frames: float = 0.0    # window frames: 0 dark metal .. 1 white


STYLES: Dict[str, FacadeStyle] = {
    "glass_tower": FacadeStyle(side=0.05, sill=0.10, head=0.28, reveal=0.05, piers="fins"),
    "office_block": FacadeStyle(side=0.10, sill=0.85, head=0.40, reveal=0.20, bands=True),
    "brick_commercial": FacadeStyle(side=0.60, sill=0.75, head=0.50, reveal=0.22, front="shop", sills=True, bands=True,
                                    cornice=0.32, piers="corners"),
    "apartment_slab": FacadeStyle(side=0.60, reveal=0.16, sills=True, white_frames=1.0),
    "apartment_tower": FacadeStyle(side=0.50, reveal=0.16, bands=True, white_frames=1.0),
    "townhouse": FacadeStyle(side=0.80, max_width=1.2, reveal=0.16, front="house", sills=True, shutters=True,
                             cornice=0.14, white_frames=1.0),
    "cottage": FacadeStyle(side=0.80, max_width=1.1, head=0.55, reveal=0.16, front="house", sills=True, shutters=True,
                           white_frames=1.0),
    "shopfront": FacadeStyle(side=0.40, reveal=0.20, front="shop", bands=True, cornice=0.22),
    "warehouse": FacadeStyle(side=0.90, sill=1.9, head=0.45, reveal=0.10, front="gate", piers="bays"),
    "factory_hall": FacadeStyle(side=1.00, sill=1.4, head=0.45, reveal=0.20, front="gate", piers="bays", sills=True),
    "industrial_tower": FacadeStyle(side=0.70, sill=1.0, reveal=0.12, front="gate", piers="bays"),
    "mixed_use": FacadeStyle(side=0.65, reveal=0.18, front="shop", sills=True, bands=True, cornice=0.20,
                             white_frames=1.0),
    "supermarket": FacadeStyle(side=0.50, sill=1.6, reveal=0.12),
    "police_station": FacadeStyle(side=0.45, reveal=0.20, bands=True, cornice=0.20),
    "hospital": FacadeStyle(side=0.30, reveal=0.14, bands=True),
    "fire_station": FacadeStyle(side=0.70, sill=1.6, reveal=0.20, front="gate", piers="corners", cornice=0.20),
    "school": FacadeStyle(side=0.35, reveal=0.20, sills=True, bands=True, cornice=0.20, white_frames=1.0),
}
DEFAULT_STYLE = FacadeStyle()
TALL_FLOORS = 8              # above this a house turns into a high-rise


def style_for(plan) -> FacadeStyle:
    """The style of a planned building. The facade types are picked by zone,
    not by height: above TALL_FLOORS a townhouse keeps its bricks and colors
    but gets a lobby, wider windows and piers instead of shutters and sills."""
    style = STYLES.get(plan.facade.key, DEFAULT_STYLE)
    if plan.floors <= TALL_FLOORS:
        return style
    changes = {"shutters": False, "sills": False, "front": "lobby" if style.front == "house" else style.front}
    if style.max_width < 2.0:
        changes.update(max_width=2.0, side=0.5, bands=True, piers="corners", cornice=0.35)
    return replace(style, **changes)


class BuildingMesh(NamedTuple):
    """Quads only, four vertices each (flat shading, no shared vertices)."""
    verts: np.ndarray            # (4n, 3) world meters
    slots: np.ndarray            # (n,) material slot per face
    lit: np.ndarray              # (n,) how brightly a pane glows at night
    warm: np.ndarray             # (n,) how warm that light is
    room: np.ndarray             # (n,) 1 = the window shader paints a room behind the pane, 0 = clear glass
    seed: np.ndarray             # (n,) a random number per pane
    corner: np.ndarray           # (4n, 4) meters to a pane's left, bottom, right and top edge


class _Frame(NamedTuple):
    origin: tuple
    along: tuple
    out: tuple


class _Rows:
    """The primitives collected in one frame."""

    def __init__(self):
        self.rects: List[tuple] = []       # s0, s1, z0, z1, d, slot
        self.openings: List[tuple] = []    # s0, s1, z0, z1, depth, slot, lit, warm, room, seed
        self.boxes: List[tuple] = []       # s0, s1, d0, d1, z0, z1, slot, mitre left, mitre right, open back
        self.quads: List[tuple] = []       # 4 x (s, d, z), hint (s, d, z), slot, pane (lit, warm, room, seed)


class Builder:
    """Collects primitives per frame; `result()` turns them into arrays."""

    def __init__(self):
        self._frames: List[_Frame] = []
        self._rows: List[_Rows] = []

    def frame(self, origin, along, out) -> int:
        """Register a frame and return its handle."""
        self._frames.append(_Frame(tuple(origin), tuple(along), tuple(out)))
        self._rows.append(_Rows())
        return len(self._frames) - 1

    def rect(self, frame, s0, s1, z0, z1, slot=WALL, d=0.0):
        """A rectangle parallel to the wall, facing outward."""
        if s1 - s0 > 1e-4 and z1 - z0 > 1e-4:
            self._rows[frame].rects.append((s0, s1, z0, z1, d, slot))

    def opening(self, frame, s0, s1, z0, z1, depth, slot=WINDOW, light=(0.0, 0.0), room=0.0, seed=0.0):
        """Reveal faces and a pane `depth` meters behind the wall (none if it lies in front, see FLUSH)."""
        self._rows[frame].openings.append((s0, s1, z0, z1, depth, slot, light[0], light[1], room, seed))

    def box(self, frame, s0, s1, d0, d1, z0, z1, slot, mitre=(0.0, 0.0), back=False):
        """A box; `back` adds the face toward the wall."""
        if s1 > s0 and d1 > d0 and z1 > z0:
            self._rows[frame].boxes.append((s0, s1, d0, d1, z0, z1, slot, mitre[0], mitre[1], 0.0 if back else 1.0))

    def quad(self, frame, points, hint, slot, pane=(0.0, 0.0, 0.0, 0.0)):
        """Any planar quad; its front faces along `hint`."""
        self._rows[frame].quads.append((points, hint, slot, pane))

    def result(self) -> BuildingMesh:
        """All primitives as one mesh."""
        parts = []
        for frame, rows in zip(self._frames, self._rows):
            local = [_rect_faces(rows.rects), _opening_faces(rows.openings), _box_faces(rows.boxes), _quad_faces(rows.quads)]
            local = [part for part in local if part is not None]
            if not local:
                continue
            points = np.concatenate([part[0] for part in local])
            basis = np.array((frame.along, frame.out, (0.0, 0.0, 1.0)))
            parts.append((points.reshape(-1, 3) @ basis + np.array(frame.origin), np.concatenate([p[1] for p in local]),
                          np.concatenate([p[2] for p in local]), np.concatenate([p[3] for p in local])))
        verts, slots, pane, corner = (np.concatenate(column) for column in zip(*parts))
        return BuildingMesh(verts.astype(np.float32), slots.astype(np.int32), *pane.astype(np.float32).T,
                            corner.reshape(-1, 4).astype(np.float32))


# Every _*_faces function returns (points (n, 4, 3), slots (n,), pane (n, 4), corner (n, 4, 4)) or None.

def _plain(points, slots):
    count = len(points)
    return points, slots, np.zeros((count, 4)), np.zeros((count, 4, 4))


def _stack(*corners):
    """(n, 4, 3) from four (s, d, z) tuples of arrays."""
    return np.stack([np.stack(np.broadcast_arrays(*corner), axis=-1) for corner in corners], axis=1)


def _pane_corners(width, height):
    """Per corner the meters to the left, bottom, right and top edge."""
    zero = np.zeros_like(width)
    return np.stack([np.stack(c, axis=-1) for c in ((zero, zero, width, height), (width, zero, zero, height),
                                                    (width, height, zero, zero), (zero, height, width, zero))], axis=1)


def _rect_faces(rows):
    if not rows:
        return None
    s0, s1, z0, z1, d, slot = np.array(rows).T
    return _plain(_stack((s0, d, z0), (s1, d, z0), (s1, d, z1), (s0, d, z1)), slot)


def _opening_faces(rows):
    if not rows:
        return None
    s0, s1, z0, z1, depth, slot, lit, warm, room, seed = np.array(rows).T
    front, back = np.zeros_like(depth), -depth
    pane = (_stack((s0, back, z0), (s1, back, z0), (s1, back, z1), (s0, back, z1)), slot,
            np.stack((lit, warm, room, seed), axis=-1), _pane_corners(s1 - s0, z1 - z0))
    deep = depth > 0.0
    if not deep.any():
        return pane
    s0, s1, z0, z1, front, back = (column[deep] for column in (s0, s1, z0, z1, front, back))
    reveal = np.concatenate((
        _stack((s0, front, z0), (s1, front, z0), (s1, back, z0), (s0, back, z0)),     # bottom, facing up
        _stack((s0, back, z1), (s1, back, z1), (s1, front, z1), (s0, front, z1)),     # top, facing down
        _stack((s0, front, z0), (s0, back, z0), (s0, back, z1), (s0, front, z1)),     # left, facing right
        _stack((s1, back, z0), (s1, front, z0), (s1, front, z1), (s1, back, z1))))    # right, facing left
    sides = _plain(reveal, np.full(len(reveal), float(WALL)))
    return tuple(np.concatenate(pair) for pair in zip(sides, pane))


def _box_faces(rows):
    if not rows:
        return None
    s0, s1, d0, d1, z0, z1, slot, mitre0, mitre1, open_back = np.array(rows).T
    # Ends follow the 45 degree line of a building corner where mitred.
    near0, near1 = s0 - d0 * mitre0, s1 + d0 * mitre1
    far0, far1 = s0 - d1 * mitre0, s1 + d1 * mitre1
    faces = (
        (_stack((far0, d1, z0), (far1, d1, z0), (far1, d1, z1), (far0, d1, z1)), np.ones_like(s0, bool)),
        (_stack((far0, d1, z1), (far1, d1, z1), (near1, d0, z1), (near0, d0, z1)), np.ones_like(s0, bool)),
        (_stack((near0, d0, z0), (near1, d0, z0), (far1, d1, z0), (far0, d1, z0)), np.ones_like(s0, bool)),
        (_stack((near0, d0, z0), (far0, d1, z0), (far0, d1, z1), (near0, d0, z1)), mitre0 == 0.0),
        (_stack((far1, d1, z0), (near1, d0, z0), (near1, d0, z1), (far1, d1, z1)), mitre1 == 0.0),
        (_stack((near1, d0, z0), (near0, d0, z0), (near0, d0, z1), (near1, d0, z1)), open_back == 0.0))
    return _plain(np.concatenate([points[keep] for points, keep in faces]), np.concatenate([slot[keep] for _p, keep in faces]))


def _quad_faces(rows):
    if not rows:
        return None
    points = np.array([row[0] for row in rows], dtype=np.float64)
    hint = np.array([row[1] for row in rows], dtype=np.float64)
    # The frame is left-handed (along x out = down), so the cross product points to the back.
    normal = -(np.cross(points[:, 1] - points[:, 0], points[:, 2] - points[:, 1])
               + np.cross(points[:, 3] - points[:, 2], points[:, 0] - points[:, 3]))
    flip = np.einsum("ij,ij->i", normal, hint) < 0.0
    points[flip] = points[flip][:, [1, 0, 3, 2]]      # turns the face, keeps its lower edge first
    width = np.linalg.norm(points[:, 1] - points[:, 0], axis=1)
    height = np.linalg.norm(points[:, 3] - points[:, 0], axis=1)
    return points, np.array([row[2] for row in rows], dtype=np.float64), np.array([row[3] for row in rows], dtype=np.float64), \
        _pane_corners(width, height)


# --- facade planning -------------------------------------------------------------

def column_pattern(rng, columns: int, frequency: float) -> List[bool]:
    """Which window axes of a wall are glazed. Mirrored around the middle and
    the same on every floor, as on a real facade; never completely blind."""
    chance = min(1.0, 0.42 + 0.65 * frequency)
    half = [rng.random() < chance for _ in range((columns + 1) // 2)]
    pattern = half + half[:columns // 2][::-1]
    if not any(pattern):
        pattern[columns // 2] = pattern[(columns - 1) // 2] = True
    return pattern


@dataclass
class _Context:
    """What the wall, front and roof functions share for one building."""
    b: Builder
    plan: object
    style: FacadeStyle
    walls: List[int]             # frame handles, front first, counter-clockwise
    lengths: List[float]
    detail: int                  # SIMPLE | STANDARD | FULL
    rng: object                  # details
    top: float                   # wall height


def build(plan, base_z: float, roof_shape: str = "flat", parapet: bool = False, detail: int = STANDARD,
          lighting=None, rngs=None) -> BuildingMesh:
    """The complete shell of `plan` (a buildings.BuildingPlan).

    `lighting(rng, columns, floor_state)` and `lighting.floor(rng)` plan the
    night lights (buildings.py passes its own rules); `rngs(purpose)` gives
    the building's random streams. `detail`: SIMPLE leaves out everything
    that only decorates (sills, shutters, bands, gutters, rooftop gear) and
    the window reveals, STANDARD saves geometry high above the street, FULL
    models every floor alike."""
    style = style_for(plan)
    b = Builder()
    walls, lengths = [], []
    count = len(plan.footprint)
    for i, (x, y) in enumerate(plan.footprint):
        nx, ny = plan.footprint[(i + 1) % count]
        length = math.hypot(nx - x, ny - y)
        along = ((nx - x) / length, (ny - y) / length, 0.0)
        walls.append(b.frame((x, y, base_z), along, (along[1], -along[0], 0.0)))
        lengths.append(length)
    top = plan.floors * plan.floor_height
    ctx = _Context(b, plan, style, walls, lengths, detail, rngs("facade"), top)

    balconies = _plan_balconies(ctx, rngs("balconies"))
    _walls(ctx, rngs("windows"), rngs("lights"), lighting, balconies)
    for floor, side in balconies:
        _balcony(ctx, floor, side)
    if detail:
        _bands_and_piers(ctx, roof_shape, parapet)
    roof = _Roof(ctx, base_z)
    getattr(roof, roof_shape)(**({"parapet": parapet} if roof_shape == "flat" else {}))
    return b.result()


def _walls(ctx, window_rng, light_rng, lighting, balconies):
    plan, style, fh = ctx.plan, ctx.style, ctx.plan.floor_height
    patterns = []
    for length in ctx.lengths:
        columns = max(1, round(length / plan.facade.width_pitch))
        patterns.append(column_pattern(window_rng, columns, plan.facade.window_frequency))
    sills = ctx.detail and style.sills and plan.floors <= SILL_FLOORS
    deep = {SIMPLE: 0, STANDARD: DEEP_FLOORS, FULL: plan.floors}[ctx.detail]     # floors with cut openings
    for side, (wall, length) in enumerate(zip(ctx.walls, ctx.lengths)):
        ctx.b.rect(wall, 0.0, length, max(deep, 0 if side else 1) * fh, ctx.top)
    for floor in range(plan.floors):
        state = lighting.floor(light_rng) if lighting else "dark"
        for side, (wall, length, pattern) in enumerate(zip(ctx.walls, ctx.lengths, patterns)):
            lights = lighting(light_rng, len(pattern), state) if lighting else [(0.0, 0.0)] * len(pattern)
            if floor == 0 and side == 0:
                _front(ctx, wall, length, pattern, lights)
                continue
            z = floor * fh
            french = (floor, side) in balconies
            low = z + (0.06 if french else min(style.sill, fh * 0.45))
            openings = []
            bay = length / len(pattern)
            for column, glazed in enumerate(pattern):
                width = min(bay - 2.0 * style.side, style.max_width)
                if not glazed or width < 0.5:
                    continue
                middle = (column + 0.5) * bay
                openings.append((middle - width / 2.0, middle + width / 2.0, low, z + fh - style.head, WINDOW, lights[column]))
            if floor < deep:
                _wall_strip(ctx, wall, length, z, z + fh, openings, room=1.0 if floor else 0.0)
            else:
                for s0, s1, z0, z1, slot, light in openings:
                    ctx.b.opening(wall, s0, s1, z0, z1, FLUSH, slot, light, 1.0, ctx.rng.random())
            for s0, s1, z0, z1, _slot, _light in openings:
                if sills and not french:
                    ctx.b.box(wall, s0 - 0.08, s1 + 0.08, 0.0, 0.11, z0 - 0.07, z0, STONE)
                if ctx.detail and style.shutters:
                    _shutters(ctx, wall, s0, s1, z0, z1, rails=floor == 0 or ctx.detail == FULL)


def _wall_strip(ctx, wall, length, z0, z1, openings, room, depth=None):
    """One floor of a wall with `openings` (s0, s1, z0, z1, slot, light), sorted along the wall."""
    b, at = ctx.b, 0.0
    depth = ctx.style.reveal if depth is None else depth
    bottom, top = z0, z1
    if openings and len({opening[2:4] for opening in openings}) == 1:
        # Equal windows: one band below and one above all of them.
        bottom, top = openings[0][2:4]
        b.rect(wall, 0.0, length, z0, bottom)
        b.rect(wall, 0.0, length, top, z1)
    for s0, s1, low, high, slot, light in openings:
        b.rect(wall, at, s0, bottom, top)
        b.rect(wall, s0, s1, bottom, low)
        b.rect(wall, s0, s1, high, top)
        b.opening(wall, s0, s1, low, high, depth, slot, light, room, ctx.rng.random())
        at = s1
    b.rect(wall, at, length, bottom, top)


def _shutters(ctx, wall, s0, s1, z0, z1, rails=True):
    width = (s1 - s0) * 0.42
    for a, c in ((s0 - width - 0.03, s0 - 0.03), (s1 + 0.03, s1 + width + 0.03)):
        ctx.b.box(wall, a, c, 0.0, 0.045, z0, z1, PAINT)
        for z in (z0 + (z1 - z0) * f for f in (0.08, 0.5, 0.92) if rails):
            ctx.b.box(wall, a + 0.03, c - 0.03, 0.045, 0.06, z - 0.035, z + 0.035, PAINT)


# --- ground floor fronts ------------------------------------------------------------

LOBBY_LIGHT = (0.8, 1.0)


def _front(ctx, wall, length, pattern, lights):
    kind = ctx.style.front if length >= 3.0 else "house"
    {"shop": _shop_front, "lobby": _lobby_front, "gate": _gate_front, "house": _house_front}[kind](
        ctx, wall, length, pattern, lights)


def _glazing(length, margin, pitch, pier):
    """(s0, s1) of equal glass bays between two margins, an odd number so that a door fits the middle."""
    count = max(1, int((length - 2.0 * margin) / pitch))
    count -= 1 - count % 2
    bay = (length - 2.0 * margin + pier) / count
    return [(margin + i * bay, margin + (i + 1) * bay - pier) for i in range(count)]


def _shop_front(ctx, wall, length, _pattern, _lights):
    b, fh = ctx.b, ctx.plan.floor_height
    head = fh * 0.70
    bays = _glazing(length, 0.5, 2.6, 0.22)
    door = len(bays) // 2
    openings = [(s0, s1, 0.04 if i == door else 0.42, head, WINDOW, LOBBY_LIGHT) for i, (s0, s1) in enumerate(bays)]
    _wall_strip(ctx, wall, length, 0.0, fh, openings, room=0.0, depth=0.25)
    if ctx.detail:
        for s0, s1 in [(0.06, 0.44), (length - 0.44, length - 0.06)]:       # stone pilasters frame the shop
            b.box(wall, s0, s1, 0.0, 0.10, 0.0, head, STONE)
            b.box(wall, s0 - 0.04, s1 + 0.04, 0.0, 0.15, head, head + 0.14, STONE)
    if not ctx.plan.facade.shopfront or length < 4.0:
        return
    margin = max(0.5, length * 0.12)
    s0, s1, top, reach, drop = margin, length - margin, fh * 0.72, 1.35, 0.45
    slab = 0.05
    ends = [((s, 0.0, top), (s, reach, top - drop), (s, reach, top - drop - slab), (s, 0.0, top - slab)) for s in (s0, s1)]
    (a0, a1, a2, a3), (c0, c1, c2, c3) = ends
    b.quad(wall, (a0, c0, c1, a1), (0, 0, 1), PAINT)
    b.quad(wall, (a3, c3, c2, a2), (0, 0, -1), PAINT)
    b.quad(wall, ends[0], (-1, 0, 0), PAINT)
    b.quad(wall, ends[1], (1, 0, 0), PAINT)
    b.box(wall, s0, s1, reach - 0.03, reach, top - drop - 0.22, top - drop, PAINT, back=True)          # valance
    sign = (s1 - s0) * ctx.rng.uniform(0.45, 0.8)
    middle, low = length / 2.0, top + 0.12
    high = min(fh - 0.14, low + 0.6)
    if high > low + 0.2:
        b.box(wall, middle - sign / 2.0, middle + sign / 2.0, 0.0, 0.12, low, high, PAINT)


def _lobby_front(ctx, wall, length, _pattern, _lights):
    b, fh = ctx.b, ctx.plan.floor_height
    head = fh - 0.35
    bays = _glazing(length, 0.45, 2.4, 0.14)
    openings = [(s0, s1, 0.05, head, WINDOW, LOBBY_LIGHT) for s0, s1 in bays]
    _wall_strip(ctx, wall, length, 0.0, fh, openings, room=0.0, depth=0.30)
    if ctx.detail and ctx.plan.facade.material_index < 12 and length > 6.0:     # the special buildings carry a sign there
        middle, half = length / 2.0, min(2.4, length * 0.25)
        z = min(fh - 0.45, 2.9)
        b.box(wall, middle - half, middle + half, 0.0, 1.7, z, z + 0.16, STONE)
        for s in (middle - half + 0.15, middle + half - 0.15):
            b.box(wall, s - 0.05, s + 0.05, 1.45, 1.55, 0.0, z, TRIM, back=True)


def _house_front(ctx, wall, length, pattern, lights):
    b, style, fh = ctx.b, ctx.style, ctx.plan.floor_height
    bay = length / len(pattern)
    door = len(pattern) // 2
    openings = []
    for column in range(len(pattern)):
        middle = (column + 0.5) * bay
        if column == door:
            openings.append((middle - 0.55, middle + 0.55, 0.16, min(2.35, fh - 0.3), PAINT, (0.0, 0.0)))
            continue
        width = min(bay - 2.0 * style.side, style.max_width)
        if width >= 0.5:
            openings.append((middle - width / 2.0, middle + width / 2.0, min(style.sill, fh * 0.45), fh - style.head,
                             WINDOW, lights[column]))
    _wall_strip(ctx, wall, length, 0.0, fh, openings, room=0.0)
    if not ctx.detail:
        return
    for s0, s1, z0, z1, slot, _light in openings:
        if slot == PAINT:
            for a, c in ((s0 - 0.14, s0), (s1, s1 + 0.14)):
                b.box(wall, a, c, 0.0, 0.05, 0.0, z1 + 0.14, STONE)
            b.box(wall, s0, s1, 0.0, 0.05, z1, z1 + 0.14, STONE)
            b.box(wall, s0 - 0.25, s1 + 0.25, 0.0, 0.45, -FOUNDATION, 0.16, STONE)
            b.box(wall, s0 - 0.40, s1 + 0.40, 0.0, 0.85, -FOUNDATION, 0.07, STONE)
            b.box(wall, s0 - 0.35, s1 + 0.35, 0.0, 0.90, z1 + 0.24, z1 + 0.32, TRIM)
            b.box(wall, s1 - 0.17, s1 - 0.11, -style.reveal, -style.reveal + 0.07, 1.10, 1.24, TRIM)      # handle
        else:
            b.box(wall, s0 - 0.08, s1 + 0.08, 0.0, 0.11, z0 - 0.07, z0, STONE)
            if style.shutters:
                _shutters(ctx, wall, s0, s1, z0, z1)


def _gate_front(ctx, wall, length, _pattern, _lights):
    b, fh = ctx.b, ctx.plan.floor_height
    width, high = 3.4, min(fh * 0.62, 3.6)
    count = max(1, min(4, int((length - 2.6) / (width + 1.0))))
    width = min(width, length - 2.6)
    gap = (length - 1.6 - count * width) / (count + 1)
    openings = [(0.6, 1.5, 0.05, min(2.15, high), PAINT, (0.0, 0.0))]           # the door for people
    for i in range(count):
        s0 = 1.6 + gap * (i + 1) + width * i
        openings.append((s0, s0 + width, 0.03, high, TRIM, (0.0, 0.0)))
    openings = [o for o in openings if o[1] < length - 0.05 and o[1] - o[0] > 0.6]
    _wall_strip(ctx, wall, length, 0.0, fh, openings, room=0.0, depth=0.22)
    if not ctx.detail:
        return
    for s0, s1, z0, z1, slot, _light in openings:
        b.box(wall, s0 - 0.12, s0, 0.0, 0.06, 0.0, z1 + 0.12, STONE)
        b.box(wall, s1, s1 + 0.12, 0.0, 0.06, 0.0, z1 + 0.12, STONE)
        b.box(wall, s0, s1, 0.0, 0.06, z1, z1 + 0.12, STONE)
        if slot == TRIM:                                                         # ribs of a sectional door
            steps = max(2, int((z1 - z0) / 0.5))
            for k in range(steps):
                z = z0 + (z1 - z0) * (k + 1) / steps
                b.box(wall, s0, s1, -0.22, -0.19, z - 0.07, z - 0.02, TRIM)


# --- attachments --------------------------------------------------------------------

def _plan_balconies(ctx, rng):
    """{(floor, wall index)} that get a balcony: front and sometimes the back."""
    plan = ctx.plan
    if not plan.facade.balconies or plan.floors < 2 or rng.random() >= 0.75 or ctx.lengths[0] < 3.2:
        return []
    sides = [0] if rng.random() < 0.5 else [0, 2]
    every = 1 if rng.random() < 0.6 else 2
    return [(floor, side) for floor in range(1, plan.floors, every) for side in sides]


def _balcony(ctx, floor, side):
    b, wall, length = ctx.b, ctx.walls[side], ctx.lengths[side]
    z, reach, rail = floor * ctx.plan.floor_height, 1.3, 1.05
    s0, s1 = 0.6, length - 0.6
    b.box(wall, s0, s1, 0.0, reach, z - 0.18, z, STONE)
    b.box(wall, s0, s1, reach - 0.05, reach - 0.02, z + 0.08, z + rail * 0.72, TRIM, back=True)
    b.box(wall, s0, s1, reach - 0.07, reach, z + rail - 0.06, z + rail, TRIM, back=True)
    for s in (s0, s1 - 0.04):
        b.box(wall, s, s + 0.04, 0.0, reach - 0.05, z + 0.08, z + rail * 0.72, TRIM)
        b.box(wall, s, s + 0.04, 0.0, reach - 0.07, z + rail - 0.06, z + rail, TRIM)
    if ctx.detail == FULL or (ctx.detail == STANDARD and floor < DEEP_FLOORS):
        posts = max(1, round((s1 - s0) / 2.4))
        for i in range(posts + 1):
            s = s0 + (s1 - s0 - 0.05) * i / posts
            b.box(wall, s, s + 0.05, reach - 0.065, reach - 0.015, z, z + rail - 0.06, TRIM, back=True)
        homes = max(1, round((s1 - s0) / 7.0))
        for i in range(1, homes):                                               # screens between two flats
            s = s0 + (s1 - s0) * i / homes
            b.box(wall, s - 0.04, s + 0.04, 0.0, reach - 0.07, z, z + ctx.plan.floor_height - 0.18, WALL)


def _bands_and_piers(ctx, roof_shape, parapet):
    b, style, plan, top = ctx.b, ctx.style, ctx.plan, ctx.top
    fh, both = plan.floor_height, (1.0, 1.0)
    for side, (wall, length) in enumerate(zip(ctx.walls, ctx.lengths)):
        if style.plinth and side != 0:      # the front has doors down to the ground
            b.box(wall, 0.0, length, 0.0, 0.06, -FOUNDATION, min(style.plinth, fh * 0.45 - 0.1), STONE, both)
        else:
            b.box(wall, 0.0, length, 0.0, 0.06, -FOUNDATION, 0.02, STONE, both)
        if style.bands:
            for floor in range(1, plan.floors):
                b.box(wall, 0.0, length, 0.0, 0.05, floor * fh - 0.12, floor * fh + 0.04, STONE, both)
        if style.cornice:
            reach = style.cornice
            b.box(wall, 0.0, length, 0.0, reach * 0.45, top - 0.42, top - 0.22, STONE, both)
            b.box(wall, 0.0, length, 0.0, reach, top - 0.22, top - 0.02, STONE, both)
        low = 0.0 if side else fh
        high = top - (0.42 if style.cornice else 0.0)
        columns = max(1, round(length / plan.facade.width_pitch))
        if style.piers == "corners" and high > low:
            for s0, s1, mitre in ((0.0, 0.40, (1.0, 0.0)), (length - 0.40, length, (0.0, 1.0))):
                b.box(wall, s0, s1, 0.0, 0.07, low, high, STONE if style.front == "shop" else WALL, mitre)
        elif style.piers == "bays" and high > low:
            for i in range(1, columns):
                s = length * i / columns
                b.box(wall, s - 0.22, s + 0.22, 0.0, 0.14, low, high, WALL)
            b.box(wall, 0.0, 0.35, 0.0, 0.14, low, high, WALL, (1.0, 0.0))
            b.box(wall, length - 0.35, length, 0.0, 0.14, low, high, WALL, (0.0, 1.0))
        elif style.piers == "fins":
            for i in range(columns + 1):
                s = min(max(length * i / columns, 0.04), length - 0.04)
                b.box(wall, s - 0.04, s + 0.04, 0.0, 0.20, fh, top, TRIM)
        if roof_shape in ("gable", "hip") and side in (0, 2):
            b.box(wall, 0.12, 0.21, 0.02, 0.11, 0.05, top - 0.05, TRIM)          # downpipe


# --- roofs --------------------------------------------------------------------------

class _Roof:
    """Roof shapes in a frame centered on the footprint: `s` along the long
    side, `d` across, z = 0 at the top of the walls."""

    def __init__(self, ctx, base_z):
        self.ctx, self.b = ctx, ctx.b
        points = ctx.plan.footprint
        long_side = 0 if ctx.lengths[0] >= ctx.lengths[1] else 1
        (ax, ay), (cx, cy) = points[long_side], points[(long_side + 1) % len(points)]
        length = ctx.lengths[long_side]
        along = ((cx - ax) / length, (cy - ay) / length, 0.0)
        center = (sum(p[0] for p in points) / len(points), sum(p[1] for p in points) / len(points), base_z + ctx.top)
        self.frame = self.b.frame(center, along, (along[1], -along[0], 0.0))
        self.long, self.short = length / 2.0, ctx.lengths[1 - long_side] / 2.0
        self.ridge = 2.0 * self.short * ROOF_PITCH

    # -- flat --

    def flat(self, parapet=False):
        """A flat deck, behind a parapet or with a metal edge; gear on top."""
        b, ctx, drop = self.b, self.ctx, 0.0
        inset = PARAPET_WIDTH if parapet else 0.0
        if parapet:
            drop = PARAPET_DROP
            for wall, length in zip(ctx.walls, ctx.lengths):
                inner = [(inset, ctx.top - drop), (length - inset, ctx.top - drop), (length - inset, ctx.top), (inset, ctx.top)]
                b.quad(wall, [(s, -inset, z) for s, z in inner], (0, -1, 0), WALL)
                b.box(wall, 0.0, length, -inset - 0.04, 0.05, ctx.top, ctx.top + 0.09, STONE, (1.0, 1.0), back=True)
        elif ctx.detail:
            for wall, length in zip(ctx.walls, ctx.lengths):
                b.box(wall, 0.0, length, -0.18, 0.05, ctx.top - 0.20, ctx.top + 0.10, TRIM, (1.0, 1.0), back=True)
        x, y = self.long - inset, self.short - inset
        b.quad(self.frame, ((-x, -y, -drop), (x, -y, -drop), (x, y, -drop), (-x, y, -drop)), (0, 0, 1), ROOF)
        if ctx.detail:
            self._gear(-drop)

    def _gear(self, z):
        """Stair head, air handling and skylights; the middle stays free (helipad, rooftop units)."""
        b, ctx, f, rng = self.b, self.ctx, self.frame, self.ctx.rng
        key = ctx.plan.facade.key
        if key in ("warehouse", "supermarket") and self.short > 4.0:
            count = max(2, int(self.long / 3.5))
            for i in range(count):
                s = -self.long + (i + 0.5) * 2.0 * self.long / count
                for d in (-self.short * 0.5, self.short * 0.5):
                    b.box(f, s - 0.7, s + 0.7, d - 1.3, d + 1.3, z, z + 0.32, STONE, back=True)
                    b.quad(f, [(s + a * 0.6, d + c * 1.2, z + 0.33) for a, c in ((-1, -1), (1, -1), (1, 1), (-1, 1))],
                           (0, 0, 1), WINDOW, (0.3, 0.2, 0.0, 0.5))
        elif ctx.plan.floors >= 3 and self.short > (8.5 if key == "hospital" else 5.5) and self.long > 5.5:
            d1 = self.short - 0.9
            b.box(f, -1.6, 1.6, d1 - 2.4, d1, z, z + 2.3, WALL, back=True)
            b.box(f, -1.75, 1.75, d1 - 2.55, d1 + 0.15, z + 2.3, z + 2.42, STONE, back=True)
            b.box(f, -0.5, 0.5, d1 - 2.44, d1 - 2.40, z, z + 2.0, TRIM, back=True)
        if ctx.plan.floors >= 2 and self.long > 5.0 and self.short > 4.0:
            # Air handling units in a row along one edge, joined by a duct.
            count, d = rng.randint(1, 3), -self.short + 1.5
            start = rng.uniform(-self.long * 0.45, 0.0)
            for i in range(count):
                s = start + i * 1.9
                b.box(f, s - 0.6, s + 0.6, d - 0.45, d + 0.45, z + 0.12, z + 0.95, TRIM, back=True)
                b.box(f, s - 0.35, s + 0.35, d - 0.30, d + 0.30, z + 0.95, z + 1.02, STONE, back=True)
            if count > 1:
                b.box(f, start, start + (count - 1) * 1.9, d + 0.45, d + 0.75, z + 0.25, z + 0.55, TRIM, back=True)

    # -- pitched --

    def _surface(self, d):
        """Height of the roof's top surface at `d` meters from the ridge."""
        return self.ridge * (1.0 - abs(d) / self.short) + ROOF_THICKNESS

    def gable(self):
        """Two roof planes with overhanging eaves, walls up to the ridge at both ends."""
        b, f, t = self.b, self.frame, ROOF_THICKNESS
        x, y = self.long + GABLE_OVERHANG, self.short + EAVE
        eave = self._surface(y)
        for side in (-1.0, 1.0):
            top = ((-x, 0.0, self.ridge + t), (x, 0.0, self.ridge + t), (x, side * y, eave), (-x, side * y, eave))
            under = tuple((s, d, z - t) for s, d, z in top)
            b.quad(f, top, (0, 0, 1), ROOF)
            b.quad(f, under, (0, 0, -1), STONE)
            b.quad(f, (top[3], top[2], under[2], under[3]), (0, side, 0), TRIM)
            for end, (i, j) in ((-1.0, (0, 3)), (1.0, (1, 2))):
                b.quad(f, (top[i], top[j], under[j], under[i]), (end, 0, 0), STONE)
        for end in (-1.0, 1.0):
            s = end * self.long
            b.quad(f, ((s, -self.short, 0.0), (s, 0.0, 0.0), (s, self.short, 0.0), (s, 0.0, self.ridge)), (end, 0, 0), WALL)
            if self.ctx.detail and self.ridge > 2.2:
                self._attic_window(end)
        if self.ctx.detail:
            b.box(f, -x, x, -0.11, 0.11, self.ridge + t - 0.05, self.ridge + t + 0.05, ROOF, back=True)
            self._gutters(x, y, eave)
            self._on_the_roof()

    def hip(self):
        """Four roof planes; the ridge is shortened at both ends."""
        b, f, t = self.b, self.frame, ROOF_THICKNESS
        inset = min(self.short, self.long * 0.9)
        ridge = self.long - inset
        y = self.short + EAVE
        eave = self._surface(y)
        x = self.long + EAVE * inset / self.short       # both slopes reach the same eave height
        peak = self.ridge + t
        for side in (-1.0, 1.0):
            b.quad(f, ((-x, side * y, eave), (x, side * y, eave), (ridge, 0.0, peak), (-ridge, 0.0, peak)), (0, 0, 1), ROOF)
            b.quad(f, ((side * x, -y, eave), (side * x, 0.0, eave), (side * x, y, eave), (side * ridge, 0.0, peak)),
                   (0, 0, 1), ROOF)
            b.quad(f, ((-x, side * y, eave - t), (x, side * y, eave - t), (x, side * y, eave), (-x, side * y, eave)),
                   (0, side, 0), TRIM)
            b.quad(f, ((side * x, -y, eave - t), (side * x, y, eave - t), (side * x, y, eave), (side * x, -y, eave)),
                   (side, 0, 0), TRIM)
        b.quad(f, ((-x, -y, eave - t), (x, -y, eave - t), (x, y, eave - t), (-x, y, eave - t)), (0, 0, -1), STONE)
        if self.ctx.detail:
            self._gutters(x, y, eave)
            self._on_the_roof(ridge)

    def sawtooth(self, tooth=6.0):
        """A factory roof: slopes with a glazed, vertical north side."""
        b, f = self.b, self.frame
        teeth = int(round(2.0 * self.long / tooth))
        if teeth < 2:
            self.gable()
            return
        height, step, y = min(2.4, self.short * 0.5), 2.0 * self.long / teeth, self.short
        for k in range(teeth):
            s0, s1 = -self.long + k * step, -self.long + (k + 1) * step
            b.quad(f, ((s0, -y, 0.0), (s1, -y, height), (s1, y, height), (s0, y, 0.0)), (0, 0, 1), ROOF)
            for side in (-y, y):
                b.quad(f, ((s0, side, 0.0), ((s0 + s1) / 2.0, side, 0.0), (s1, side, 0.0), (s1, side, height)), (0, side, 0), WALL)
            panes = max(1, round(2.0 * y / 2.2))
            for i in range(panes):
                d0, d1 = -y + 2.0 * y * i / panes, -y + 2.0 * y * (i + 1) / panes
                b.quad(f, ((s1, d0, 0.0), (s1, d1, 0.0), (s1, d1, height), (s1, d0, height)), (1, 0, 0), WINDOW,
                       (0.45, 0.15, 0.0, 0.5))
            if self.ctx.detail:
                b.box(f, s1 - 0.10, s1 + 0.12, -y - 0.08, y + 0.08, height - 0.02, height + 0.10, TRIM, back=True)

    def _gutters(self, x, y, eave):
        for d0, d1 in ((-y - 0.12, -y), (y, y + 0.12)):
            self.b.box(self.frame, -x, x, d0, d1, eave - 0.17, eave - 0.05, TRIM, back=True)

    def _attic_window(self, end):
        b, f, s = self.b, self.frame, end * self.long
        half, z0, z1 = 0.5, self.ridge * 0.16, min(self.ridge * 0.16 + 1.2, self.ridge * 0.62)
        lo, hi = sorted((s, s + end * 0.05))
        b.box(f, lo, hi, -half - 0.1, half + 0.1, z0 - 0.1, z1 + 0.1, STONE, back=True)
        b.quad(f, [(s + end * 0.055, d, z) for d, z in ((-half, z0), (half, z0), (half, z1), (-half, z1))], (end, 0, 0), WINDOW,
               (self.ctx.rng.choice((0.0, 0.7)), 1.0, 1.0, self.ctx.rng.random()))

    def _on_the_roof(self, ridge=None):
        """Chimney, and dormers on houses that are large enough."""
        b, f, rng = self.b, self.frame, self.ctx.rng
        reach = self.long if ridge is None else ridge
        if self.ctx.plan.facade.key not in ("townhouse", "cottage", "mixed_use"):
            return
        s, d = rng.choice((-1.0, 1.0)) * reach * 0.5, rng.choice((-1.0, 1.0)) * self.short * 0.22
        high = self.ridge + 0.95
        b.box(f, s - 0.40, s + 0.40, d - 0.28, d + 0.28, self._surface(abs(d) + 0.28) - 0.3, high, WALL, back=True)
        b.box(f, s - 0.48, s + 0.48, d - 0.36, d + 0.36, high, high + 0.10, STONE, back=True)
        for pot in (-0.18, 0.18):
            b.box(f, s + pot - 0.09, s + pot + 0.09, d - 0.09, d + 0.09, high + 0.10, high + 0.38, PAINT, back=True)
        if self.short < 3.2 or self.ctx.plan.facade.key == "cottage":
            return
        count = min(3, int(2.0 * reach / 4.0))
        front, half, tall = self.short * 0.66, 0.70, 1.25
        slope = self.ridge / self.short
        for i in range(count):
            s = -reach + (i + 0.5) * 2.0 * reach / count
            for side in (-1.0, 1.0):
                z0 = self._surface(front)
                back = max(0.05, front - tall / slope)
                d0, d1 = sorted((side * back, side * front))
                b.box(f, s - half, s + half, d0, d1, z0 - 0.25, z0 + tall, WALL, back=True)
                d0, d1 = sorted((side * max(0.0, back - 0.3), side * (front + 0.18)))
                b.box(f, s - half - 0.15, s + half + 0.15, d0, d1, z0 + tall, z0 + tall + 0.12, TRIM, back=True)
                d = side * (front + 0.01)
                b.quad(f, [(s + a, d, z) for a, z in ((-half + 0.14, z0 + 0.12), (half - 0.14, z0 + 0.12),
                                                      (half - 0.14, z0 + tall - 0.12), (-half + 0.14, z0 + tall - 0.12))],
                       (0, side, 0), WINDOW, (rng.choice((0.0, 0.8)), 1.0, 1.0, rng.random()))

