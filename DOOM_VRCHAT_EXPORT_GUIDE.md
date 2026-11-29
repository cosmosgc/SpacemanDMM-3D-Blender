# SS13 map conversion: GZDoom and VRChat

Implementation specification for [SpacemanDMM-3D-Blender](https://github.com/cosmosgc/SpacemanDMM-3D-Blender).

## 1. Goals and scope

Generate recognizable, traversable SS13 stations from DMM maps and their matching source codebase. Preserve textures, mapped entities, directions, room identity, multiple decks and meaningful collision. Support three independent targets: existing Blender/GLB/web exports, GZDoom PK3, and VRChat-ready Unity scenes. Do not attempt to execute arbitrary DM gameplay code; interactions are explicit target-specific adaptations. Preserve existing output formats and launcher behavior.

This specification is based on the public README and the Doom exporter supplied in chat. Repository subdirectory browsing was unavailable, so names of new modules and interfaces below are proposals, not claims about existing implementation. Inspect the local source before refactoring. No generated map has been tested as part of this specification.

## 2. Reuse what already exists

The existing `generate_blender.py` workflow accepts `--dmm`, `--codebase`, `--output`, tile size, MAP_SWITCH selection and placement rules. Reuse its DM/DMI resolver, appearance logic, placement calculations, texture reports and mesh-building routines. The existing `placement_rules.json` supports longest-prefix matching and upright, wall, floor, underfloor and skip modes. Preserve its semantics. The existing `dmm3d/` Rust prototype is not a reason to rewrite the Python pipeline. Inspect `unity/` before adding a new Unity importer; extend existing components where possible.

Do not use `make_layout()` as the sole input to export. It is a useful navigation analysis, but the original atoms and their resolved properties are needed for both targets. Extract engine-independent functions from Blender-specific code rather than importing `bpy` into the Doom exporter. Keep the standard-library-only parser usable; optional dependencies belong to extras or target-specific tools.

## 3. Architecture

```mermaid
flowchart TD
    A[DMM and codebase] --> B[Existing parser and DM/DMI resolver]
    B --> C[Resolved world IR]
    C --> D[Navigation and collision analysis]
    C --> E[Blender mesh builder]
    C --> F[GZDoom sector and actor compiler]
    D --> F
    D --> G[Unity scene importer]
    E --> G
    E --> H[Existing GLB and web viewer]
    F --> I[PK3]
    G --> J[VRChat SDK world scene]
```

Suggested module boundaries (adapt to existing names):

```text
world_ir.py           # dataclasses, stable IDs and versioned serialization
asset_registry.py     # shared image cache, material IDs and provenance
world_builder.py      # existing parser/resolver to IR adapter
export_doom.py        # existing exporter, refactored
doom/                 # proposed package
   geometry.py
   materials.py
   actors.py
   decks.py
   validation.py
export_vrchat.py      # invoke Blender and produce Unity import bundle
unity/                # extend existing Unity project/tools
   Editor/            # importer, scene generation and validation
   Runtime/           # approved UdonSharp behaviour templates
profiles/             # target-specific defaults and fork rules
```

## 4. Shared world IR

Use tile-space coordinates (x east, y north, z up), preserve source coordinate and ordered atom index. Normalize the origin once; use transforms only at target boundaries. Use source z values and an explicit deck mapping, not a compressed enumeration when physical adjacency matters. Sparse template maps must not invent terrain for `/turf/template_noop`.

Suggested schema:

```json
{
  "schema_version": 1,
  "source": {"map": "station.dmm", "revision": "git-commit", "fork": "tg"},
  "origin": [1, 1, 1],
  "tiles": [{"xyz": [10, 20, 1], "turf": "/turf/open/floor/iron", "area": "/area/station/engineering", "kind": "walkable", "floor_material": "mat_01", "ceiling_material": "mat_02", "wall_faces": {}, "walkable": true}],
  "entities": [{"id": "10:20:1:2", "type": "/obj/machinery/vending", "name": "Vending machine", "xyz": [10,20,1], "dir": 2, "appearance": "asset_01", "placement": {"mode": "upright", "offset_tiles": [0,0,0], "height_tiles": 0}, "collision": {"kind": "box", "size_tiles": [0.7,0.7,0.9]}, "interaction": "vending", "properties": {}}],
  "assets": {"asset_01": {"icon": "icons/obj/vending.dmi", "state": "example", "dir": 2, "frame": 0, "tint": [1,1,1,1], "image": "assets/asset_01.png"}},
  "connections": [],
  "diagnostics": []
}
```

Example paths/states are illustrative. Model open space, exterior vacuum, closed walls, open floor, lattice, stairs, windows and template/no-op separately. Store physical intervals per column, not just a boolean walkability profile. Keep per-face material, orientation, ceiling presence, slab thickness and collision independently. Entity placement must include sprite pivot, pixel offsets, mount normal, footprint, dimensions, rotation and layer ordering. Preserve unresolved expressions and original map overrides. Add area metadata, spawn landmarks and explicitly linked deck transitions. Every atom must be classified as exported, intentionally skipped, proxy or unresolved, with a reason.

### Coordinates and scale

- Doom default: 64 map units per tile, 128 units between decks; player radius and height must be checked against corridors and doors. Floor at deck base, ceiling below next deck slab. Use integer tile boundaries (or exact half-tile arithmetic) to avoid cracks.
- VRChat proposed starting scale: 1.25 m per tile and 2.8 m deck spacing, independently configurable. A tile should fit a human avatar; use a test avatar and desktop/VR locomotion to tune this. These are design defaults, not official requirements.
- Blender: preserve the existing tile size option; do not assume its wall height equals target deck height.
- Unity uses Y up; explicitly test conversion from source XY/Z and Blender FBX axes. Transform directions, normals and winding consistently. Never apply axis conversion twice. Test an asymmetric north/east fixture.
- Stable IDs should depend on source map coordinate and atom order, not process-randomized hash values.

## 5. Appearance and asset pipeline

Reuse DMI decoding and inherited static appearance values. Resolve base icon/state, direction, frame, mapped overrides, tint, alpha, offsets, smoothing state and placement. Cache by source file content hash plus resolved appearance parameters. BYOND DMI direction order is S, N, E, W, SE, SW, NE, NW; frames are interleaved by direction. Use frame zero for static exports, retain frame timing for optional animations. Preserve source pixel dimensions and pivot; do not stretch everything to a square.

Bake color tint only when the target cannot represent it reliably, preserving alpha. Treat tint in a consistent color space. Generate target-specific images from shared source pixels. For walls, use face-specific mappings and smoothing; an overhead wall sprite is not automatically a good vertical texture. Add material overrides and optional replacement assets for missing side views. Use nearest-neighbor sampling or appropriate pixel-art filtering; in Unity test mipmaps and atlas padding to avoid VR shimmer. Avoid placing invisible transparent pixels into collision geometry.

Export a provenance manifest: source repo/revision, file paths, image state, direction, derived output, license/attribution. Do not redistribute codebase art without checking the relevant asset licenses and VRChat publication terms. Keep custom replacements separate.

## 6. GZDoom: correct geometry compiler

### 6.1 Why the current code fails visually

The provided `build_doom()` receives walkability, zones and vertical profiles only. `profiles[profile]` merges distinct rooms, `sector()` hardcodes floor and ceiling textures, `edge()` hardcodes wall textures and removes middle textures on shared edges, and `thing()` is called only for teleport markers, player starts and the lamp. Adding PNGs to the PK3 alone will not change anything: UDMF references and actor definitions must point to them.

### 6.2 Start with one deck

Implement a reliable single-deck mode before stacking. For each walkable tile, derive a sector signature including floor/ceiling heights and materials, light, relevant area behavior and per-deck volume properties. Flood-fill adjacent compatible cells into connected components. Do not globally merge every tile with identical textures. A boundary between different materials needs a two-sided line even when height is unchanged. Adjacent tiles with identical sector identity can omit the shared line unless it carries a trigger, portal or barrier.

Construct a canonical undirected edge table with oriented sides. For clockwise polygons, interior is on the right/front side in Doom XY. For each edge collect front and back sector plus boundary semantics. Reject more than two incident faces and inconsistent orientation. Split collinear edges consistently before merging; never leave T-junctions. Preserve holes and interior obstacles. Use explicit flags for blocking, two-sidedness and visibility. One-sided walls use middle textures; two-sided height steps use upper/lower textures where needed. Ordinary same-height openings use `-` middle texture, but grilles and windows retain a middle texture or dedicated geometry. The existing `edge()` must not automatically clear blocking or middle texture for every shared boundary.

Choose wall texture from the adjacent wall turf's exposed face, not the floor turf. Track directional offsets so neighboring tiles align. Use texture scale or pre-sized images to make 32-pixel SS13 art occupy the intended 64 Doom units. Do not alter physics scale just to change texture density. Use an explicit ceiling material (generated neutral art is acceptable if no source ceiling exists). Support sky with a sky flat and appropriate sky configuration; do not confuse exterior vacuum with ordinary open walkable rooms.

### 6.3 Stacked levels

Provide three modes:

1. `separate`: one MAPxx per deck, explicit exits/links, useful for large maps and debugging. Preserve deck identity. Inter-map travel requires explicit transition logic and valid destinations, not ordinary intra-map teleport IDs.
2. `stacked`: overlapping XY columns with solid 3D floors using special 160 (Sector_Set3DFloor).
3. `auto`: choose based on measured geometry complexity and unsupported overlap; log the selection.

For stacked mode, represent each XY column as an ordered list of free intervals and solid slabs. Use the lowest base floor and highest top ceiling for the parent sector. Generate a slab beneath each upper deck, plus solid volumes for genuinely closed/missing regions where appropriate. Do not fill a mapped open shaft or exterior air gap simply because no floor tile exists. Split sectors wherever a deck material, height, ceiling, solid interval or relevant lighting differs. Use dedicated target tags and remote, enclosed control sectors. Deduplicate only identical control volume/material/lighting behavior. Control sector floor/ceiling textures determine the rendered slab surfaces; the control line supplies side appearance according to the selected 3D-floor mode. Validate orientation and appearance in a fixture.

The supplied special 160 setup (`arg0=tag, arg1=1, arg2=0, arg3=255`) is a starting point for opaque solid floors; verify on the pinned GZDoom build and do not reuse it blindly for translucent or non-solid volumes. Validate no overlaps, no zero-thickness solids, and minimum player clearance per interval. Render each upper deck with its own floor material and each slab underside with the intended ceiling material. Reserve control geometry far outside the station and prohibit player access.

A Doom thing's UDMF `height` is relative to the sector floor, not a universal absolute Z coordinate. For stacked floors, test spawn placement against the actual engine's floor selection and actor flags. Use an explicit Z-placement strategy for upper-deck actors, and verify that actors land on the intended slab rather than the lowest deck. Add a fixture for a player start, solid prop, non-solid prop and teleport destination on each level.

### 6.4 Doors, windows and connectivity

- Airlocks: dedicated door sector for single-level geometry, activated via an appropriate use-activated linedef and door special; generate narrow geometry aligned to the doorway. For stacked overlap, use tested 3D-floor movement or a scripted model/polyobject solution; otherwise use a documented static-open fallback. Do not move an entire shared sector's ceiling.
- Windows: transparent middle texture or dedicated window geometry with blocking flags; distinguish player, monster and projectile collision where appropriate. Transparent glass should not become an open corridor.
- Tables and consoles: use model actors or dedicated geometry if top surfaces must support objects. Avoid blocking every pixel of a corridor.
- Stairs: stepped sectors with acceptable rise/run. Ladders and elevators: explicit source links with target behavior. Do not connect all disconnected zones into a teleport cycle except in optional debug exploration mode.
- Track reachable components and provide a valid start. A map with isolated rooms should report them, not invent connections.

## 7. GZDoom: textures, things and models

### 7.1 Package structure

```text
station.pk3
  maps/MAP01.wad          # MAP01, TEXTMAP, optional generated ZNODES, ENDMAP
  MAPINFO                # map definitions and DoomEdNums for ZScript actors
  ZSCRIPT                # include generated class files
  zscript/props.zs
  TEXTURES               # optional scale, offsets and composite definitions
  textures/T0000001.png
  flats/F0000001.png
  sprites/V001A0.png
  MODELDEF               # optional model associations
  models/...
  GLDEFS                 # optional dynamic lights
  docs/attribution.txt
```

Use deterministic unique resource names, conservatively eight characters for map texture references. Use four-character sprite prefixes plus valid frame/rotation suffix, detect collisions and record the name mapping. Keep textures and sprites in their correct namespaces. PNG transparency and sprite offsets must be correct. Prefer testing one sprite with a bottom-center pivot and one offset wall fixture before bulk exporting. Build nodes with a supported node builder if required; confirm GZDoom loads without prebuilt nodes before relying on runtime generation. Keep TEXTMAP as a debug artifact. Do not bundle commercial IWADs; use the user's Doom II IWAD or Freedoom 2.

### 7.2 Entity registry

For each resolved entity, select a renderer and interaction policy through longest-prefix type rules. Cache actor classes by appearance, collision and behavior signature, not by instance. Allocate DoomEd numbers deterministically in a configurable non-conflicting range; check against existing actors and engine constraints. Instances carry position, angle, height and optional IDs. The fallback actor must be visibly labeled in debug output and not silently obstruct play.

Example first-pass DECORATE actor (use DECORATE or ZScript for this class, not both):

```cpp
actor SS13VendingExample 20000
{
  Radius 20
  Height 56
  Scale 2.0
  +SOLID
  States
  {
  Spawn:
    V001 A -1
    Stop
  }
}
```

Place with `thing(x, y, height, 20000)` and include `sprites/V001A0.png` with appropriate offsets. The sample dimensions are configurable, not inferred from sprite width. A wall fixture should be wall-aligned (test supported UDMF/actor flags for the target engine) or use a thin model. Floor decals should be floor-aligned with an offset, or baked into a per-tile floor texture. Non-solid decorations must not acquire collision. Use no-gravity only where appropriate, and validate upper-floor positions. Prefer ZScript for reusable interactions; map custom classes in MAPINFO DoomEdNums. Use an explicit collision proxy for models; visual mesh shape alone does not define Doom actor collision.

| Source category | Doom representation | VRChat representation |
|---|---|---|
| Floor/wall | sectors and sidedefs | chunked textured meshes |
| Airlock | door sector or scripted door | animated prefab and collider |
| Window/grille | blocking transparent surface | frame, glass and collider |
| Vending/computer | sprite or model actor | mesh prefab, optional Udon |
| Table/bed/crate | model/sector plus collision | mesh and box colliders |
| Items | sprite actor/pickup | static prop or optional VRC Pickup |
| Sign/alarm/APC | wall sprite/model | wall-mounted mesh |
| Decals/cables | floor composite/flat sprite | decal mesh, underfloor optional |
| Lights | sector light and GLDEFS | baked/emissive lighting |
| Landmark | start/marker/trigger | spawn or semantic marker |
| Mobs | decorative or explicitly mapped actor | static prop or custom Udon behavior |

Do not automatically replace SS13 mobs with Doom enemies or all items with Doom pickups; expose separate `exploration` and `combat` policies.

### 7.3 Model generation

Start with sprites for coverage. Add authored replacement models and procedural boxes for vending machines, beds and consoles; tables use legs/top, pipes use directional straight/elbow/tee pieces. Export a format supported by the selected GZDoom version (e.g. OBJ where supported, or MD3); verify MODELDEF frame mapping, scale, orientation and skins. Blender GLB is not a drop-in Doom map or universally supported model format. Keep models lightweight and avoid converting the entire station into one actor because it would lose sector collision and editability.

### 7.4 Lighting and gameplay

Use area-based ambient defaults and mapped fixtures; clamp light levels. Dynamic lights should be optional and limited by density. Give doors and props sound/interaction only through target-specific templates. Add optional access cards, vending menus and objectives after visual fidelity. Preserve the current blockout mode for fast debugging. Include an engine smoke test and inspect in Ultimate Doom Builder/SLADE.

## 8. VRChat: proper Unity export target

VRChat worlds are Unity scenes built/uploaded via the Worlds SDK, not GLB files uploaded directly. Use Creator Companion to create a Worlds project; the official supported Unity version at writing is 2022.3.22f1. Recheck before installing or upgrading. Use the project's existing `unity/` integration as a starting point. Do not generate arbitrary YAML Unity scene files by string concatenation: use a Unity Editor importer with AssetDatabase, prefab and scene APIs.

### 8.1 Bundle contract

```text
output/<map>/files/vrchat/
  manifest.json          # schema, revision, transforms, target profile
  meshes/                # FBX per chunk or deck, named submeshes
  textures/              # atlases or standalone PNGs
  materials.json         # material IDs, shader intent, alpha, emission
  colliders.json         # simplified boxes and collision mesh references
  entities.json          # stable IDs, placement, prefab role, links
  lighting.json          # fixtures, ambient intent and bake settings
  spawns.json            # validated positions/orientations
  diagnostics.json
  attribution.txt
```

Reuse the Blender mesh builder. Prefer FBX for Unity's native mesh importer; optionally retain GLB for the browser or use a compatible editor-only glTF importer. Do not require a runtime glTF loader in VRChat. Export UVs, normals, material slot names and separate collision meshes. Generate lightmap UVs in Unity or Blender and validate charts. Export textures separately rather than relying on embedded FBX materials.

### 8.2 Unity importer

Create an editor menu such as `Tools/SS13/Import Station`. The importer should validate manifest version and paths, copy assets under `Assets/SS13Generated/<map>/`, set texture import options and material shaders, create a scene or update a generated root, and produce a validation report. Keep user-authored objects and SDK settings outside the replaceable generated root. Use stable asset paths and entity IDs so reimport does not destroy manual customization. Do not overwrite scenes or blueprints without explicit opt-in. Mark Editor code under an Editor folder or editor-only assembly.

Suggested hierarchy:

```text
StationWorld
  VRCWorld               # SDK scene descriptor and spawn references
  GeneratedStation
    Deck_01
      Chunk_00_00
        RenderMeshes
        CollisionMeshes
      Interactables
      Lights
    Deck_02
  SpawnPoints
  ManualOverrides
  WorldSystems
```

Add VRCSceneDescriptor (or the SDK VRCWorld prefab), configure valid spawn transforms, respawn height, player capacity and world settings. Use the SDK's supported components; arbitrary C# MonoBehaviours may run in the editor but cannot serve as VRChat runtime logic. Use Udon/UdonSharp for interactions. Editor scripts can construct and configure approved components and compiled behavior templates.

### 8.3 Geometry and colliders

Build chunks by deck and spatial grid (start with 16x16 or 32x32 tiles), then group by material and render mode. Do not make one GameObject per floor tile. Do not merge the entire station into a single mesh: visibility culling, lightmaps and editability suffer. Cull unseen internal faces, merge coplanar faces only where UV/material semantics survive, and keep interactables separate. Generate separate simplified collision geometry. Static floors and walls can use non-convex MeshCollider; doors and movable props should generally use box/convex colliders appropriate for their motion. No collision on decals and invisible underfloor meshes. Set Unity layers according to VRChat SDK documentation. Check floor seams, player height, stair traversal, head clearance and spawn fall-through in VR.

### 8.4 Materials and lighting

Use opaque materials where possible; cutout for hard-edge sprite art and limited transparent glass. Do not turn all sprite textures into blended transparent surfaces. Generate atlases grouped by render mode with padded UV islands; avoid combining dissimilar materials merely to reduce counts. Bake lighting for static rooms; use emissive surfaces for visible fixtures and limited realtime lights. Add light probes for moving objects and reflection probes where useful. Provide an interior station lighting profile instead of relying on a sun per deck. Ensure space skybox and exterior geometry do not expose unmodeled backs of rooms.

### 8.5 Interactions and multiplayer

Provide reusable, opt-in prefabs: airlock, elevator, ladder/teleport, vending machine, computer panel, item pickup, chair/bed station, light switch. Use UdonSharp for runtime scripts and VRC Pickup/VRC Object Sync where appropriate. Keep static props unsynchronized. For doors, synchronize compact open/closed state (and optionally transition time), handle ownership and late joiners, and drive animation locally; do not stream transforms every frame. Test two clients, ownership transfer and late joining. Avoid thousands of per-object Udon scripts; use per-room or per-system controllers where practical. No arbitrary server code or BYOND runtime is bundled. Any SS13 roleplay mechanics are a separate opt-in layer.

### 8.6 PC and Quest/Android profiles

PC-first is the recommended initial target. Add an Android/Quest profile after testing. Use the Creator Companion supported SDK versions, Android build support, and SDK platform checks. Bake lights, reduce material count and transparency, simplify geometry/colliders, limit physics and dynamic objects, compress appropriate textures per platform, and remove optional underfloor art. Preserve interactive IDs and scene logic across platform variants. Publish platform variants through the SDK under the same intended world blueprint only after validation.

Suggested internal performance targets (not SDK limits): start with 1024–2048 px atlas pages, 16–32 tile chunks, and no realtime shadows on Quest by default. Measure visible triangles, draw calls, render/physics CPU, GPU time, texture memory, lightmap memory, download size and Udon execution. Set hardware-specific budgets after profiling a representative station room and full station. Do not claim Quest support until tested on actual hardware. Use the SDK's current size/component restrictions as authoritative rather than hardcoding stale limits.

## 9. CLI and launcher

Proposed additions, not existing commands:

```powershell
python export_doom.py --dmm station.dmm --codebase C:\ss13\tg --output output --deck-mode stacked --tile-units 64 --profile exploration
python export_doom.py --dmm station.dmm --codebase C:\ss13\tg --output output --deck-mode separate --strict-assets
python export_vrchat.py --dmm station.dmm --codebase C:\ss13\tg --output output --profile pc --tile-meters 1.25 --deck-meters 2.8
```

Preserve existing options for Blender, placement rules and MAP_SWITCH. Add target checkboxes, per-target settings, codebase required for textured Doom/VRChat, strict assets flag, debug proxies toggle and preflight checks. Launcher should run Python-only Doom generation without requiring Blender unless models are requested. For VRChat, invoke Blender in background and generate the import bundle; optionally open an existing Unity project for manual SDK build. Never require credentials or automate public uploading by default. Keep cancellation and progress logging. Generate each target independently into a temporary output directory, validate, then promote successful artifacts without deleting other variants.

## 10. Validation and acceptance tests

Extend existing `python -m unittest discover -s tests`, viewer tests and Blender placement/appearance checks. Add a synthetic fixture with two floor types, wall junction, directionally asymmetric texture, tinted transparent object, two adjacent rooms, door, glass, furniture, wall APC, floor decal, hidden pipe, missing asset, two overlapping decks and a shaft. Include spawn markers on both decks. Use synthetic art to avoid redistribution issues.

- IR: count every atom; check deterministic outputs, inheritance/overrides, direction, color, placement and source provenance. Cache keys must change when source assets change.
- Doom structural: valid indices, closed sector boundaries, no duplicate or non-manifold edges, valid texture references, registered thing types, unique resource names, legal tags, positive solid intervals and player clearance. Check no unexpected disconnected regions.
- Doom runtime: load PK3 on pinned GZDoom with Freedoom/Doom II, inspect console for missing textures/unknown actors/node failures. Walk the fixture, verify two floor materials, wall orientation, sprite offsets, upper-floor actors, functional door and blocking glass. Confirm proper editor import. A subprocess launch alone is not sufficient proof of visual correctness.
- VRChat importer: Unity EditMode tests for stable reimport, transforms, material references, colliders, preservation of manual root, spawn positions and unsupported components. SDK Build & Test, desktop and VR locomotion, two-client Udon tests, Android Build & Test if supported.
- Regression: existing Blender and GLB outputs keep material, geometry and placement behavior. Compare semantic counts and rendered screenshots, not only file bytes.
- Scale: benchmark small fixture, one representative station deck and full station; record export time, peak memory, file size, sector/line/actor counts, Unity mesh/material counts and runtime performance.

### Diagnostic report

Produce per-target JSON with counts of source atoms, exported atoms by category, unresolved icon states, fallback materials, skipped types, unsupported behaviors, missing wall supports, deck transitions, unreachable zones, colliders, resource totals, warnings and source revision. Report coverage excluding explicitly skipped atoms separately from total coverage. `--strict-assets` fails on unexpected missing assets; do not silently replace a failed export with a success message.

## 11. Implementation roadmap

| Phase | Deliverable | Acceptance gate |
|---|---|---|
| 0 | Inventory existing Python/Rust/Unity code, pin target versions | Existing tests pass; no duplication of resolver |
| 1 | Shared IR and asset cache | Existing Blender export unchanged; atom accounting complete |
| 2 | Single-deck textured Doom | Two distinct floor materials, wall textures, valid editable map |
| 3 | Doom entities and collision | Visible machine, item, fixture, correct glass and door |
| 4 | Stacked decks | Correct surfaces, upper props, traversable linked decks |
| 5 | Unity import bundle and editor importer | PC world builds and can be explored |
| 6 | VRChat interactions and lighting | Door sync and late join tested; stable reimport |
| 7 | Optimization and optional Quest | Measured performance and SDK/device validation |
| 8 | Optional gameplay and model packs | Configurable, fork-specific behaviors without parser changes |

Work in small vertical slices: one room with real textures and one vending machine should work in both engines before exporting an entire station. Avoid adding complex SS13 simulation until both visual pipelines are reliable.

## 12. References and tools

- [Project README](https://github.com/cosmosgc/SpacemanDMM-3D-Blender/blob/main/README.md) — current capabilities and test commands.
- [SpacemanDMM](https://github.com/SpaceManiac/SpacemanDMM) — potential deeper DM parsing when existing static resolver is insufficient.
- [UDMF specification](https://github.com/ZDoom/gzdoom/blob/master/specs/udmf.txt) and [ZDoom extensions](https://github.com/ZDoom/gzdoom/blob/master/specs/udmf_zdoom.txt).
- [ZDoom wiki](https://zdoom.org/wiki/Main_Page) — actor, texture, 3D floor and model documentation; verify against pinned engine.
- [Ultimate Doom Builder](https://github.com/UltimateDoomBuilder/UltimateDoomBuilder), [SLADE](https://github.com/sirjuddington/SLADE), [Freedoom](https://freedoom.github.io/).
- [VRChat first world](https://creators.vrchat.com/worlds/creating-your-first-world/), [current Unity version](https://creators.vrchat.com/sdk/upgrade/current-unity-version/), [scene components](https://creators.vrchat.com/worlds/components/), [Unity layers](https://creators.vrchat.com/worlds/layers/).
- [VRChat Android optimization](https://creators.vrchat.com/platforms/android/quest-content-optimization/), [cross-platform setup](https://creators.vrchat.com/platforms/android/cross-platform-setup/), [Android build/test](https://creators.vrchat.com/platforms/android/build-test-mobile/).
- Optional tools: Pillow for image transformations if the existing decoder is insufficient, Shapely for polygon validation/merging, pytest or existing unittest for fixtures, Blender background CLI for model output. Keep optional dependencies justified and avoid replacing working components.

## Definition of done

A generated station is recognizable in first person, textured with resolved source assets, has visible and appropriately colliding entities, supports intended deck navigation, can be edited in its target tools, and reports every unsupported feature. Doom output loads in the selected engine; VRChat output imports into a supported Unity Worlds project and passes SDK validation. Public publication, full BYOND runtime fidelity and Quest support are separate milestones, not implicit promises.
