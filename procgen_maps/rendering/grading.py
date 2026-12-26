"""Color grading looks as plain numbers: an ASC CDL (slope, offset, power per
channel) plus saturation and contrast.

Pure numpy, no bpy. One table feeds two consumers:

- `rendering/post.py` sets the compositor's Color Balance node from it, so
  the look shows in the viewport and in renders;
- `exporters/graphics_export.py` writes the same look as a `.cube` file and
  as the 1024x32 strip Unity's URP *Color Lookup* override takes.

The CDL runs before the view transform in Blender and after tonemapping in
URP's lookup, so the two match in mood, not to the last digit.
"""
from dataclasses import dataclass
from typing import Dict, Tuple

import numpy as np

LUMA = np.array((0.2126, 0.7152, 0.0722), dtype=np.float64)
CONTRAST_PIVOT = 0.18   # scene-linear middle grey: contrast leaves it in place

Rgb = Tuple[float, float, float]


@dataclass(frozen=True)
class Grade:
    """One look. All-default values are the identity."""
    label: str
    description: str
    slope: Rgb = (1.0, 1.0, 1.0)
    offset: Rgb = (0.0, 0.0, 0.0)
    power: Rgb = (1.0, 1.0, 1.0)
    saturation: float = 1.0
    contrast: float = 1.0


GRADES: Dict[str, Grade] = {
    "NEUTRAL": Grade("Neutral", "No grading: the plain AgX view"),
    "NATURAL": Grade("Natural", "A touch of contrast and color, slightly warm lights and cool shadows",
                     slope=(1.02, 1.0, 0.98), offset=(-0.001, 0.0, 0.0015), saturation=1.08, contrast=1.06),
    "CINEMATIC": Grade("Cinematic", "Teal shadows against orange highlights, higher contrast",
                       slope=(1.10, 1.0, 0.88), offset=(-0.004, 0.001, 0.006), power=(1.04, 1.0, 0.96),
                       saturation=1.05, contrast=1.14),
    "GOLDEN": Grade("Golden", "Warm late-afternoon light over everything",
                    slope=(1.14, 1.02, 0.80), offset=(0.001, 0.0, -0.001), saturation=1.10, contrast=1.05),
    "COLD_GARAGE": Grade("Cold Garage", "Desaturated steel blue-green: car parks, basements",
                         slope=(0.88, 1.0, 1.06), offset=(-0.001, 0.001, 0.003), saturation=0.72, contrast=1.10),
    "WARM_OFFICE": Grade("Warm Office", "Soft, friendly tungsten interior",
                         slope=(1.08, 1.01, 0.88), offset=(0.002, 0.001, 0.0), power=(0.97, 1.0, 1.03),
                         saturation=1.02, contrast=0.97),
    "SERVER_BLUE": Grade("Server Blue", "Deep blue shadows, crisp cyan lights: server rooms",
                         slope=(0.80, 0.98, 1.20), offset=(-0.002, 0.0, 0.007), saturation=0.95, contrast=1.16),
    "NEON_NIGHT": Grade("Neon Night", "Magenta and cyan pushed apart for wet night streets",
                        slope=(1.08, 0.92, 1.16), offset=(0.001, -0.002, 0.006), saturation=1.28, contrast=1.12),
}


def blended(key: str, strength: float = 1.0) -> Grade:
    """The look `key` faded toward the identity (0 = off, 1 = as designed)."""
    grade, t = GRADES[key], float(strength)

    def mix(value, neutral):
        return neutral + (value - neutral) * t

    return Grade(grade.label, grade.description, tuple(mix(v, 1.0) for v in grade.slope),
                 tuple(mix(v, 0.0) for v in grade.offset), tuple(mix(v, 1.0) for v in grade.power),
                 mix(grade.saturation, 1.0), mix(grade.contrast, 1.0))


def cdl_parameters(grade: Grade) -> Tuple[Rgb, Rgb, Rgb]:
    """(slope, offset, power) with the contrast folded in, so one CDL node
    does both: contrast is a power curve through middle grey, i.e.
    ((x * slope + offset) / pivot) ^ contrast * pivot, and the constant
    factor moves inside the power as an extra slope and offset scale."""
    power = tuple(p * grade.contrast for p in grade.power)
    factor = tuple(CONTRAST_PIVOT ** (1.0 / p - 1.0) for p in power)
    # Only the contrast part may move the pivot back; the look's own power is kept as designed.
    own = tuple(CONTRAST_PIVOT ** ((p / grade.contrast - 1.0) / p) for p in power)
    scale = tuple(f * o for f, o in zip(factor, own))
    return (tuple(s * k for s, k in zip(grade.slope, scale)),
            tuple(o * k for o, k in zip(grade.offset, scale)), power)


def apply(rgb, grade: Grade) -> np.ndarray:
    """Grade an (..., 3) array of colors: CDL first, saturation second."""
    slope, offset, power = (np.asarray(v, dtype=np.float64) for v in cdl_parameters(grade))
    graded = np.power(np.maximum(np.asarray(rgb, dtype=np.float64) * slope + offset, 0.0), power)
    luma = (graded @ LUMA)[..., None]
    return np.maximum(luma + (graded - luma) * grade.saturation, 0.0)


def lut(grade: Grade, size: int = 32) -> np.ndarray:
    """(size, size, size, 3) lookup table indexed [blue, green, red], sRGB
    in and out - what a display-referred game LUT expects."""
    from ..materials.pbr_textures import linear_to_srgb, srgb_to_linear

    axis = np.linspace(0.0, 1.0, size)
    blue, green, red = np.meshgrid(axis, axis, axis, indexing="ij")
    return linear_to_srgb(apply(srgb_to_linear(np.stack((red, green, blue), axis=-1)), grade))


def cube_text(grade: Grade, size: int = 32) -> str:
    """The look as an Adobe/Resolve `.cube` 3D LUT."""
    rows = "\n".join("%.6f %.6f %.6f" % tuple(row) for row in lut(grade, size).reshape(-1, 3))
    return f'TITLE "{grade.label}"\nLUT_3D_SIZE {size}\n{rows}\n'


def strip_image(grade: Grade, size: int = 32) -> np.ndarray:
    """(size, size * size, 3) strip with row 0 at the bottom: blue slices
    side by side, red to the right, green up - Unity URP's LUT layout."""
    return lut(grade, size).transpose(1, 0, 2, 3).reshape(size, size * size, 3)
