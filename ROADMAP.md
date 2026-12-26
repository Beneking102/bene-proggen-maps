# Roadmap

Where Procgen Maps is heading over the next releases. Each version has one
theme; every version ships with a green `pytest` + headless Blender smoke
test, a regression test for every bug it fixes, and a `PROGRESSION.md`
entry with renders. Order and scope may shift, but the themes are fixed.

## v0.11 - Correctness and robustness (shipped)

- Project-wide placement audit: overlaps between every object class
  (buildings, roads, sidewalks, props, signs, parking lots, special
  buildings), ground contact on terrain, floating/buried parts, z-fighting.
- Determinism of every generator (terrain, city, dungeon) pinned by a
  multi-seed fuzz test (50 seeds x 4 presets, pure Python) that also runs
  the validator over every plan.
- Regenerate without leaks: no orphan meshes/materials/collections after
  regenerating terrain, city or dungeon; clean unregister.
- Edge cases: seed 0 and huge seeds, city without terrain, terrain without
  city, city-only regenerate on an existing terrain.
- New **Validate Map** operator: reports overlaps, props/signs on the
  asphalt, disconnected streets, floating/buried objects and orphan
  datablocks for the current scene.

## v0.12 - Performance and scale (shipped)

- [x] Terrain under roads: the ground can no longer poke through the
  asphalt or sidewalks (road bed sunk into the terrain mesh, checked by
  `terrain_above_roads` in Validate Map and the smoke test).
- [x] Sidewalk corner pieces at every crossing, T-junction and bend.
- [x] Fewer objects: the whole street network is one mesh object (road
  width/lanes as per-face attributes).
- [x] Profile every preset (OPTIMIZATION.md); progress cursor while
  Generate City runs.
- [ ] Metropole (terrain + city) under 4 s - at ~5 s; needs a
  per-block building builder (buildings are ~80% of the time).
- [ ] Buildings merged per block, props via Geometry Nodes instancing.
- [ ] Large-map mode (chunked generation), runtime-budget tests, memory
  measurements.

## v0.13 - City visuals (shipped)

- [x] Night windows: contiguous lit apartments/floors instead of a
  checkerboard, warm and cool light temperatures, dark floors.
- [x] More facade and roof variety: balconies on the residential types,
  awnings and sign boards over shop entrances, hip and sawtooth roofs,
  rooftop tanks and masts.
- [x] Parks with paths, benches and lamps; paved plazas.
- [x] Water: a river with sloped banks and bridges (deck, railings, pier),
  validator rules for it. Not done: a lake option.
- [x] The road-bed "lip" along the sidewalks is gone (shallower bed at the
  sidewalk edge plus a sidewalk skirt).
- [ ] Street trees: already there since v0.10; no new street furniture
  beyond park benches/lamps this round.
- [ ] Metropole under 4 s (carried over from v0.12; see OPTIMIZATION.md).

## v0.14 - World, dungeon, game export (shipped)

- [x] Game-engine glTF export (`exporters/game_export.py`): a
  City/Terrain/Dungeon hierarchy, box colliders for buildings and props
  and trimesh colliders for ground/streets/dungeon rooms in Godot
  (`-col`/`-colonly`/`-navmesh`) or Unity (`_col`, `Collision` group)
  naming, `_LOD0`/`_LOD1` groups for buildings and prop instances, a
  navmesh-friendly `Ground_Walkable` (downsampled terrain + streets +
  park paths) and `Dungeon_Walkable` mesh. Options in the Export panel;
  the smoke test re-imports the GLB and checks the result.
- [x] Dungeon: crypt / cave / castle themes (materials, sarcophagi,
  boulders, banners), doors with lintels in every doorway, two stacked
  levels joined by a staircase through the floor, wall torches plus a dim
  fill light per room; `validate_dungeon` fuzzed over 50 seeds x 3 themes.
- [x] World: meadow / forest-floor / rock / snow biomes in the terrain
  shader (distance from the city, slope, a per-terrain snow line), a
  country road from the city's edge to the map edge (no sidewalks, an
  asphalt skirt) with a small village of cottages along it - all part of
  the street graph / building plans, so Validate Map covers them.
- [x] Bridges read as bridges (post railings on a low parapet, deck
  fascia, arched soffit); balcony railings are light and slim.
- [ ] Not done: MSFT_lod extension (separate LOD objects only), convex
  hull colliders (boxes only), a lake, more than one country road.
- [ ] Metropole under 4 s (carried over; see OPTIMIZATION.md).

## v0.15 - Polish and release (shipped)

- [x] Landscape: field patchwork with hedgerows, woods in clumps with
  their floor under the trees, a horizon skirt instead of a cliff
  against a grey void, scene-referred haze, grass verges on country
  roads (`generators/landscape.py`, terrain attributes).
- [x] UI/UX pass: sub-panels per concern, tooltips on every property,
  a last-message line, timed console stages, clean error reports.
- [x] Custom presets saved/loaded as JSON in the user config folder.
- [x] Audit: docstrings on every public function/class, unused code and
  imports removed, new regression tests, smoke test extended.
- [x] Release: README overhaul with hero image, CHANGELOG.md, release
  zip script, release-notes draft; hero stills and a flyover video.
- [ ] Not done: Metropole under 4 s (the woods and hedgerows add ~3-5 k
  tree instances; a Geometry Nodes scatter would make them free - see
  OPTIMIZATION.md), MSFT_lod, convex colliders, a lake.

## v0.16 - Graphics

- [x] Procedural instancing: one Geometry Nodes object for all trees, cars
  and benches, instanced ground cover, detail by distance.
- [x] PBR textures, planar reflections, emissive bloom, volumetric light,
  color grading; four quality levels.
- [x] Textured materials in the game glTF; texture maps and LUTs as files.
- [ ] Not done then: road markings in the glTF and a faster FBX export
  (both in v0.17), Metropole under 4 s.

## v0.17 - Design and speed

- [x] Modelled facades, roofs and ground floors with three detail levels.
- [x] Road markings as geometry, seamless crossings, asphalt details.
- [x] Hedges, bushes, planters, bins, hydrants, bike racks, gardens.
- [x] Faster planning and building, FBX export in seconds.
- [ ] Not done: painted rooms behind the windows in the game export,
  Metropole under 4 s (4.2 s from the second generate on).

## v0.18 - Natural cities (this release)

- [x] Bent streets in five layouts, polygonal blocks, lots, two new presets.
- [x] Streets and river drawn or edited by hand as curves.
- [x] Ten building shapes, church and town hall, several wall colors.
- [x] Moving traffic, smoke, birds, wind, rain, snow, seasons, clouds.
- [x] Camera flights and video; car animations in glTF and FBX.
- [ ] Not done: cars that obey stop signs and lights, regional road
  markings, Metropole under 4 s (4.5 s from the second generate on).

## Later

- Pedestrians; trams or a railway.
- Per-block building meshes and faster prop planning for the Metropole.
- A lake option, more than one country road, roads between villages.
- Interior floors for more building types; more special buildings.
