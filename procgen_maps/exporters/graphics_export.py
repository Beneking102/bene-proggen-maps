"""Textures and looks for game engines: every PBR set as PNG maps, every
color grading look as LUT.

    textures/<set>/<set>_Albedo.png              sRGB
                   <set>_Normal.png              tangent space, +Y up (Unity, glTF, Blender)
                   <set>_MetallicSmoothness.png  R metallic, A smoothness (Unity URP/HDRP Lit)
                   <set>_AO.png, <set>_Height.png
    luts/<look>.cube                             32^3, for Resolve / Unreal / Godot tooling
         <look>_LUT32.png                        1024x32 strip, Unity URP "Color Lookup"
    README.txt                                   tile sizes in meters and import settings

Pure Python + numpy (own PNG writer), so it is tested without Blender and
the files do not depend on the scene's color management.
"""
import os
import struct
import zlib

import numpy as np

from ..materials import pbr_textures
from ..rendering import grading


def png_bytes(pixels) -> bytes:
    """An 8-bit PNG of an (h, w) or (h, w, 3 or 4) array in 0..1 whose row
    0 is the bottom one (Blender's and this addon's convention)."""
    data = (np.clip(np.asarray(pixels, dtype=np.float32), 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)[::-1]
    channels = 1 if data.ndim == 2 else data.shape[2]
    height, width = data.shape[:2]
    rows = data.reshape(height, width * channels)
    # "Up" filter: neighboring rows of a texture are alike, so differences compress better.
    filtered = np.empty((height, width * channels + 1), dtype=np.uint8)
    filtered[:, 0] = 2
    filtered[0, 1:] = rows[0]
    filtered[1:, 1:] = rows[1:] - rows[:-1]

    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    header = struct.pack(">IIBBBBB", width, height, 8, {1: 0, 3: 2, 4: 6}[channels], 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(filtered.tobytes(), 5))
            + chunk(b"IEND", b""))


def texture_maps(maps) -> dict:
    """{map suffix: pixel array} of a pbr_textures.TextureSet."""
    metallic_smoothness = np.zeros((maps.size, maps.size, 4), dtype=np.float32)
    metallic_smoothness[..., 0] = maps.metallic
    metallic_smoothness[..., 3] = 1.0 - maps.roughness
    return {"Albedo": pbr_textures.linear_to_srgb(maps.albedo), "Normal": maps.normal(),
            "MetallicSmoothness": metallic_smoothness, "AO": maps.ao, "Height": maps.height}


def _write(path, data):
    with open(path, "wb") as handle:
        handle.write(data)
    return path


def _export_set(directory, name, size):
    maps = pbr_textures.build(name, size)
    folder = os.path.join(directory, "textures", name)
    os.makedirs(folder, exist_ok=True)
    files = [_write(os.path.join(folder, f"{name}_{suffix}.png"), png_bytes(pixels))
             for suffix, pixels in texture_maps(maps).items()]
    return files, f"{name:15s} {maps.meters:g} m per tile, height range {maps.depth * 100.0:g} cm"


def export_graphics(directory: str, size: int = 1024, set_names=pbr_textures.TEXTURE_SETS) -> list:
    """Write all texture sets and looks below `directory`; returns the file paths."""
    from concurrent.futures import ThreadPoolExecutor

    # numpy and zlib release the GIL, so threads really run in parallel here.
    with ThreadPoolExecutor(max_workers=max(1, min(6, (os.cpu_count() or 2) - 1))) as pool:
        results = list(pool.map(lambda name: _export_set(directory, name, size), set_names))
    written = [path for files, _note in results for path in files]
    folder = os.path.join(directory, "luts")
    os.makedirs(folder, exist_ok=True)
    for key, grade in grading.GRADES.items():
        written.append(_write(os.path.join(folder, f"{key}.cube"), grading.cube_text(grade).encode("ascii")))
        written.append(_write(os.path.join(folder, f"{key}_LUT32.png"), png_bytes(grading.strip_image(grade))))
    notes = [
        "ProcGen Maps textures and color grading looks", "",
        "Tile sizes (set the material's tiling so one repeat covers this many meters):",
        *("  " + note for _files, note in results), "",
        "Unity URP: Albedo = sRGB on; Normal = texture type Normal map; MetallicSmoothness, AO, Height = sRGB off.",
        "LUTs: sRGB off, no compression, no mipmaps, clamp; use *_LUT32.png in the Color Lookup volume override",
        "with the URP asset's LUT size set to 32 and Grading Mode set to Low Dynamic Range.", "",
    ]
    written.append(_write(os.path.join(directory, "README.txt"), "\n".join(notes).encode("utf-8")))
    return written
