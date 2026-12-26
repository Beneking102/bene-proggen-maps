"""Placeholder procedural asset catalog: 12 tree variants, a street lamp, a
bench, a parked car, a sign, a rooftop utility unit, and interior furniture
(bed, table, chair, shelf, desk, counter, crate, machinery).

Each entry is a primitive-based mesh builder (cones/spheres/boxes assembled
in assets/factory.py) exposed behind the exact same `factory.spawn()` API a
future bundled `.blend` asset library would use - swapping placeholders for
real modeled assets later requires no generator-code changes. See
ARCHITECTURE.md for the rationale (real 3D modeling is art-content work, out
of scope for this codebase).
"""
from dataclasses import dataclass
from typing import Callable, Dict, List

LOD_LEVELS = ("high", "medium", "low")

_SEGMENTS_BY_DETAIL = {"high": 10, "medium": 6, "low": 4}


@dataclass(frozen=True)
class AssetDef:
    """One procedural placeholder asset: id, category, collision footprint and its mesh builder."""
    asset_id: str
    category: str            # 'tree' | 'lamp' | 'bench' | 'car' | 'traffic' | 'sign' | 'greenery' | 'street' | 'rooftop' | 'furniture'
    footprint_radius: float  # meters, used for collision placement
    builder: Callable        # (detail: str) -> dict of primitive params (see assets/factory.py)


def _tree_builder(trunk_radius, canopy_radius, height, canopy_shape, seed):
    def builder(detail: str):
        return {
            "kind": "tree",
            "trunk_radius": trunk_radius,
            "canopy_radius": canopy_radius,
            "height": height,
            "canopy_shape": canopy_shape,
            "seed": seed,
            "segments": _SEGMENTS_BY_DETAIL[detail],
            "leafy": detail == "high",    # real leaves up close, a plain volume from afar
        }
    return builder


def _lamp_builder(detail: str):
    return {"kind": "lamp", "pole_radius": 0.06, "height": 4.0, "head_radius": 0.25,
            "segments": _SEGMENTS_BY_DETAIL[detail]}


def _bench_builder(detail: str):
    return {"kind": "bench", "width": 1.4, "depth": 0.5, "height": 0.45, "detailed": detail == "high"}


def _vehicle_builder(body, driving=False):
    def builder(detail: str):
        return {"kind": "vehicle", "body": body, "driving": driving, "segments": _SEGMENTS_BY_DETAIL[detail]}
    return builder


def _sign_builder(detail: str):
    return {"kind": "sign", "pole_height": 2.2, "board_width": 0.8, "board_height": 0.5}


def _bush_builder(detail: str):
    return {"kind": "bush", "radius": 0.8, "leafy": detail == "high"}


def _hedge_builder(detail: str):
    return {"kind": "hedge", "size": (2.06, 0.62, 1.35), "leafy": detail == "high"}


def _planter_builder(detail: str):
    return {"kind": "planter", "leafy": detail == "high"}


def _street_item_builder(kind):
    return lambda detail: {"kind": kind, "segments": _SEGMENTS_BY_DETAIL[detail]}


def _rooftop_unit_builder(detail: str):
    return {"kind": "rooftop_unit", "width": 1.6, "depth": 1.2, "height": 0.9}


def _rooftop_tank_builder(detail: str):
    return {"kind": "rooftop_tank", "radius": 1.1, "height": 2.2, "leg_height": 1.0,
            "segments": _SEGMENTS_BY_DETAIL[detail]}


def _antenna_mast_builder(detail: str):
    return {"kind": "antenna_mast", "radius": 0.08, "height": 7.0, "segments": max(4, _SEGMENTS_BY_DETAIL[detail] // 2)}


def _fountain_builder(detail: str):
    return {"kind": "fountain", "base_radius": 2.2, "base_height": 0.5,
            "pillar_radius": 0.35, "pillar_height": 1.6, "segments": _SEGMENTS_BY_DETAIL[detail]}


def _bed_builder(detail: str):
    return {"kind": "bed", "width": 1.4, "length": 2.0, "height": 0.55}


def _table_builder(detail: str):
    return {"kind": "table", "width": 1.2, "length": 0.8, "height": 0.75}


def _chair_builder(detail: str):
    return {"kind": "chair", "width": 0.45, "depth": 0.45, "height": 0.9}


def _shelf_builder(detail: str):
    return {"kind": "shelf", "width": 0.8, "depth": 0.35, "height": 1.8}


def _desk_builder(detail: str):
    return {"kind": "desk", "width": 1.3, "depth": 0.65, "height": 0.75}


def _counter_builder(detail: str):
    return {"kind": "counter", "width": 2.0, "depth": 0.6, "height": 1.0}


def _crate_builder(detail: str):
    return {"kind": "crate", "size": 0.6}


def _machinery_builder(detail: str):
    return {"kind": "machinery", "width": 1.0, "depth": 1.0, "height": 1.4,
            "segments": _SEGMENTS_BY_DETAIL[detail]}


ASSET_DEFS: Dict[str, AssetDef] = {}

_CANOPY_SHAPES = ("cone", "cluster", "sphere")  # cycled across the 12 variants for visual variety

for _i in range(1, 13):
    _asset_id = f"tree_{_i:02d}"
    ASSET_DEFS[_asset_id] = AssetDef(
        asset_id=_asset_id,
        category="tree",
        footprint_radius=1.2,
        builder=_tree_builder(
            trunk_radius=0.15 + (_i % 4) * 0.03,
            canopy_radius=1.0 + (_i % 5) * 0.25,
            height=3.5 + (_i % 6) * 0.8,
            canopy_shape=_CANOPY_SHAPES[_i % 3],
            seed=_asset_id,
        ),
    )

ASSET_DEFS["street_lamp"] = AssetDef("street_lamp", "lamp", footprint_radius=0.4, builder=_lamp_builder)
ASSET_DEFS["bench"] = AssetDef("bench", "bench", footprint_radius=0.9, builder=_bench_builder)
ASSET_DEFS["parked_car"] = AssetDef("parked_car", "car", footprint_radius=2.4, builder=_vehicle_builder("sedan"))
ASSET_DEFS["parked_compact"] = AssetDef("parked_compact", "car", footprint_radius=2.1, builder=_vehicle_builder("compact"))
ASSET_DEFS["parked_estate"] = AssetDef("parked_estate", "car", footprint_radius=2.5, builder=_vehicle_builder("estate"))
ASSET_DEFS["parked_van"] = AssetDef("parked_van", "car", footprint_radius=2.8, builder=_vehicle_builder("van"))
# The same vehicles with their lights on: moving traffic (generators/city/traffic.py).
for _body, _radius in (("sedan", 2.4), ("compact", 2.1), ("estate", 2.5), ("van", 2.8), ("bus", 5.8)):
    ASSET_DEFS[f"traffic_{_body}"] = AssetDef(f"traffic_{_body}", "traffic", footprint_radius=_radius,
                                              builder=_vehicle_builder(_body, driving=True))
ASSET_DEFS["sign"] = AssetDef("sign", "sign", footprint_radius=0.5, builder=_sign_builder)
ASSET_DEFS["rooftop_unit"] = AssetDef("rooftop_unit", "rooftop", footprint_radius=1.0, builder=_rooftop_unit_builder)
ASSET_DEFS["fountain"] = AssetDef("fountain", "landmark", footprint_radius=2.6, builder=_fountain_builder)
ASSET_DEFS["rooftop_tank"] = AssetDef("rooftop_tank", "rooftop", footprint_radius=1.2, builder=_rooftop_tank_builder)
ASSET_DEFS["antenna_mast"] = AssetDef("antenna_mast", "rooftop", footprint_radius=0.3, builder=_antenna_mast_builder)

# Lot greenery and street furniture (generators/city/dressing.py).
ASSET_DEFS["bush"] = AssetDef("bush", "greenery", footprint_radius=0.75, builder=_bush_builder)
ASSET_DEFS["hedge"] = AssetDef("hedge", "greenery", footprint_radius=0.95, builder=_hedge_builder)
ASSET_DEFS["planter"] = AssetDef("planter", "street", footprint_radius=0.6, builder=_planter_builder)
ASSET_DEFS["trash_bin"] = AssetDef("trash_bin", "street", footprint_radius=0.3, builder=_street_item_builder("trash_bin"))
ASSET_DEFS["hydrant"] = AssetDef("hydrant", "street", footprint_radius=0.3, builder=_street_item_builder("hydrant"))
ASSET_DEFS["bike_rack"] = AssetDef("bike_rack", "street", footprint_radius=1.2, builder=_street_item_builder("bike_rack"))

ASSET_DEFS["furniture_bed"] = AssetDef("furniture_bed", "furniture", footprint_radius=1.2, builder=_bed_builder)
ASSET_DEFS["furniture_table"] = AssetDef("furniture_table", "furniture", footprint_radius=0.8, builder=_table_builder)
ASSET_DEFS["furniture_chair"] = AssetDef("furniture_chair", "furniture", footprint_radius=0.35, builder=_chair_builder)
ASSET_DEFS["furniture_shelf"] = AssetDef("furniture_shelf", "furniture", footprint_radius=0.5, builder=_shelf_builder)
ASSET_DEFS["furniture_desk"] = AssetDef("furniture_desk", "furniture", footprint_radius=0.7, builder=_desk_builder)
ASSET_DEFS["furniture_counter"] = AssetDef("furniture_counter", "furniture", footprint_radius=1.1,
                                           builder=_counter_builder)
ASSET_DEFS["furniture_crate"] = AssetDef("furniture_crate", "furniture", footprint_radius=0.45,
                                          builder=_crate_builder)
ASSET_DEFS["furniture_machinery"] = AssetDef("furniture_machinery", "furniture", footprint_radius=0.75,
                                              builder=_machinery_builder)

# Which furniture pieces get placed in a ground-floor interior, keyed by
# facade type (see generators/city/buildings.py's FACADE_TYPES) - not by
# raw zone name, since e.g. "shopfront" and "brick_commercial" both live in
# the commercial zone but should furnish very differently.
FURNITURE_BY_FACADE: Dict[str, List[str]] = {
    "glass_tower": ["furniture_desk", "furniture_chair", "furniture_shelf"],
    "office_block": ["furniture_desk", "furniture_chair", "furniture_shelf"],
    "brick_commercial": ["furniture_counter", "furniture_shelf"],
    "apartment_slab": ["furniture_bed", "furniture_table", "furniture_chair"],
    "apartment_tower": ["furniture_bed", "furniture_table", "furniture_chair"],
    "townhouse": ["furniture_bed", "furniture_table", "furniture_chair"],
    "cottage": ["furniture_bed", "furniture_table"],
    "shopfront": ["furniture_counter", "furniture_shelf"],
    "warehouse": ["furniture_crate", "furniture_crate", "furniture_machinery"],
    "factory_hall": ["furniture_machinery", "furniture_crate"],
    "industrial_tower": ["furniture_machinery", "furniture_crate"],
    "mixed_use": ["furniture_desk", "furniture_chair", "furniture_shelf"],
    # generators/city/special_buildings.py's unique building types
    "supermarket": ["furniture_shelf", "furniture_shelf", "furniture_counter"],
    "police_station": ["furniture_desk", "furniture_chair", "furniture_shelf"],
    "hospital": ["furniture_bed", "furniture_desk", "furniture_chair"],
    "fire_station": ["furniture_machinery", "furniture_crate"],
    "school": ["furniture_desk", "furniture_chair", "furniture_shelf"],
}


def get_asset(asset_id: str) -> AssetDef:
    """The AssetDef registered under `asset_id` (KeyError if unknown)."""
    if asset_id not in ASSET_DEFS:
        raise KeyError(f"Unknown asset id '{asset_id}'. Available: {', '.join(ASSET_DEFS)}")
    return ASSET_DEFS[asset_id]


def assets_in_category(category: str) -> List[AssetDef]:
    """Every asset id whose category matches."""
    return [a for a in ASSET_DEFS.values() if a.category == category]


def tree_asset_ids() -> List[str]:
    """The ids of all tree variants, in registration order."""
    return [a.asset_id for a in assets_in_category("tree")]


def street_tree_ids() -> List[str]:
    """The broad-leaved trees: a fir's low branches would block the sidewalk."""
    return [asset_id for asset_id in tree_asset_ids() if ASSET_DEFS[asset_id].builder("low")["canopy_shape"] != "cone"]


def parked_car_ids() -> List[str]:
    """Parked cars, the common ones listed more than once."""
    return ["parked_car", "parked_compact", "parked_estate", "parked_car", "parked_compact", "parked_estate", "parked_van"]
