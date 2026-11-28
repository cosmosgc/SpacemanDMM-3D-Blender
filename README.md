# SpacemanDMM Blender 3D Maps

https://cosmosgc.github.io/SpacemanDMM-3D-Blender/

Turn Space Station 13 `.dmm` maps into textured, editable 3D blockouts in Blender,
and publish the exported GLBs with a static browser viewer (for example on GitHub
Pages). It reads the map and the game codebase directly; it does not depend on
Statbus or Renderbus.

## Requirements

- Python 3.10+ (for parsing and tests)
- Blender 3.6+ (for generating `.blend` and `.glb` files)

On Windows, run `install_dependencies.bat` to install missing Python/Blender
requirements through `winget`. The project has no pip packages; it uses Python's
standard library. Blender and Python can also be installed manually. The browser
viewer needs an internet connection to load Three.js from jsDelivr.

## Generate a map

### Desktop map picker

On Windows, launch the UI with:

```powershell
python launcher.py
```

Or double-click `run_launcher.bat`.

It scans `<codebase>\_maps` for `.dmm` files, supports filtering, lets you choose
Blender and output-root paths, and streams the exporter log. Blender is
auto-detected from `PATH` or `C:\Program Files\Blender Foundation`; set
`SS13_CODEBASE` to pre-fill the codebase field. Every path and dropdown choice is
remembered between runs, so the defaults are only used on the first launch.
Choose **Performance only (fast)** under **Blender files** to build the
batched map directly without regenerating existing high-fidelity files. Choose
**Both versions** if you need both sets of files.
For high-fidelity exports, **Organize by** keeps each z-level and type
collection and optionally splits its terrain and entities into subcollections
by **Area** (the DMM area path) or **Chunk** (32 × 32 tiles by default).
**Chunk size (tiles)** changes that size and is saved between sessions.
**Placement rules** selects a JSON file for codebase-specific placement exceptions
(defaults to `placement_rules.json` in this project).
The map tree shows source size, source modification time, and available exports
with their latest modification time. **GLB files** independently selects
high fidelity, performance, both, or none. The default matches **Blender files**.
Any unselected files are left in place. The progress bar shows export stages
and elapsed time, not an estimated time remaining.
Use **Cancel generation** to stop Blender during a run. Files already saved
remain in the output folder.

### Command line

From the repository root, pass a `.dmm` file, its codebase, and an output root:

```powershell
blender --background --factory-startup --python-exit-code 1 --python generate_blender.py -- `
  --dmm "C:\ss13\codebase\_maps\loopstation\loopstation.dmm" `
  --codebase "C:\ss13\codebase" `
  --output "output"
```

`--dmm` and `--codebase` are required. Files are placed under
`<output-root>/<map-name>/files/`, e.g. `output\loopstation\files\`.
That folder contains the Blender project, GLB export, and texture-resolution report.
`--tile-size` sets the width, depth, and wall height of each game tile (default:
1 Blender unit), preserving square wall textures.
The resolver defaults to the second (`map`) argument of `MAP_SWITCH`, matching
map-preview behavior; use `--map-switch compile` to select the first argument.
Use `--performance-mode` to also create separate `<map>.performance.blend` and
`<map>.performance.glb` copies. These build entity batches by collection to reduce
object and draw-call overhead; the standard high-fidelity files remain unchanged.
Use `--performance-only` instead to build just the optimized copies, with no
intermediate individual entity objects. Existing standard exports are not touched.
Pass `--glb high`, `--glb performance`, or `--glb both` to select GLBs independently
of the Blender files, or `--glb none` (`--no-glb`) to skip them.
Use `--organize-by area` or `--organize-by chunk` to subdivide the high-fidelity
scene, and `--chunk-size N` to change the chunk dimensions. The performance
version is still batched by type and z-level.
The exporter prints separate timings for asset indexing, scene building, and saving.

## Game exports (Doom and VRChat)

The same map can also be exported as a traversable game map. Choose
**Game exports** in the launcher, or pass `--game-target` on the command line:

```powershell
blender --background --factory-startup --python-exit-code 1 --python generate_blender.py -- `
  --dmm "C:\ss13\codebase\_maps\loopstation\loopstation.dmm" `
  --codebase "C:\ss13\codebase" `
  --output "output" `
  --game-target both
```

`--game-target` accepts `none` (default), `doom`, `vrchat`, or `both`. Doom
generation is pure Python; VRChat generation uses the Blender scene that the same
run already builds. Both targets are written next to the normal export:

```text
output/<map>/
  doom/
    <map>.pk3          # GZDoom/Zandronum package (root-level MAP01.wad)
    gameplay.json      # zones, spawns, decks, sectors, 3D-floor slabs
    diagnostics.json   # per-object outcomes, fallbacks, unsupported features
    provenance.json    # source revision, DMI/state/frame/direction, resource hashes
    TEXTMAP.txt        # editable UDMF text for debugging
    README.txt
  vrchat/
    <map>.vrchat.zip   # Unity-ready bundle
    Assets/SS13Maps/...  # same bundle, unzipped for dropping into a project
    README.txt
  files/               # existing Blender/GLB export
```

### Doom

Choose **Doom only (Python)** in the launcher to export without Blender, or run:

```powershell
python export_doom.py --dmm "C:\ss13\codebase\_maps\station.dmm" `
  --codebase "C:\ss13\codebase" --output "output\station\doom" `
  --placement-rules placement_rules.json --debug-portals
```

`--map-switch map|compile` matches the Blender resolver. `--strict-assets` rejects
missing art, state fallbacks and unsupported appearance expressions. Omitting
`--codebase` preserves the generated-texture blockout mode.

The PK3 is a textured exploration map. Load it with a Doom II-compatible IWAD:

```powershell
gzdoom -iwad doom2.wad -file "output\loopstation\doom\loopstation.pk3" +map MAP01
```

`D:\Games\Doom` installations work too; the tested engine is Zandronum 3.1. The
map lump is stored as a root-level `MAP01.wad` because Zandronum does not scan the
`maps/` folder inside PK3s. Resolved DMI art supplies floors, walls and props;
ceilings use neutral generated art. Floors include composited decals and exposed
floor fixtures. Native prop aspect ratios, tint, opacity, mapped direction and
placement offsets are preserved.

DMI **animation frames, frame delays, rewind and directional views** are exported:
props use DECORATE state sequences and 1/8-view Doom sprites (4-direction source
art repeats its nearest view at diagonals). Floors/walls use ANIMDEFS; animated
decals and flooring retain their independent timelines in composited textures.
Timing is quantized to Doom's 35 Hz clock. Finite prop loops are retained; finite
surface loops and movement-only state limitations are reported. Only the resolved
icon state plays: switching to unrelated states through DM gameplay is not simulated.
Resource naming is deterministic and sprites have valid bottom-center PNG pivots.
The source parser retains every ordered atom and its original overrides, including
unsupported expressions and mob types. Diagnostics account for each atom; the DMI
catalog also records unused states and movement variants instead of discarding their
metadata. Global object opacity uses actor alpha, while source pixel alpha is retained.

Multiple source z-levels are kept: each deck becomes a solid 3D floor above the
deck below it, with per-deck floor materials and open shafts retained. Source Z
identities and their compact 128-unit deck mapping are recorded in the reports.
Only **debug travel lamps** (`--debug-portals`, or `--doom-debug-portals` in the
Blender CLI) connect every disconnected area in a cycle. Face a lamp and press
**Use**. Without this opt-in, isolated regions are reported rather than inventing
connections. `--start-zone N` selects an initial region from `gameplay.json`.
Spawns avoid walls, void and solid prop proxies; upper destinations use Z-aware
teleports.
Solid glass and furniture also participate in region analysis, so a proxy blocking
a narrow corridor produces separate reported regions.

Not reproduced: SS13 mobs, machinery logic, objectives, and closed-door behavior.
Airlocks use a static-open fallback. Windows/grilles have solid full-tile actor
proxies; tables, closets, vending machines and computers use explicit smaller
collision proxies. Other decorations are non-solid. Directional window geometry
and wall-aligned fixture rendering remain approximations, listed in diagnostics.
Walls currently stretch source overhead art vertically and use the lowest
resolved wall art along stacked boundaries. Separate-map decks, source-linked
elevators/stairs and interactive doors are not implemented.

PK3 publication is staged so a failed package write retains the previous export.
Source artwork attribution and revision are included under `docs/`. Open the PK3
in Ultimate Doom Builder or SLADE for further editing (editor import still needs
manual validation).

### VRChat

VRChat worlds are Unity projects built with the Worlds SDK, so the exporter emits
an import bundle rather than uploading anything:

1. Create a **Worlds** project with the VRChat Creator Companion.
2. Extract `<map>.vrchat.zip` into the project, or copy the `Assets/SS13Maps`
   folder from the `vrchat/` output directory.
3. Run **Tools → SS13 Maps → Build VRChat scene** and choose the station's `gameplay.json`.
    The editor importer creates materials, collision, spawn markers and a scene
    descriptor, saving a new scene under `Assets/SS13Maps/<map>/`.
4. Open the generated scene, review the world settings, and use
   **Build & Test** from the SDK.

The bundle contains one FBX (`Map.fbx`), per-material PNG atlases, material
metadata, spawn/portal markers, separate floor/wall/window collision, UdonSharp
travel and fall-recovery scripts, and double-sided opaque/cutout/transparent
shaders. Decks are stacked at 4 m by default and tiles are 2 m; change them with
`--vrchat-tile-meters` (minimum 1.5) and `--vrchat-level-height` (minimum 2.5 and
tile width + 0.3). Inter-floor travel uses the generated portal markers; the
exporter does not invent elevators or door animations.

The FBX, scale, collision heights and package layout are verified by the Blender
check below. The generated Unity scripts and an actual SDK Build & Test must be
validated inside a Unity Worlds project; this repository cannot run Unity.

### Game-export checks

```powershell
python -m unittest discover -s tests
python tests/doom_runtime_fixture.py --output "<temporary fixture directory>" --start-zone 0
blender --background --factory-startup --python-exit-code 1 --python tests/blender_game_exports_check.py
```

The Blender check builds a three-deck fixture, reimports the FBX, and checks deck
spacing, collision at 0/4/8 m, floor holes, packaged assets and staging cleanup.
The Doom fixture generates its own art: two floor materials, animated directional
machines, tinted items, wall fixtures, glass/table proxies and a shaft across three
decks. Regenerate with `--start-zone 1` or `2` to inspect upper-deck spawning. Load
`fixture-<N>/dmi_fixture.pk3` and manually check walking, glass, travel lamps,
animation and directional views.

## Browser map viewer

Serve this folder over HTTP and open `index.html`, e.g.
`python -m http.server 8000` then `http://localhost:8000/`. The viewer reads
`output/maps.json` and loads the selected map's GLB. The exporter refreshes
that map index after each run. All paths are relative, so the same folder works
from any subpath of a static host. Orbit/zoom/pan are available by default. **Walk
mode** starts on station flooring: WASD moves, Shift sprints, and Space jumps.
**Fly mode** uses WASD and mouse look with no gravity or collision; hold Shift
to boost, Space to rise, or Q to descend. Esc releases the mouse in either mode.
Walk mode lazily indexes floor and wall geometry with three-mesh-bvh; the viewer
releases the previous map's resources when changing map or quality.
The **Performance mode** checkbox loads a separate optimized GLB when available;
it reflects the selected map's available exports and is disabled when there is
only one quality. Downloads show byte progress, and failed requests can be retried.
Use **Orbit** to return from first-person controls, **Top view** for an overhead
layout, and **Reset** to reframe the map. Camera framing adapts to the viewport.
**Copy link** shares the selected map and quality through `?map=…&quality=…`;
if clipboard access is unavailable, a selected URL field appears for manual copying.
On touch screens, use one finger to orbit and two fingers to zoom or pan.
Serve the page over HTTP (rather than opening it as a `file://` URL) so the
browser can fetch the map index and GLB files. Three.js is loaded from jsDelivr.

## Publish on GitHub Pages

The viewer and `output/maps.json` use relative URLs, so the repository can be
served directly by GitHub Pages:

1. Export the maps you want to publish with **GLB files** set to **Performance
   only** (smaller downloads) or **Both versions**.
2. Commit `index.html`, `viewer_resources.js`, `viewer_loading.js`, and `output/` — the map index, each
   map's `*.glb`, and its `.blend` project. The viewer only downloads the GLB;
   the Blender file is there so visitors can inspect or edit the scene.
3. In the repository settings, set Pages to deploy from the branch root.

Each tracked map adds its Blender project (about 10–30 MB) and GLB (about
15–45 MB) to the repository and every clone, so remove unneeded exports from
`output/` before committing. Keep individual files under GitHub's 100 MB limit.
Git LFS can move the `.blend` files out of the main history, but GitHub Pages
does not serve LFS objects, so keep the GLBs as regular files if you publish
them. Blender's `.blend1`/`.blend2` autosaves stay ignored.

To find candidate maps:

```powershell
Get-ChildItem "C:\ss13\codebase\_maps" -Filter *.dmm -Recurse
```

## What it generates

- One floor surface per open turf, UV-mapped to its real DMI icon/state.
- Raised, DMI-textured blocks for closed turfs/walls.
- Walls use type-specific DMI sprites, honor mapped `icon` and `icon_state`
  overrides, and select connected junction frames when available.
- Turf textures use their mapped or inherited `dir`, so directional flooring and
  wall sprites select the correct DMI frame.
- Static `color` and `alpha` are preserved on terrain, sprites, doors, windows,
  and fallback geometry. Supported colors are hex (`#RGB`, `#RGBA`, `#RRGGBB`,
  `#RRGGBBAA`) and literal `rgb(r,g,b[,a])`; `color = null` resets an inherited
  tint. Color alpha multiplies the atom's 0–255 alpha. Shared sprite meshes and
  materials are separated by appearance in both editable and batched exports.
- `/turf/template_noop` tiles produce no terrain: they represent unchanged
  underlying turf in a map template. Objects placed on them are still exported.
- A selectable collection hierarchy per z-level: `Space`, `Floors`, `Plating`,
  `Asteroid`, `Walls`, and `Entities` (`Doors`, `Windows`, `Tables`, `Machines`,
  `Objects`, `Wall Fixtures`, `Floor Fixtures`, `Floor surfaces`), plus `Underfloor`
  and `Proxy Geometry`.
- Each mapped entity is an individual Blender object named after its in-game
  display name (including mapped name overrides), followed by variant/coordinates,
  rather than just suffixes like `hidden layer2`. Its full name, DMM path,
  direction, placement rule, and wall-contact status are stored as custom properties.
  Use **High fidelity** or **Both versions** for individually selectable entities.
  Performance meshes are merged and cannot expose individual entity names.
- Doors are upright slabs (with DMI
  textures where available); windows and glass doors use solid frames with
  translucent panes. These are static models, oriented from mapped directions
  where available. Other resolved sprites are transparent planes, and unresolved
  sprites use labeled proxy geometry. Identical sprites
  share mesh data; make the mesh single-user before editing one instance's vertices.
- Optional performance copies join entities by collection to reduce object count.
  They are separate from the default high-fidelity project with individually
  selectable entities and metadata.
- `Proxy Geometry` starts hidden in the viewport; enable it in the Outliner if
  you want to inspect fallback boxes.
- Hidden pipes, cables, ducts, and disposal pipes are horizontal below floor level
  in `Underfloor`; hide `Floors` and `Plating` to inspect them. Pipe network
  layers 1–5 occupy distinct depths. Exposed pipes, gas filters, pumps, vents,
  and scrubbers are horizontal surface fixtures.
- Lattice, lattice catwalks, other catwalks, and grating are horizontal
  `Floor surfaces`, also recognized by browser walk-mode collision.
- Decals, holopads, tables, conveyors, and shuttle engine footprints sit on the
  ground. Portable canisters, shuttle computers, and ordinary standing objects
  remain upright; matching is by type family rather than words like `engine`.
- Air/fire alarms, intercoms, APCs, posters, signs, wallpapers, wall lights, status
  displays, and telescreens attach to nearby wall faces. A fixture mapped inside
  a wall is moved to an exposed face. Directional helpers and mapped pixel offsets
  choose the mounting side; the sprite faces out into the room.
- Overlapping floor sprites are separated vertically; upright and wall-mounted
  sprites are separated along their surface normal to avoid coplanar flickering.
- A sun, one area light per z-level, point lights for mapped light fixtures, and
  an orthographic overview camera.

The icon/state resolver reads `tgstation.dme` includes, indexes direct appearance
fields on `/turf` and `/obj` type declarations, inherits icon settings along the
DM type path, then reads DMI's embedded PNG metadata to locate the sprite in its
atlas. This follows the same asset source used by Renderbus/SpacemanDMM: the
codebase's `.dmi` files, rather than a remote texture service.

This is still a blockout, not a full BYOND appearance renderer. Dynamic icon
states, full BYOND smoothing rules, runtime overlays/transforms, and accurate 3D
object models are not reconstructed. Static names, icon/state overrides, direction,
and pixel offsets are resolved; wall-normal offsets are snapped to wall contact.
Missing turf icons use fallback colors; check
`<map>.textures.json` for missing types. The Rust prototype in `dmm3d/` informed
the object proxies and wall-face culling, while this app keeps Blender as the
native scene builder and textured GLB exporter.

The texture report also includes tinted/translucent object and turf counts,
`noop_turfs_skipped`, and `unresolved_appearance` for unsupported color/alpha
constants or expressions. These retain the untinted/full-opacity fallback;
DM runtime color matrices, animations, and expressions are not executed.
Editable objects expose their resolved sRGB color/opacity as **DMM tint RGBA**.
Regenerate exports to apply conversion changes to existing Blender/GLB files.

## Fixing a codebase-specific placement

Edit `placement_rules.json` or choose a different file in the launcher:

```json
{
  "/obj/machinery/custom_screen": {
    "mode": "wall",
    "label": "Wall screen"
  },
  "/obj/structure/custom_pad": {
    "mode": "floor"
  },
  "/obj/machinery/custom_screen/small": {
    "mode": "wall",
    "height": 0.25,
    "scale": 0.5
  }
}
```

These paths are examples—use the entity's **DMM type** custom property. The longest
matching type prefix wins, including its descendants. Supported modes are
`wall`, `floor`, `underfloor`, `upright`, and `skip`. `height` is the sprite's bottom
height in tiles; `scale` multiplies its original DMI dimensions. `label` changes
its Outliner display name. CLI: `--placement-rules path/to/rules.json`.

After changing rules or updating the exporter, regenerate the desired Blender/GLB
variants. Existing exports do not change automatically. In `<map>.textures.json`,
inspect `placement_counts`, `wall_mounts_without_support`, `skipped_types`, and
`fallback_object_types` to find cases needing attention. A wall fixture with no
adjacent supporting wall retains its requested edge placement and is reported;
the exporter does not invent a distant wall.

## Parser tests

The parser has no third-party Python dependencies:

```powershell
python -m unittest discover -s tests
node --test tests/test_viewer_*.mjs
```

For actual Blender geometry checks (wall contact, horizontal networks, floor
surfaces, face normals, and matching high-fidelity/performance geometry):

```powershell
blender --background --factory-startup --python-exit-code 1 --python tests/blender_placement_check.py
blender --background --factory-startup --python-exit-code 1 --python tests/blender_appearance_check.py
```

The appearance check builds its own DMI/DM/DMM fixture, compares geometry, UVs,
normals and material assignments across editable/batched/performance-only scenes,
reopens a packed `.blend`, and checks the exported GLB's color and alpha factors.
