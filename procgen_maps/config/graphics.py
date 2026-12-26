"""Graphics quality levels: one value per Graphics panel setting.

Pure data. Fields a level leaves out keep their current value.
"""

GRAPHICS_FIELDS = (
    "facade_detail", "instancing", "lod_distance", "ground_cover", "cover_density", "cover_distance",
    "pbr_strength", "pbr_resolution", "wetness", "planar_reflections",
    "bloom_strength", "bloom_threshold", "bloom_size", "volumetric_strength",
    "grading_preset", "grading_strength", "vignette",
)

GRAPHICS_LEVELS = {
    "PERFORMANCE": dict(facade_detail="SIMPLE", ground_cover=False, lod_distance=50.0, pbr_strength=1.0, pbr_resolution="512", wetness=0.0,
                        planar_reflections=False, bloom_strength=0.3, volumetric_strength=0.0,
                        grading_preset="NATURAL", grading_strength=1.0, vignette=0.0),
    "BALANCED": dict(facade_detail="STANDARD", ground_cover=True, cover_density=1.0, cover_distance=80.0, lod_distance=140.0, pbr_strength=1.0,
                     pbr_resolution="1024", wetness=0.0, planar_reflections=True, bloom_strength=0.4,
                     volumetric_strength=0.0, grading_preset="NATURAL", grading_strength=1.0, vignette=0.15),
    "CINEMATIC": dict(facade_detail="FULL", ground_cover=True, cover_density=1.5, cover_distance=130.0, lod_distance=400.0, pbr_strength=1.0,
                      pbr_resolution="2048", wetness=0.0, planar_reflections=True, bloom_strength=0.55,
                      volumetric_strength=0.25, grading_preset="CINEMATIC", grading_strength=0.8, vignette=0.3),
    "RAIN": dict(facade_detail="STANDARD", ground_cover=True, cover_density=1.0, cover_distance=80.0, lod_distance=200.0, pbr_strength=1.0,
                 pbr_resolution="1024", wetness=0.85, planar_reflections=True, bloom_strength=0.6,
                 volumetric_strength=0.35, grading_preset="NEON_NIGHT", grading_strength=0.6, vignette=0.3),
}
