"""Tileable PBR texture sets (albedo, height, roughness, AO, normal), computed
with numpy - no image files, no downloads, no licences to track.

Pure numpy, no bpy: `materials/pbr.py` turns a set into Blender images for
the shaders, `exporters/graphics_export.py` writes the same sets as PNGs
for a game engine, and the test suite checks them directly.

Every set tiles seamlessly in both directions. The noise is synthesised in
frequency space (white noise shaped by a power-law spectrum), which is
periodic by construction and takes a few milliseconds per octave-free
field; the cellular patterns wrap their distance computation; bricks,
tiles and slabs use whole-number counts per tile.

Conventions: arrays are (size, size) or (size, size, 3) float32 with row 0
at the *bottom* of the image (Blender's pixel order, v up). `albedo` is
scene-linear. Normals are tangent space, +Y up (OpenGL - what Blender,
Unity and glTF use).
"""
import struct
import zlib
from dataclasses import dataclass
from typing import Callable, Dict, Tuple

import numpy as np

DEFAULT_SIZE = 1024


@dataclass
class TextureSet:
    """One material's maps. `meters` is the real-world edge length one tile
    covers, `depth` the height map's full range in meters."""
    name: str
    albedo: np.ndarray
    height: np.ndarray
    roughness: np.ndarray
    ao: np.ndarray
    metallic: float
    meters: float
    depth: float

    @property
    def size(self) -> int:
        """Edge length in pixels."""
        return self.height.shape[0]

    @property
    def mean_albedo(self) -> Tuple[float, float, float]:
        """Average linear color; the shaders divide by it so a texture adds
        detail to a palette color without changing its overall tone."""
        return tuple(float(c) for c in self.albedo.reshape(-1, 3).mean(axis=0))

    def normal(self) -> np.ndarray:
        """Tangent-space normal map (0..1 encoded) from the height map."""
        return normal_from_height(self.height, self.depth, self.meters)


# --- building blocks ----------------------------------------------------------

def _rng(name: str, seed: int, salt: int = 0) -> np.random.Generator:
    # crc32 instead of hash(): str hashes are randomised per process.
    return np.random.default_rng([zlib.crc32(name.encode("utf-8")), int(seed), int(salt)])


def spectral_noise(size: int, rng, beta: float = 2.0, low: float = 1.0, high: float = None,
                   stretch: Tuple[float, float] = (1.0, 1.0)) -> np.ndarray:
    """Periodic noise in 0..1 whose amplitude falls as frequency^(-beta/2)
    between `low` and `high` cycles per tile. `stretch` > 1 along an axis
    (x, y) elongates the features along it."""
    fy = np.fft.fftfreq(size)[:, None] * size * stretch[1]
    fx = np.fft.rfftfreq(size)[None, :] * size * stretch[0]
    freq = np.hypot(fx, fy)
    high = size / 2.0 if high is None else high
    with np.errstate(divide="ignore"):
        amplitude = np.where((freq >= low) & (freq <= high), freq ** (-beta / 2.0), 0.0)
    amplitude[0, 0] = 0.0
    field = np.fft.irfft2(np.fft.rfft2(rng.standard_normal((size, size))) * amplitude, s=(size, size))
    deviation = float(field.std()) or 1.0
    # +-2.5 sigma to 0..1: comparable contrast whatever the spectrum.
    return np.clip(field / (5.0 * deviation) + 0.5, 0.0, 1.0).astype(np.float32)


def blur(field: np.ndarray, radius: float) -> np.ndarray:
    """Periodic gaussian blur with a standard deviation of `radius` pixels."""
    size = field.shape[0]
    fy = np.fft.fftfreq(size)[:, None]
    fx = np.fft.rfftfreq(size)[None, :]
    kernel = np.exp(-2.0 * (np.pi * radius) ** 2 * (fx * fx + fy * fy))
    return np.fft.irfft2(np.fft.rfft2(field) * kernel, s=field.shape).astype(np.float32)


def cells(size: int, count: int, rng, jitter: float = 0.9):
    """Periodic Voronoi with `count` x `count` cells per tile. Returns
    (distance to the nearest seed, edge distance, random value per cell),
    the distances in cell widths."""
    seeds = 0.5 + (rng.random((count, count, 2)) - 0.5) * jitter
    values = rng.random((count, count))
    seeds, values = seeds.astype(np.float32), values.astype(np.float32)
    axis = ((np.arange(size) + 0.5) / size * count).astype(np.float32)
    px, py = np.meshgrid(axis, axis)
    cx, cy = np.floor(px).astype(np.int32), np.floor(py).astype(np.int32)
    first = np.full((size, size), np.inf, dtype=np.float32)
    second = np.full((size, size), np.inf, dtype=np.float32)
    value = np.zeros((size, size), dtype=np.float32)
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            ix, iy = cx + dx, cy + dy
            wrapped = seeds[iy % count, ix % count]
            distance = np.hypot(ix + wrapped[..., 0] - px, iy + wrapped[..., 1] - py)
            closer = distance < first
            second = np.where(closer, first, np.minimum(second, distance))
            value = np.where(closer, values[iy % count, ix % count], value)
            first = np.where(closer, distance, first)
    return first.astype(np.float32), ((second - first) * 0.5).astype(np.float32), value.astype(np.float32)


def smoothstep(x, lo, hi):
    """Hermite step from 0 at `lo` to 1 at `hi`."""
    t = np.clip((np.asarray(x, dtype=np.float32) - lo) / (hi - lo), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def masonry(size: int, columns: int, rows: int, joint: float, bevel: float, rng, offset: float = 0.5):
    """Running-bond blocks: (block mask 0..1 with beveled edges, random
    value per block). `joint` and `bevel` are fractions of a row's height;
    `offset` shifts every other row (rows must then be even to tile)."""
    v = (np.arange(size) + 0.5) / size * rows
    u = (np.arange(size) + 0.5) / size * columns
    row = np.floor(v).astype(np.int32)
    uu = u[None, :] + ((row % 2) * offset)[:, None]
    column = np.floor(uu).astype(np.int32) % columns
    aspect = rows / columns     # a block's width measured in row heights
    du = (0.5 - np.abs(uu - np.floor(uu) - 0.5)) * aspect
    dv = np.broadcast_to((0.5 - np.abs(v - np.floor(v) - 0.5))[:, None], du.shape)
    mask = smoothstep(np.minimum(du, dv), joint * 0.5, joint * 0.5 + bevel)
    values = rng.random((rows, columns)).astype(np.float32)
    return mask, values[np.broadcast_to(row[:, None], column.shape), column]


def ambient_occlusion(height: np.ndarray, radius: float, strength: float) -> np.ndarray:
    """Cavity AO: how far a point lies below its blurred surroundings."""
    return np.clip(1.0 - np.maximum(blur(height, radius) - height, 0.0) * strength, 0.0, 1.0).astype(np.float32)


def normal_from_height(height: np.ndarray, depth: float, meters: float) -> np.ndarray:
    """Tangent-space normal map (0..1 encoded, +Y up) of a periodic height
    field spanning `depth` meters over a tile `meters` wide."""
    pixel = meters / height.shape[0]
    dx = (np.roll(height, -1, axis=1) - np.roll(height, 1, axis=1)) * depth / (2.0 * pixel)
    dy = (np.roll(height, -1, axis=0) - np.roll(height, 1, axis=0)) * depth / (2.0 * pixel)
    normal = np.stack((-dx, -dy, np.ones_like(dx)), axis=-1)
    normal /= np.linalg.norm(normal, axis=-1, keepdims=True)
    return (normal * 0.5 + 0.5).astype(np.float32)


def _lerp(color_a, color_b, t):
    a, b = np.asarray(color_a, dtype=np.float32), np.asarray(color_b, dtype=np.float32)
    return a + (b - a) * np.asarray(t, dtype=np.float32)[..., None]


def _shade(color, factor):
    return color * np.asarray(factor, dtype=np.float32)[..., None]


def _finish(name, albedo, height, roughness, meters, depth, ao_radius=8.0, ao_strength=1.6, metallic=0.0):
    size = height.shape[0]
    ao = ambient_occlusion(height, ao_radius * size / 1024.0, ao_strength)
    return TextureSet(name, np.clip(albedo, 0.0, 1.0).astype(np.float32), np.clip(height, 0.0, 1.0).astype(np.float32),
                      np.clip(roughness, 0.02, 1.0).astype(np.float32), ao, metallic, meters, depth)


# --- the sets -------------------------------------------------------------------

def _asphalt(size, seed):
    r = lambda salt: _rng("asphalt", seed, salt)   # noqa: E731
    dist, _edge, tone = cells(size, 200, r(1))
    stones = 1.0 - smoothstep(dist, 0.15, 0.62)
    grit = spectral_noise(size, r(2), beta=0.6, low=60)
    patches = spectral_noise(size, r(3), beta=3.0, high=12)
    cracks = np.abs(spectral_noise(size, r(4), beta=2.6, high=90) - 0.5)
    crack = (1.0 - smoothstep(cracks, 0.0, 0.006)) * smoothstep(patches, 0.52, 0.68)
    height = 0.35 + stones * 0.4 * (0.5 + tone * 0.5) + (grit - 0.5) * 0.25 - crack * 0.5
    albedo = _lerp((0.040, 0.040, 0.042), (0.100, 0.098, 0.095), stones * (0.25 + tone * 0.75))
    albedo = _shade(albedo, (0.75 + patches * 0.5) * (1.0 - crack * 0.7))
    return _finish("asphalt", albedo, height, 0.92 - stones * 0.16 - (patches - 0.5) * 0.12, 3.0, 0.005)


def _concrete(size, seed):
    r = lambda salt: _rng("concrete", seed, salt)   # noqa: E731
    broad = spectral_noise(size, r(1), beta=2.6, high=60)
    fine = spectral_noise(size, r(2), beta=1.0, low=30)
    dist, _edge, tone = cells(size, 36, r(3))
    pores = (1.0 - smoothstep(dist, 0.04, 0.13)) * (tone > 0.62)
    height = 0.7 + (broad - 0.5) * 0.25 + (fine - 0.5) * 0.12 - pores * 0.55
    albedo = _lerp((0.26, 0.255, 0.245), (0.46, 0.45, 0.43), broad * 0.7 + fine * 0.3)
    return _finish("concrete", _shade(albedo, 1.0 - pores * 0.45), height, 0.78 + (fine - 0.5) * 0.2, 3.0, 0.010)


def _paving(size, seed):
    r = lambda salt: _rng("paving", seed, salt)   # noqa: E731
    mask, tone = masonry(size, 4, 4, 0.03, 0.03, r(1), offset=0.0)
    broad = spectral_noise(size, r(2), beta=2.2)
    fine = spectral_noise(size, r(3), beta=0.8, low=40)
    height = mask * (0.75 + tone * 0.08) + (fine - 0.5) * 0.10 + (broad - 0.5) * 0.10
    albedo = _shade(_lerp((0.27, 0.26, 0.245), (0.44, 0.43, 0.41), broad * 0.6 + tone * 0.4), 0.45 + mask * 0.55)
    return _finish("paving", _shade(albedo, 0.92 + fine * 0.16), height, 0.86 - mask * 0.1 + (fine - 0.5) * 0.12,
                   2.0, 0.014)


def _plaster(size, seed):
    r = lambda salt: _rng("plaster", seed, salt)   # noqa: E731
    grain = spectral_noise(size, r(1), beta=1.1, low=24)
    trowel = spectral_noise(size, r(2), beta=2.4, high=50, stretch=(0.6, 1.4))
    stains = spectral_noise(size, r(3), beta=2.8, high=20, stretch=(0.6, 2.2))
    height = 0.5 + (grain - 0.5) * 0.55 + (trowel - 0.5) * 0.4
    albedo = _shade(_lerp((0.50, 0.48, 0.44), (0.66, 0.64, 0.60), trowel), 0.90 + stains * 0.14 + (grain - 0.5) * 0.12)
    return _finish("plaster", albedo, height, 0.88 + (grain - 0.5) * 0.12, 2.5, 0.006)


def _brick(size, seed):
    r = lambda salt: _rng("brick", seed, salt)   # noqa: E731
    mask, tone = masonry(size, 8, 26, 0.17, 0.09, r(1))
    grain = spectral_noise(size, r(2), beta=1.2, low=16)
    broad = spectral_noise(size, r(3), beta=2.6, high=24)
    height = mask * (0.70 + tone * 0.18) + (grain - 0.5) * (0.12 + mask * 0.14) + 0.08
    bricks = _shade(_lerp((0.16, 0.055, 0.035), (0.42, 0.17, 0.10), tone * 0.75 + grain * 0.25), 0.8 + broad * 0.4)
    mortar = _shade(np.full((size, size, 3), (0.36, 0.34, 0.31), dtype=np.float32), 0.8 + grain * 0.35)
    albedo = mortar + (bricks - mortar) * mask[..., None]
    return _finish("brick", albedo, height, 0.90 - mask * 0.10 + (grain - 0.5) * 0.12, 2.0, 0.016)


def _roof_tiles(size, seed):
    r = lambda salt: _rng("roof_tiles", seed, salt)   # noqa: E731
    columns, rows = 8, 6
    _mask, tone = masonry(size, columns, rows, 0.04, 0.05, r(1))
    grain = spectral_noise(size, r(2), beta=1.4, low=8)
    moss = smoothstep(spectral_noise(size, r(3), beta=2.4, high=40), 0.62, 0.80)
    v = (np.arange(size) + 0.5) / size * rows
    u = (np.arange(size) + 0.5) / size * columns
    row = np.floor(v).astype(np.int32)
    across = u[None, :] + ((row % 2) * 0.5)[:, None]
    across = across - np.floor(across)
    along = np.broadcast_to((v - np.floor(v))[:, None], across.shape)
    # Each course is a row of barrels, thickest at its lower edge, where it
    # overlaps (and shadows) the course below.
    barrel = np.sqrt(np.clip(1.0 - (2.0 * across - 1.0) ** 2, 0.0, 1.0))
    height = barrel * 0.45 + (1.0 - along) * 0.45 + (grain - 0.5) * 0.08
    albedo = _shade(_lerp((0.26, 0.085, 0.045), (0.48, 0.19, 0.10), tone * 0.7 + grain * 0.3),
                    0.55 + 0.45 * smoothstep(barrel, 0.1, 0.6))
    albedo = _shade(albedo, 0.55 + 0.45 * smoothstep(1.0 - along, 0.02, 0.16))
    albedo = albedo + (np.asarray((0.09, 0.11, 0.045), dtype=np.float32) - albedo) * (moss * 0.55)[..., None]
    return _finish("roof_tiles", albedo, height, 0.82 + moss * 0.12 + (grain - 0.5) * 0.12, 2.0, 0.045)


def _gravel(size, seed):
    r = lambda salt: _rng("gravel", seed, salt)   # noqa: E731
    dist, edge, tone = cells(size, 44, r(1))
    small, _small_edge, small_tone = cells(size, 110, r(2))
    stones = np.sqrt(np.clip(1.0 - (dist / 0.72) ** 2, 0.0, 1.0)) * smoothstep(edge, 0.01, 0.12)
    base = (1.0 - smoothstep(small, 0.1, 0.7)) * 0.4
    height = np.maximum(stones * (0.55 + tone * 0.45), base)
    albedo = _lerp((0.13, 0.125, 0.12), (0.40, 0.385, 0.36), np.where(stones * 0.9 > base, tone, small_tone * 0.6))
    return _finish("gravel", _shade(albedo, 0.45 + height * 0.65), height, 0.88 - tone * 0.1, 1.6, 0.025)


def _grass(size, seed):
    r = lambda salt: _rng("grass", seed, salt)   # noqa: E731
    # Three layers of short strokes in different directions read as matted blades.
    blades = np.maximum.reduce([
        spectral_noise(size, r(1), beta=1.0, low=40, stretch=(1.0, 0.18)),
        spectral_noise(size, r(2), beta=1.0, low=40, stretch=(0.18, 1.0)),
        spectral_noise(size, r(3), beta=1.0, low=50, stretch=(0.6, 0.6)) * 0.95])
    clumps = spectral_noise(size, r(4), beta=2.2, high=40)
    dry = smoothstep(spectral_noise(size, r(5), beta=2.0, high=60), 0.60, 0.85)
    level = smoothstep(blades, 0.45, 0.95)
    height = level * 0.75 + clumps * 0.25
    albedo = _lerp((0.012, 0.040, 0.007), (0.085, 0.190, 0.035), level * 0.75 + clumps * 0.25)
    albedo = albedo + (np.asarray((0.17, 0.15, 0.06), dtype=np.float32) - albedo) * (dry * level * 0.45)[..., None]
    return _finish("grass", albedo, height, 0.95 - level * 0.18, 2.4, 0.05, ao_strength=1.2)


def _rock(size, seed):
    r = lambda salt: _rng("rock", seed, salt)   # noqa: E731
    base = spectral_noise(size, r(1), beta=2.5)
    ridges = 1.0 - np.abs(spectral_noise(size, r(2), beta=2.3, stretch=(0.7, 1.8)) - 0.5) * 2.0
    fine = spectral_noise(size, r(3), beta=1.2, low=30)
    cracks = smoothstep(ridges, 0.955, 1.0)
    height = 0.2 + base * 0.6 + (ridges - 0.8) * 0.4 + (fine - 0.5) * 0.12 - cracks * 0.35
    albedo = _shade(_lerp((0.12, 0.11, 0.10), (0.38, 0.35, 0.31), base * 0.7 + fine * 0.3), 1.0 - cracks * 0.55)
    return _finish("rock", albedo, height, 0.84 + (fine - 0.5) * 0.16, 4.0, 0.16, ao_radius=14.0)


def _bark(size, seed):
    r = lambda salt: _rng("bark", seed, salt)   # noqa: E731
    furrows = 1.0 - np.abs(spectral_noise(size, r(1), beta=1.8, low=3, high=160, stretch=(0.16, 1.0)) - 0.5) * 2.0
    fine = spectral_noise(size, r(2), beta=1.2, low=20, stretch=(0.4, 1.0))
    groove = smoothstep(furrows, 0.78, 1.0)
    height = np.clip(1.0 - groove, 0.0, 1.0) * 0.8 + fine * 0.2
    albedo = _shade(_lerp((0.035, 0.022, 0.013), (0.21, 0.145, 0.095), height), 0.8 + fine * 0.4)
    return _finish("bark", albedo, height, 0.9 + (fine - 0.5) * 0.1, 1.0, 0.03)


def _metal(size, seed):
    r = lambda salt: _rng("metal", seed, salt)   # noqa: E731
    brushed = spectral_noise(size, r(1), beta=0.8, low=8, stretch=(0.04, 1.0))
    smudges = spectral_noise(size, r(2), beta=2.6, high=30)
    height = 0.5 + (brushed - 0.5) * 0.6
    albedo = _shade(np.full((size, size, 3), (0.52, 0.53, 0.55), dtype=np.float32), 0.88 + brushed * 0.2)
    return _finish("metal", albedo, height, 0.24 + brushed * 0.14 + smudges * 0.18, 1.0, 0.0006, metallic=1.0)


def _wood(size, seed):
    r = lambda salt: _rng("wood", seed, salt)   # noqa: E731
    mask, tone = masonry(size, 2, 8, 0.03, 0.02, r(1))
    warp = spectral_noise(size, r(2), beta=2.6, high=24, stretch=(1.0, 0.2))
    v = (np.arange(size)[:, None] + 0.5) / size
    rings = 0.5 + 0.5 * np.sin((v * 40.0 + warp * 5.0 + np.floor(tone * 97.0)) * 2.0 * np.pi)
    fibre = spectral_noise(size, r(3), beta=0.9, low=20, stretch=(1.0, 0.06))
    height = mask * 0.8 + (fibre - 0.5) * 0.12 - rings * 0.05 + 0.08
    albedo = _shade(_lerp((0.17, 0.085, 0.036), (0.42, 0.24, 0.115), rings * 0.35 + fibre * 0.3 + tone * 0.35),
                    0.35 + mask * 0.65)
    return _finish("wood", albedo, height, 0.42 + fibre * 0.22 + (1.0 - mask) * 0.3, 2.0, 0.004)


def _carpet(size, seed):
    r = lambda salt: _rng("carpet", seed, salt)   # noqa: E731
    dist, _edge, tone = cells(size, 128, r(1), jitter=0.45)
    loops = 1.0 - smoothstep(dist, 0.1, 0.7)
    wear = spectral_noise(size, r(2), beta=2.8, high=12)
    seam, tile = masonry(size, 2, 2, 0.006, 0.006, r(3), offset=0.0)
    albedo = _shade(_lerp((0.030, 0.038, 0.055), (0.115, 0.135, 0.175), loops * 0.6 + tone * 0.4),
                    (0.82 + wear * 0.3 + (tile - 0.5) * 0.12) * (0.55 + seam * 0.45))
    return _finish("carpet", albedo, loops * (0.6 + tone * 0.4) * (0.4 + seam * 0.6), 0.97 - loops * 0.05, 1.0, 0.006)


def _floor_tiles(size, seed):
    r = lambda salt: _rng("floor_tiles", seed, salt)   # noqa: E731
    mask, tone = masonry(size, 4, 4, 0.012, 0.010, r(1), offset=0.0)
    dist, _edge, chip = cells(size, 80, r(2))
    chips = (1.0 - smoothstep(dist, 0.28, 0.42)) * (chip > 0.35)
    scuffs = spectral_noise(size, r(3), beta=2.2, high=80)
    base = np.full((size, size, 3), (0.50, 0.49, 0.47), dtype=np.float32)
    flakes = _lerp((0.16, 0.15, 0.15), (0.70, 0.64, 0.55), chip)
    albedo = _shade(base + (flakes - base) * chips[..., None], (0.94 + tone * 0.08) * (0.4 + mask * 0.6))
    return _finish("floor_tiles", albedo, mask * 0.9, 0.12 + scuffs * 0.22 + (1.0 - mask) * 0.5, 2.4, 0.002)


def _ceiling_tiles(size, seed):
    r = lambda salt: _rng("ceiling_tiles", seed, salt)   # noqa: E731
    mask, tone = masonry(size, 2, 2, 0.02, 0.02, r(1), offset=0.0)
    dist, _edge, pick = cells(size, 70, r(2))
    holes = (1.0 - smoothstep(dist, 0.10, 0.24)) * (pick > 0.45) * mask
    fine = spectral_noise(size, r(3), beta=1.0, low=40)
    height = 0.2 + mask * 0.7 - holes * 0.6 + (fine - 0.5) * 0.08
    albedo = _shade(np.full((size, size, 3), (0.72, 0.72, 0.70), dtype=np.float32),
                    (0.95 + tone * 0.05) * (1.0 - holes * 0.6) * (0.7 + mask * 0.3))
    return _finish("ceiling_tiles", albedo, height, 0.94 + (fine - 0.5) * 0.06, 1.2, 0.008)


_BUILDERS: Dict[str, Callable] = {
    "asphalt": _asphalt, "concrete": _concrete, "paving": _paving, "plaster": _plaster, "brick": _brick,
    "roof_tiles": _roof_tiles, "gravel": _gravel, "grass": _grass, "rock": _rock, "bark": _bark,
    "metal": _metal, "wood": _wood, "carpet": _carpet, "floor_tiles": _floor_tiles, "ceiling_tiles": _ceiling_tiles,
}
TEXTURE_SETS = tuple(_BUILDERS)
_cache: Dict[Tuple[str, int, int], TextureSet] = {}


def generate(name: str, size: int = DEFAULT_SIZE, seed: int = 0) -> TextureSet:
    """The texture set `name` (see TEXTURE_SETS) at `size` pixels. The
    same arguments always give the same pixels; results are cached."""
    if name not in _BUILDERS:
        raise KeyError(f"Unknown texture set '{name}'. Available: {', '.join(TEXTURE_SETS)}")
    key = (name, int(size), int(seed))
    if key not in _cache:
        _cache[key] = build(name, int(size), int(seed))
    return _cache[key]


def build(name: str, size: int = DEFAULT_SIZE, seed: int = 0) -> TextureSet:
    """`generate` without the cache."""
    return _BUILDERS[name](int(size), int(seed))


def clear_cache():
    """Drop the generated arrays (a 1024 px set is ~25 MB)."""
    _cache.clear()


def linear_to_srgb(values):
    """Scene-linear 0..1 to sRGB-encoded 0..1."""
    x = np.clip(np.asarray(values, dtype=np.float32), 0.0, 1.0)
    return np.where(x <= 0.0031308, x * 12.92, 1.055 * np.power(x, 1.0 / 2.4) - 0.055).astype(np.float32)


def srgb_to_linear(values):
    """sRGB-encoded 0..1 to scene-linear 0..1."""
    x = np.clip(np.asarray(values, dtype=np.float32), 0.0, 1.0)
    return np.where(x <= 0.04045, x / 12.92, np.power((x + 0.055) / 1.055, 2.4)).astype(np.float32)


def png_bytes(pixels) -> bytes:
    """(rows, columns, 3 or more) floats 0..1, first row at the bottom, as an 8 bit RGB PNG file.
    Several times faster than Blender's own packing, and as numpy and zlib release the GIL it runs on all cores."""
    height, width = pixels.shape[:2]
    rgb = (np.clip(pixels[::-1, :, :3], 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8).reshape(height, -1)
    rows = np.empty((height, 1 + width * 3), dtype=np.uint8)
    rows[:, 0] = 2                              # filter "up": every row as the difference to the one above
    rows[0, 1:] = rgb[0]
    rows[1:, 1:] = rgb[1:] - rgb[:-1]

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, 1)) + chunk(b"IEND", b""))
