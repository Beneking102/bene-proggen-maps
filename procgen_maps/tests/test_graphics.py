"""Pure-Python tests for the graphics features: PBR textures, color grading,
instancing input, foliage, reflections, sun, volumetrics and their exports."""
import json
import math
import os
import random
import struct
import zlib
from types import SimpleNamespace

import numpy as np
import pytest

from procgen_maps.assets import cover, foliage, library, scatter
from procgen_maps.config.graphics import GRAPHICS_FIELDS, GRAPHICS_LEVELS
from procgen_maps.exporters import game_export, game_materials, graphics_export
from procgen_maps.generators import landscape
from procgen_maps.generators.city import setback
from procgen_maps.materials import pbr_textures, wetness
from procgen_maps.rendering import grading, reflections, sun, volumetrics
from procgen_maps.utils.polygon import Box

SIZE = 128


# --- textures ---------------------------------------------------------------------

@pytest.mark.parametrize("name", pbr_textures.TEXTURE_SETS)
def test_texture_set_is_valid_and_deterministic(name):
    maps, again = pbr_textures.build(name, SIZE), pbr_textures.build(name, SIZE)
    for field in ("albedo", "height", "roughness", "ao"):
        values = getattr(maps, field)
        assert values.shape[:2] == (SIZE, SIZE) and values.dtype == np.float32
        assert np.isfinite(values).all() and values.min() >= 0.0 and values.max() <= 1.0
        assert np.array_equal(values, getattr(again, field))
    assert maps.meters > 0.0 and 0.0 < maps.depth < 0.5
    assert maps.albedo.std() > 0.001 and maps.height.std() > 0.001      # an actual texture, not a flat color
    normal = maps.normal() * 2.0 - 1.0
    assert np.allclose(np.linalg.norm(normal, axis=-1), 1.0, atol=1e-3) and normal[..., 2].min() > 0.0


@pytest.mark.parametrize("name", pbr_textures.TEXTURE_SETS)
def test_texture_set_tiles_without_a_seam(name):
    albedo = pbr_textures.build(name, 256).albedo.mean(axis=-1)
    for axis in (0, 1):
        steps = np.abs(np.diff(albedo, axis=axis)).mean(axis=1 - axis)
        seam = np.abs(np.take(albedo, 0, axis=axis) - np.take(albedo, -1, axis=axis)).mean()
        assert seam <= steps.max() * 1.25 + 1e-4      # the wrap-around is no sharper than the sharpest inner line


def test_unknown_texture_set_names_the_available_ones():
    with pytest.raises(KeyError, match="asphalt"):
        pbr_textures.generate("chocolate")


def test_srgb_round_trip():
    values = np.linspace(0.0, 1.0, 101, dtype=np.float32)
    assert np.allclose(pbr_textures.srgb_to_linear(pbr_textures.linear_to_srgb(values)), values, atol=1e-5)


# --- grading ----------------------------------------------------------------------

def test_neutral_grade_and_zero_strength_are_the_identity():
    colors = np.random.default_rng(1).random((50, 3))
    assert np.allclose(grading.apply(colors, grading.GRADES["NEUTRAL"]), colors, atol=1e-9)
    for key in grading.GRADES:
        assert np.allclose(grading.apply(colors, grading.blended(key, 0.0)), colors, atol=1e-9)


@pytest.mark.parametrize("key", grading.GRADES)
def test_luts_are_monotonic_on_gray_and_laid_out_for_engines(key):
    grade, size = grading.GRADES[key], 16
    table = grading.lut(grade, size)
    gray = table[np.arange(size), np.arange(size), np.arange(size)].mean(axis=-1)
    assert np.all(np.diff(gray) >= -1e-6) and table.min() >= 0.0 and table.max() <= 1.0
    lines = grading.cube_text(grade, size).splitlines()
    assert lines[1] == f"LUT_3D_SIZE {size}" and len(lines) == 2 + size ** 3
    strip = grading.strip_image(grade, size)
    assert strip.shape == (size, size * size, 3)
    assert np.allclose(strip[5, 3 * size + 7], table[3, 5, 7])     # slice = blue, row = green, column = red


# --- instancing and foliage ---------------------------------------------------------

def test_split_placements_keeps_every_placement_once():
    ids = [asset.asset_id for asset in library.ASSET_DEFS.values()]
    placements = [SimpleNamespace(asset_id=asset_id) for asset_id in ids]
    instanced, single = scatter.split_placements(placements)
    assert len(instanced) + len(single) == len(placements)
    assert {library.get_asset(p.asset_id).category for p in instanced} == set(scatter.INSTANCED_CATEGORIES)
    assert any(p.asset_id == "street_lamp" for p in single)        # lamps carry lights and stay objects


@pytest.mark.parametrize("build", [
    lambda seed: foliage.leaf_crown([(0.0, 0.0, 3.0, 1.0), (0.5, 0.0, 3.5, 0.6)], 300, 0.2, seed),
    lambda seed: foliage.conifer_crown(1.5, 5.0, 0.8, 300, seed),
    lambda seed: foliage.grass_tuft(12, 0.25, 0.1, seed),
    lambda seed: foliage.fern(7, 0.5, seed),
])
def test_foliage_is_deterministic_and_well_formed(build):
    verts, faces, normals = build("a")
    assert (verts, faces, normals) == build("a") and verts != build("b")[0]
    assert len(normals) == len(verts) and all(0 <= i < len(verts) for face in faces for i in face)
    assert all(abs(math.hypot(*n) - 1.0) < 1e-6 for n in normals)


def test_leaves_show_their_front_to_the_outside():
    verts, faces, normals = foliage.leaf_crown([(0.0, 0.0, 0.0, 1.0)], 300, 0.2, "x")
    points, normals = np.array(verts), np.array(normals)
    for face in faces:
        a, b, c = points[list(face[:3])]
        assert np.dot(np.cross(b - a, c - a), normals[face[0]]) >= -1e-9


def test_cover_shares_leave_room_for_grass():
    rest = [asset for asset in cover.COVER_ASSETS if asset.kind != "grass"]
    assert cover.COVER_ASSETS[0].kind == "grass" and 0.0 < sum(asset.share for asset in rest) < 0.5


def test_obstacle_clearance_measures_the_distance_to_every_kind():
    axis = np.arange(-20.0, 20.5, 1.0)
    clear = landscape.obstacle_clearance(axis, segments=[(-20.0, 0.0, 20.0, 0.0, 2.0)], discs=[(10.0, 10.0, 3.0)],
                                         polygons=[[(-12.0, 8.0), (-8.0, 8.0), (-8.0, 12.0), (-12.0, 12.0)]])
    at = lambda x, y: clear[int(y + 20), int(x + 20)]    # noqa: E731
    assert at(0, 0) < 0.0 and at(10, 10) < 0.0 and at(-10, 10) < 0.0
    assert at(0, 3) == pytest.approx(1.0) and at(10, 14) == pytest.approx(1.0) and at(-10, 13) == pytest.approx(1.0)
    assert clear.max() <= landscape.CLEARANCE_LIMIT


def test_road_clearance_shortcut_changes_no_result():
    rng = random.Random(3)
    roads = [tuple(rng.uniform(-100, 100) for _ in range(4)) + (rng.choice((6.0, 10.0)),) for _ in range(60)]
    for _ in range(200):
        x, y, w, h = rng.uniform(-100, 100), rng.uniform(-100, 100), rng.uniform(0, 6), rng.uniform(0, 6)
        box = Box(x, y, w, h)
        full = min(setback.rect_segment_distance((x - w, y - h, x + w, y + h), road[:4]) - road[4] / 2.0 for road in roads)
        assert setback.road_clearance(box, roads) == pytest.approx(full)


# --- reflections, sun, fog, wetness ---------------------------------------------------

def test_fit_plane_recovers_a_tilted_plane_and_its_highest_bump():
    x, y = np.meshgrid(np.arange(10.0), np.arange(10.0))
    points = np.stack((x, y, 0.1 * x - 0.05 * y + 3.0), axis=-1).reshape(-1, 3)
    center, normal, lift = reflections.fit_plane(points)
    assert lift == pytest.approx(0.0, abs=1e-9) and center[2] == pytest.approx(points[:, 2].mean())
    expected = np.array((-0.1, 0.05, 1.0))
    assert np.allclose(normal, expected / np.linalg.norm(expected))
    points[55, 2] += 0.5
    assert 0.4 < reflections.fit_plane(points)[2] < 0.5


@pytest.mark.parametrize("count, spacing", [(2, 5.0), (57, 4.0), (400, 2.5), (9, 100.0)])
def test_river_pieces_cover_the_river_without_gaps(count, spacing):
    pieces = reflections.river_pieces(count, spacing)
    assert pieces[0][0] == 0 and pieces[-1][1] == count - 1
    assert all(a[1] == b[0] and a[0] < a[1] for a, b in zip(pieces, pieces[1:]))


def test_sun_gets_stronger_and_whiter_with_height():
    assert sun.irradiance(-0.1) == (0.0, 0.0, 0.0)
    heights = [0.02, 0.1, 0.3, 0.6, 1.0, 1.5]
    light = [sun.irradiance(h) for h in heights]
    assert all(a[1] < b[1] for a, b in zip(light, light[1:]))
    assert all(a[2] / a[0] < b[2] / b[0] for a, b in zip(light, light[1:]))
    assert sun.irradiance(math.pi / 2 + 0.3) == pytest.approx(sun.irradiance(math.pi / 2 - 0.3))
    assert sun.direction(0.0, 0.0) == pytest.approx((0.0, 1.0, 0.0))
    assert math.hypot(*sun.direction(0.7, 2.4)) == pytest.approx(1.0)


def test_fog_thins_out_with_height_and_dims_the_haze():
    assert volumetrics.density_at(0.0, 0.0) == 0.0
    assert volumetrics.density_at(0.0, 1.0) > volumetrics.density_at(20.0, 1.0) > 0.0
    assert volumetrics.density_at(volumetrics.DOMAIN_HEIGHT, 1.0) < 0.01 * volumetrics.density_at(0.0, 1.0)
    assert volumetrics.haze_factor(0.0) == 1.0 and 0.0 < volumetrics.haze_factor(1.0) < 0.5


def test_more_rain_means_more_puddles():
    levels = [wetness.puddle_threshold(w) for w in (0.0, 0.3, 0.7, 1.0)]
    assert levels == sorted(levels, reverse=True) and wetness.puddle_threshold(5.0) == levels[-1]


def test_graphics_levels_only_set_known_fields():
    for level in GRAPHICS_LEVELS.values():
        assert set(level) <= set(GRAPHICS_FIELDS) and level["grading_preset"] in grading.GRADES


# --- exports --------------------------------------------------------------------------

def _decode_png(data):
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    chunks, offset = {}, 8
    while offset < len(data):
        size, kind = struct.unpack(">I4s", data[offset:offset + 8])
        body = data[offset + 8:offset + 8 + size]
        assert struct.unpack(">I", data[offset + 8 + size:offset + 12 + size])[0] == zlib.crc32(kind + body)
        chunks[kind] = body
        offset += 12 + size
    width, height, depth, color = struct.unpack(">IIBB", chunks[b"IHDR"][:10])
    channels = {0: 1, 2: 3, 6: 4}[color]
    raw = np.frombuffer(zlib.decompress(chunks[b"IDAT"]), dtype=np.uint8).reshape(height, width * channels + 1)
    assert depth == 8 and (raw[:, 0] == 2).all()
    rows = np.cumsum(raw[:, 1:].astype(np.uint64), axis=0).astype(np.uint8)      # undo the "up" filter
    return rows.reshape(height, width, channels)[::-1]


@pytest.mark.parametrize("shape", [(5, 7), (5, 7, 3), (5, 7, 4)])
def test_png_writer_round_trips(shape):
    pixels = np.random.default_rng(2).random(shape)
    decoded = _decode_png(graphics_export.png_bytes(pixels))
    assert np.array_equal(decoded.reshape(shape), (pixels.astype(np.float32) * 255.0 + 0.5).astype(np.uint8))


def test_export_graphics_writes_every_map_and_look(tmp_path):
    written = graphics_export.export_graphics(str(tmp_path), size=32, set_names=("brick", "metal"))
    assert len(written) == 2 * 5 + 2 * len(grading.GRADES) + 1
    assert all(os.path.getsize(path) > 0 for path in written)
    metal = _decode_png((tmp_path / "textures" / "metal" / "metal_MetallicSmoothness.png").read_bytes())
    assert metal[..., 0].min() == 255 and metal[..., 3].std() > 0.0
    assert "brick" in (tmp_path / "README.txt").read_text(encoding="utf-8")


def test_detail_texture_reproduces_the_shader_color():
    maps = pbr_textures.build("brick", SIZE)
    texture, gain = game_materials.detail_texture(maps.albedo, maps.ao, 0.8, gray=False)
    expected = maps.albedo / np.array(maps.mean_albedo) * (0.2 + 0.8 * maps.ao)[..., None]
    fits = expected <= gain
    assert texture.max() <= 1.0 and fits.mean() > 0.98 and np.allclose((texture * gain)[fits], expected[fits], atol=1e-4)


def test_tile_coordinates_run_level_on_walls_and_flat_on_the_ground():
    ground = game_materials.tile_coordinates([(3.0, 4.0, 9.0)], [(0.0, 0.0, 1.0)], [False])
    assert ground[0] == pytest.approx((3.0, 4.0))
    wall = game_materials.tile_coordinates([(3.0, 4.0, 0.0), (3.0, 4.0, 2.0)], [(0.0, -1.0, 0.0)] * 2, [False] * 2)
    assert wall[1][0] == pytest.approx(wall[0][0]) and wall[1][1] - wall[0][1] == pytest.approx(2.0)
    tilt = (0.0, -math.sin(0.6), math.cos(0.6))
    roof = game_materials.tile_coordinates([(0.0, 0.0, 0.0), (0.0, math.cos(0.6), math.sin(0.6))], [tilt] * 2, [True] * 2)
    assert roof[1][1] - roof[0][1] == pytest.approx(1.0)      # one meter up the slope, not one meter in plan


def test_tint_levels_stay_in_range():
    assert [game_materials.tint_level(t) for t in (-1.0, 0.0, 0.5, 1.0)] == [0, 0, 1, 2]
    assert max(game_materials.tinted((0.95, 0.5, 0.1), 2)) <= 1.0


def test_read_and_summarize_glb(tmp_path):
    document = {"nodes": [{"name": "City", "children": [1, 2]}, {"name": "House_LOD0"}, {"name": "House_col"}],
                "materials": [{"pbrMetallicRoughness": {"baseColorTexture": {"index": 0}}}, {}]}
    body = json.dumps(document).encode()
    body += b" " * (-len(body) % 4)
    path = tmp_path / "x.glb"
    path.write_bytes(struct.pack("<4sIII4s", b"glTF", 2, 20 + len(body), len(body), b"JSON") + body)
    counts = game_export.summarize_glb(game_export.read_glb(str(path)))
    assert (counts["roots"], counts["lod0"], counts["collision"], counts["materials"], counts["textured"]) == (1, 1, 1, 2, 1)
    path.write_bytes(b"not a glb file, but long enough")
    with pytest.raises(ValueError):
        game_export.read_glb(str(path))
