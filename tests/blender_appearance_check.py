"""Integration: DMM/DM -> Blender geometry/materials -> saved blend and GLB."""

from collections import Counter, defaultdict
import json
from pathlib import Path
import struct
import sys
import tempfile
import zlib

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from appearance import linear_rgba
from dmm import parse_dmm_text
from generate_blender import MeshBuilder, build_level, install_entity_batches
from source_assets import CodebaseAssets


def stats():
    return defaultdict(int, dmi_files=set(), light_fixtures=set(),
                       fallback_types=Counter(), fallback_object_types=Counter(),
                       placement_counts=Counter(), skipped_types=Counter(),
                       unmounted_types=Counter())


def signature(root):
    """Compare world-space corners, UVs, material assignments, and normals."""
    result = Counter()
    for obj in root.all_objects:
        if obj.type != "MESH":
            continue
        uv = obj.data.uv_layers.active.data
        for face in obj.data.polygons:
            corners = tuple(
                (tuple(round(v, 5) for v in (obj.matrix_world @ obj.data.vertices[obj.data.loops[i].vertex_index].co)),
                 tuple(round(v, 5) for v in uv[i].uv))
                for i in face.loop_indices
            )
            result[(corners, obj.data.materials[face.material_index].name,
                    tuple(round(v, 5) for v in face.normal))] += 1
    return result


with tempfile.TemporaryDirectory() as folder:
    root = Path(folder)
    # A real PNG/DMI atlas with four directional frames, no external game assets.
    image = bpy.data.images.new("Appearance atlas", width=32, height=128)
    image.filepath_raw = str(root / "test.dmi")
    image.file_format = "PNG"
    image.save()
    png = Path(image.filepath_raw).read_bytes()
    description = b'Description\0# BEGIN DMI\nwidth = 32\nheight = 32\nstate = "test"\ndirs = 4\nframes = 1\n# END DMI'
    chunk = b"tEXt" + description
    (root / "test.dmi").write_bytes(png[:-12] + struct.pack(">I", len(description)) + chunk
                                  + struct.pack(">I", zlib.crc32(chunk)) + png[-12:])
    bpy.data.images.remove(image)
    (root / "tgstation.dme").write_text('#include "test.dm"')
    (root / "test.dm").write_text('''/turf/open/floor
\ticon = 'test.dmi'
\ticon_state = "test"
\tdir = EAST
\tcolor = "#808080"
/obj/structure/sign
\ticon = 'test.dmi'
\ticon_state = "test"
\tcolor = "#ff0000"
/obj/structure/sign/blue
\tcolor = "#0000ff"
/obj/machinery/door
\ticon = 'test.dmi'
\ticon_state = "test"
''')
    cells = parse_dmm_text('''"a" = (
/obj/structure/sign{color = "#00ff00"; alpha = 128},
/obj/structure/sign/blue,
/obj/machinery/door{color = "#ffff00"},
/turf/open/floor{dir = NORTH},
/area/test)
"b" = (/turf/template_noop,/area/test)
"c" = (/obj/structure/sign,/turf/template_noop,/area/test)
"d" = (/turf/open/floor{color = null},/area/test)
"e" = (/turf/open/floor/north{dir = WEST},/area/test)
(1,1,1) = {"
abcde
"}
''').cells
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete()
    assets = CodebaseAssets(root)
    high = bpy.data.collections.new("High fidelity")
    bpy.context.scene.collection.children.link(high)
    batches = defaultdict(MeshBuilder)
    result = stats()
    build_level(cells, 1, 0, 1, 1, high, assets, result, {}, batches)
    bpy.context.view_layer.update()
    assert result["noop_turfs_skipped"] == 2
    assert result["textured_turfs"] == 3
    assert result["tinted_turfs"] == 2
    assert result["tinted_objects"] == 4
    assert result["translucent_objects"] == 1
    assert not result.get("unresolved_appearance")
    floors = next(obj for obj in high.all_objects if obj.name.startswith("Floor tiles"))
    assert len(floors.data.polygons) == 3, "No-op tiles must not create phantom floors"
    uvs = floors.data.uv_layers.active.data
    assert tuple(uvs[0].uv) == (0, 0.5), "Mapped NORTH must use the second atlas frame"
    assert tuple(uvs[4].uv) == (0, 0.25), "Inherited EAST must use the third atlas frame"
    assert tuple(uvs[8].uv) == (0, 0), "Explicit WEST must override a north-named turf"
    signs = [obj for obj in high.all_objects if obj.get("DMM type", "").startswith("/obj/structure/sign")]
    assert len(signs) == 3, "Objects on a no-op turf must survive"
    assert len({obj.data for obj in signs}) == 3, "Differently tinted instances must not share the wrong mesh"
    translucent = next(obj for obj in signs if obj["DMM tint RGBA"][3] < 1)
    assert abs(translucent["DMM tint RGBA"][3] - 128 / 255) < 1e-6
    expected = signature(high)
    install_entity_batches(batches)
    bpy.context.view_layer.update()
    assert signature(high) == expected, "Batched geometry/UV/materials must match editable objects"
    fast = bpy.data.collections.new("Performance only")
    bpy.context.scene.collection.children.link(fast)
    fast_batches = defaultdict(MeshBuilder)
    build_level(cells, 1, 0, 1, 1, fast, assets, stats(), {}, fast_batches, performance_only=True)
    install_entity_batches(fast_batches)
    bpy.context.view_layer.update()
    assert signature(fast) == expected, "Performance-only must preserve appearances too"
    bpy.ops.wm.save_as_mainfile(filepath=str(root / "appearance.blend"))
    bpy.ops.wm.open_mainfile(filepath=str(root / "appearance.blend"))
    assert any(image.packed_file for image in bpy.data.images), "Textures must remain packed after reopening"
    bpy.ops.export_scene.gltf(filepath=str(root / "appearance.glb"), export_format="GLB")
    glb = (root / "appearance.glb").read_bytes()
    length, kind = struct.unpack_from("<I4s", glb, 12)
    assert kind == b"JSON"
    data = json.loads(glb[20:20 + length])
    materials = data["materials"]
    factors = [(m, m.get("pbrMetallicRoughness", {}).get("baseColorFactor", [1, 1, 1, 1])) for m in materials]
    assert any(f[:3] == [0, 1, 0] and abs(f[3] - 128 / 255) < 1e-5 and m.get("alphaMode") == "BLEND"
               for m, f in factors), factors
    assert any(f[:3] == [0, 0, 1] for _, f in factors), factors
    assert any(f[:3] == [1, 1, 0] for _, f in factors), factors
    gray = linear_rgba((128 / 255,) * 3 + (1,))[0]
    assert any(all(abs(c - gray) < 1e-5 for c in f[:3]) for _, f in factors), factors
    print("PASS: mapped/inherited turf directions; no-op terrain; inherited/overridden tint and opacity; "
          "editable/batched/fast material, UV and normal parity; packed blend reload; GLB color factors and alpha")
