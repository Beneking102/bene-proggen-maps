"""City archetype presets: Metropole, Kleinstadt, Dorf, Industrial, Altstadt, Vorstadt."""
from dataclasses import dataclass
from typing import Dict, Tuple


@dataclass(frozen=True)
class CityPreset:
    """Static tuning parameters for one city archetype."""

    name: str
    radius: float                        # city footprint radius, meters
    block_size: float                    # average block edge length, meters
    layout_mode: str                     # 'grid', 'raster', 'organic', 'radial' or 'custom' (generators.city.layout)
    building_height_range: Tuple[float, float]  # (min, max) meters
    building_floor_height: float
    density: float                       # 0..1, fraction of lots that get a building
    zone_ratios: Dict[str, float]        # residential/commercial/industrial/park, sums to ~1.0
    street_width_arterial: float
    street_width_local: float
    prop_density: float                  # 0..1, relative density of lamps/benches/trees/signs
    cars_enabled: bool
    night_mode_default: bool
    seed: int = 0
    water: str = "river"                 # 'river' (bridged; a ring canal in 'radial' cities) or 'none'
    curvature: float = 0.0               # 0..1, how far streets swing away from straight lines
    lot_width: float = 18.0              # meters of street front per lot; commercial and industrial lots are wider
    openness: float = 0.4                # 0 = closed rows at the sidewalk ... 1 = detached houses with gardens
    outskirts: bool = True               # country road to the map edge with a hamlet along it
    traffic: float = 0.5                 # 0..1, how busy the moving traffic is (0 = none)


PRESETS: Dict[str, CityPreset] = {
    "METROPOLE": CityPreset(
        name="Metropole",
        radius=400.0,
        block_size=82.0,
        layout_mode="organic",
        curvature=0.6,
        lot_width=25.0,
        openness=0.05,
        building_height_range=(15.0, 120.0),
        building_floor_height=3.5,
        density=0.95,
        zone_ratios={"residential": 0.36, "commercial": 0.42, "industrial": 0.1, "park": 0.12},
        street_width_arterial=14.0,
        street_width_local=7.0,
        prop_density=0.9,
        cars_enabled=True,
        night_mode_default=True,
        seed=1,
        traffic=0.8,
    ),
    "KLEINSTADT": CityPreset(
        name="Kleinstadt",
        radius=220.0,
        block_size=58.0,
        layout_mode="organic",
        curvature=0.8,
        lot_width=16.0,
        openness=0.35,
        building_height_range=(4.0, 20.0),
        building_floor_height=3.0,
        density=0.88,
        zone_ratios={"residential": 0.58, "commercial": 0.22, "industrial": 0.08, "park": 0.12},
        street_width_arterial=10.0,
        street_width_local=6.0,
        prop_density=0.6,
        cars_enabled=True,
        night_mode_default=False,
        seed=2,
        traffic=0.5,
    ),
    "DORF": CityPreset(
        name="Dorf",
        radius=130.0,
        block_size=52.0,
        layout_mode="organic",
        curvature=1.0,
        lot_width=19.0,
        openness=0.9,
        building_height_range=(3.0, 8.0),
        building_floor_height=2.8,
        density=0.65,
        zone_ratios={"residential": 0.75, "commercial": 0.1, "industrial": 0.05, "park": 0.1},
        street_width_arterial=7.0,
        street_width_local=4.5,
        prop_density=0.35,
        cars_enabled=False,
        night_mode_default=False,
        seed=3,
        traffic=0.2,
    ),
    "INDUSTRIAL": CityPreset(
        name="Industrial",
        radius=270.0,
        block_size=84.0,
        layout_mode="raster",
        curvature=0.1,
        lot_width=26.0,
        openness=0.3,
        building_height_range=(6.0, 25.0),
        building_floor_height=4.5,
        density=0.85,
        zone_ratios={"residential": 0.1, "commercial": 0.1, "industrial": 0.72, "park": 0.08},
        street_width_arterial=12.0,
        street_width_local=8.0,
        prop_density=0.3,
        cars_enabled=True,
        night_mode_default=True,
        seed=4,
        traffic=0.45,
    ),
    "ALTSTADT": CityPreset(
        name="Altstadt",
        radius=210.0,
        block_size=52.0,
        layout_mode="radial",
        curvature=0.5,
        lot_width=12.0,
        openness=0.0,
        building_height_range=(6.0, 17.0),
        building_floor_height=3.1,
        density=0.96,
        zone_ratios={"residential": 0.55, "commercial": 0.35, "industrial": 0.0, "park": 0.1},
        street_width_arterial=8.0,
        street_width_local=5.5,
        prop_density=0.55,
        cars_enabled=True,
        night_mode_default=False,
        seed=5,
        traffic=0.25,
    ),
    "VORSTADT": CityPreset(
        name="Vorstadt",
        radius=240.0,
        block_size=68.0,
        layout_mode="organic",
        curvature=1.0,
        lot_width=20.0,
        openness=1.0,
        building_height_range=(3.0, 9.0),
        building_floor_height=2.9,
        density=0.9,
        zone_ratios={"residential": 0.84, "commercial": 0.06, "industrial": 0.0, "park": 0.1},
        street_width_arterial=9.0,
        street_width_local=6.0,
        prop_density=0.7,
        cars_enabled=True,
        night_mode_default=False,
        seed=6,
        water="none",
        traffic=0.35,
    ),
}


def get_preset(key: str) -> CityPreset:
    """Look up a preset by key (case-insensitive)."""
    normalized = key.upper()
    if normalized not in PRESETS:
        raise KeyError(f"Unknown preset '{key}'. Available: {', '.join(PRESETS)}")
    return PRESETS[normalized]
