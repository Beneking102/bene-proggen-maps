# Changelog

All notable changes to Procgen Maps. The visual history with renders per
version is in `PROGRESSION.md`; the plans in `ROADMAP.md`.

## v0.18.0 - Natural cities (2026-12-26)

**Streets bend.** The checkerboard is gone. Five street layouts (Grid,
Uneven Grid, Organic, Radial, Own Streets) with a **Curvature** slider; blocks are
polygons of very different sizes, and crossings fit streets that meet at an
angle. New presets **Altstadt** (rings around a market square) and
**Vorstadt** (suburb).

**Draw your own city.** *Edit Streets* turns the street network into Blender
curves. Move, delete or draw streets, a main street or a river, then
generate again: loose ends snap together, crossings are found.

**Buildings on lots.** Every block is split into plots that reach a street,
and every house turns to its own street. Ten building shapes instead of
boxes: L, U, T, courtyard, forecourt, cut and rounded corners, octagon,
stepped towers. Church and town hall as new special buildings, and several
wall colors per facade type.

**Life.** Cars drive through the city without touching each other, with
lights at night. Chimney smoke, birds, wind, rain and snowfall.
**Seasons**: autumn leaves, bare trees and snow cover in winter. New clouds
that follow the light.

**Camera flights.** Orbit, flyover or following a car, as an animated
camera or as a finished MP4.

**Exports.** The game glTF has one looping clip per moving car and marks the
places for smoke. FBX carries the car animations too.

**Faster.** First Generate All: Metropole 6.2 s (was 9.4 s), Kleinstadt
3.2 s (was 7.3 s). Numbers in `OPTIMIZATION.md`.

**Fixed.** Trees beside a raised yard were buried up to a meter. Very short side
streets had no stop sign. The horizon had a dark line. Unused materials of
the previous city stayed in the file.

**Tests.** 490 unit tests (was 375), among them that moving cars never
touch; a new smoke test part `living`.

**Changed.** The same seed gives a different city than in v0.17.

**Known limits.** The road markings are the same everywhere (yellow center
line, right-hand traffic). Cars do not stop at stop signs or lights; their
paths are checked against each other for the first four minutes. Rain,
smoke and birds exist in Blender only.

## v0.17.0 - Design and speed (2026-12-26)

**Buildings** are modelled instead of boxes with painted windows: recessed
panes with frames, sills, shutters, balconies, cornices, piers, shop fronts,
lobbies, garage gates, eaves, dormers, skylights (`generators/city/facade.py`).
Rooms behind the glass are drawn by the window shader. A new **Facades**
setting (Simple, Standard, Full) belongs to the quality levels.

**Streets.** Lane lines, stop lines and zebra crossings are geometry with
worn white and yellow paint, so they are in the glTF and FBX too. The asphalt
has repairs, cracks, manholes and drains. Crossings are one surface that
shares its edges with the streets: the ledge across the road is gone.

**Greenery and street furniture.** Hedges, bushes, planters, bike racks,
bins, hydrants, gardens and groves on empty lots; lantern-style lamps, trees
with branches, round speed signs.

**Faster.** Metropole: first generate 9.4 s (was 14.2 s), again 4.2 s (was
8.6 s), with twice the geometry. FBX export of a Dorf: 4 s (was 3 minutes).
The game glTF shares one collider mesh per kind of prop (Kleinstadt: 2,048
meshes, was 7,352). Numbers in `OPTIMIZATION.md`.

**Fixed.** Props beside a building's leveled ground hovered or sank; they
now stand on the visible surface, and Validate Map measures against it.
The fire station's sign hung across its gates. Colliders and LOD boxes no
longer include eaves and awnings.

**Tests.** 375 unit tests (was 324). The smoke test checks road paint and
crossings; all six parts in parallel take 76 s (was 5 minutes).

**Known limits.** The first generate of a session still spends about 4 s on
textures. The windows' painted rooms exist in Blender only; the game export
gets plain glass. Blender 4.x is covered by CI only, which has not run yet.

## v0.16.0 - Graphics (2026-12-26)

**Six graphics features**, all in the new **Graphics** panel with four
quality levels (Performance, Balanced, Cinematic, Rain):

- **Procedural instancing.** All trees, cars and benches are one Geometry
  Nodes object with distance-based detail, plus instanced ground cover
  (grass, ferns, flowers) that keeps clear of roads, houses and water.
  New leaf, conifer and grass meshes.
- **PBR textures.** Tileable texture sets (color, normal, roughness,
  height, ambient occlusion) computed with numpy at 512 to 2048 px - still
  no image files in the add-on.
- **Planar reflections** for the river and wet roads in EEVEE; Cycles
  traces them anyway. A wetness slider adds puddles.
- **Emissive bloom**, **color grading** (seven looks, vignette) in the
  compositor, for Blender 4.x and 5.x.
- **Volumetric light**: a height fog that the lamps and the sun light up.

**Exports.** The game glTF carries real textured materials instead of flat
gray. A new export writes the texture maps and the looks as LUTs (`.cube`
and strip PNG) for Unity, Godot or Unreal.

**Fixed.** Street lamps lit nothing at night (the light sat inside the lamp
head). Lamp posts glowed and tree trunks were half green (faces got the
wrong material). Bridge decks covered the road. Brown roofs and schools were
always white (the color ramp's default stop hid the last color). EEVEE had
no direct sunlight. Clearing a Metropole before a regenerate took about two
minutes. Day exposures are lower: sunlit grays no longer burn out to white.

**Changed.** Defaults: day exposure -3.9 EV (was -2.7), lamps 350 W (was
1200 W, but they were not visible). Presets saved with v0.15 keep their own
values. The first generate computes the textures and takes longer for small
maps (numbers in `OPTIMIZATION.md`).

**Tests.** 324 unit tests (was 257). The smoke test can run in parts:
`-- --parts=core,graphics,gltf,exports,fbx,render`.

**Known limits.** Road markings exist only in the shader and are missing in
the glTF. FBX is still slow. Blender 4.x is covered by CI only.

## v0.15.0 - Polish and release (2026-11-24)

**Landscape.** The countryside outside the city is a patchwork instead of
a pale plain: field cells with their own tone (meadow greens, a dark
crop, ripening barley, golden stubble, ploughed earth), dark hedgerow
lines on the field borders with trees along them, and the forest ring
grouped into woods with a humus floor exactly under the trees. All of
it comes from one pure-numpy module (`generators/landscape.py`) that
both the terrain shader (via per-vertex attributes) and the prop
planner read, so ground and vegetation agree. The map no longer ends in
a cliff against a grey void: a horizon skirt slopes down from the
terrain edge into a flat far ground that fades into the haze, and the
sky's below-horizon band, the haze colour and that ground meet in one
tone. The aerial-perspective haze is scene-referred bright now (it used
to fade distant things to a *dark* grey), the day exposure is -2.7 EV,
the ground palette is darker and more saturated. Country roads have a
grass verge (terrain material) sloping into the ground instead of a
vertical asphalt skirt, so they no longer look like they float with a
black outline.

**UI/UX.** Panels reorganised into Generate / Lighting / Custom Presets
/ Showcase Render / Export / Validate & Stats sub-panels; every property
has a tooltip; a "last message" line under Generate All; timed stage
lines in the system console while a city generates. Custom presets:
save/load/delete the whole panel state as JSON files in Blender's user
config folder (`config/user_presets.py`), with an "open folder" button.
Every operator reports failures as one clean error message (traceback in
the console) instead of a Python traceback popup; Generate All skips the
terrain when Terrain is off; exports refuse politely when nothing is
generated.

**Audit.** Docstrings on every public function and class, unused
imports removed, the horizon left out of the game export / SVG / stats /
showcase framing. New tests: `test_landscape.py`, `test_user_presets.py`,
the forest-ring clump rules; the smoke test checks the landscape
attributes, the horizon, the custom-preset round trip and that the GLB
leaves the horizon out.

**Release.** README rewritten (hero image, feature overview, install,
quick start), this changelog, release zip via
`procgen_maps/scripts/package_release.py`, preview stills (1280x720) and
a 10 s flyover video in `docs/progression/` (the full-size golden-hour
and night hero stills are pending).

## v0.14.0 - World, dungeon, game export

- Game-engine glTF export: City / Terrain / Dungeon hierarchy, box and
  trimesh colliders, `_LOD0`/`_LOD1` groups, navmesh-friendly walkable
  meshes, Godot or Unity naming; the scene is restored afterwards.
- Dungeon: crypt / cave / castle themes, doors with lintels, two to four
  stacked levels joined by staircases, wall torches and a fill light per
  room; `validate_dungeon` fuzzed over 50 seeds x 3 themes.
- World: terrain biomes (meadow, forest floor, rock on slopes, snow on
  real peaks), a country road from the city to the map edge with a
  village of cottages along it.
- Bridges read as bridges (post railings, fascia, arched soffit); slim
  balcony railings.

## v0.13.0 - City visuals

- Night windows planned per floor and per apartment (lit runs, warm or
  cool, dark floors) via per-face mesh attributes on one shared window
  material.
- Facade and roof variety: balconies, awnings and sign boards, hip and
  sawtooth roofs, rooftop tanks and masts.
- Parks with path crosses, fountains, benches and lamps; paved plazas.
- A meandering river with sloped banks and bridges; nothing is planned in
  the water and the validator checks it.
- The road-bed lip along sidewalks is gone (shallower bed plus a skirt).

## v0.12.0 - Performance and scale

- The whole street network is one mesh object (-700 objects on a
  Metropole); road width and lanes are per-face attributes.
- The terrain is sunk under every street corridor so no ground pokes
  through the asphalt (`terrain_above_roads` in Validate Map).
- Sidewalk corner pieces at every crossing and bend.
- A profile table per preset in `OPTIMIZATION.md`; a progress cursor
  while a city generates.

## v0.11.0 - Correctness and robustness

- Project-wide placement audit (buildings, roads, sidewalks, props,
  signs, parking lots, special buildings) with a regression test per
  bug; parked cars clear of junctions, lamps off the crossings.
- Determinism of every generator pinned by a 50 seeds x 4 presets fuzz
  test over the pure-Python planner plus the validator.
- Regenerate without leaks (no orphan datablocks), clean unregister,
  seed 0 / huge seeds, city without terrain, terrain without city.
- The **Validate Map** operator.

## v0.10.0 - CI fixed, 3.4x faster Metropole, a city that looks like one

- Cycles CPU showcase renders so CI can render; deterministic seeds.
- numpy terrain build, scalar fbm fast path, cheaper night mode.
- Real window columns, a connected irregular-grid layout, sidewalks and
  curbs, road markings, setbacks, an edge forest, weathered facades,
  parapets, grass/rock terrain, haze, AgX exposure, lighting presets,
  dungeon halls; showcase stills and the first flyover video.

Earlier versions (v0.1 - v0.9) are described in `PROGRESSION.md`.
