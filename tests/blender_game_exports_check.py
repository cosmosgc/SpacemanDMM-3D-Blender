"""Blender integration: generate game packages, reimport FBX, verify scale and decks."""

from collections import Counter, defaultdict
import json
from pathlib import Path
import sys
import tempfile
import zipfile

import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dmm import parse_dmm
from export_doom import export_doom
from export_vrchat import export_vrchat
from gameplay import make_layout
from generate_blender import build_level, new_collection
from source_assets import DmiInfo, DmiState


def stats():
    return defaultdict(int, dmi_files=set(), light_fixtures=set(),
                       fallback_types=Counter(), fallback_object_types=Counter(),
                       placement_counts=Counter(), skipped_types=Counter(),
                       unmounted_types=Counter())


with tempfile.TemporaryDirectory() as folder:
    output = Path(folder)
    image = bpy.data.images.new("Game export atlas", width=32, height=32)
    image.pixels.foreach_set([1, 1, 1, 1] * (32 * 32))
    image.filepath_raw = str(output / "test.png")
    image.file_format = "PNG"
    image.save()
    info = DmiInfo(Path(image.filepath_raw), 32, 32, 32, 32, {"": DmiState("", 1, 1, 0)})
    class Assets:
        def properties(self, path):
            return {"color": "#52B4E9"} if path.startswith("/obj") else {}
        def turf_texture(self, path, icon, state):
            return info, ""
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete()
    cells = parse_dmm(Path(__file__).parent / "fixtures" / "gameplay.dmm").cells
    layout = make_layout(cells)
    root = new_collection(bpy.context.scene.collection, "Game fixture")
    for index, z in enumerate(layout.levels):
        build_level([cell for cell in cells if cell.z == z], 1, index * 4, *layout.origin,
                    new_collection(root, f"Z-level {z}"), Assets(), stats(), {}, None)
    before_objects = set(bpy.data.objects)
    before_locations = {obj.name: tuple(obj.location) for obj in root.all_objects}
    path = export_vrchat(root, layout, output / "vrchat", "Game fixture")
    assert set(bpy.data.objects) == before_objects, "Game export must clean up staging objects"
    assert before_locations == {obj.name: tuple(obj.location) for obj in root.all_objects}
    with zipfile.ZipFile(path) as archive:
        assert "Assets/SS13Maps/Editor/SS13MapImporter.cs" in archive.namelist()
        assert "Assets/SS13Maps/Scripts/SS13FloorPortal.cs" in archive.namelist()
        assert "Assets/SS13Maps/Shaders/SS13PixelSurface.shader" in archive.namelist()
    manifest = json.loads((output / "vrchat/Assets/SS13Maps/Game_fixture/gameplay.json").read_text())
    assert manifest["metersPerTile"] == 2
    assert manifest["levelHeight"] == 4
    assert len(manifest["zones"]) == 4
    assert manifest["colliders"] > 0
    assert all((output / "vrchat/Assets/SS13Maps/Game_fixture" / material["texture"]).is_file()
               for material in manifest["materials"] if material["texture"])
    # Import the actual FBX to verify exporter units, marker positions, floors,
    # and collision heights rather than just checking the manifest.
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete()
    bpy.ops.import_scene.fbx(filepath=str(output / "vrchat/Assets/SS13Maps/Game_fixture/Map.fbx"))
    bpy.context.view_layer.update()
    for zone in layout.zones:
        obj = bpy.data.objects[zone.spawn_name]
        expected = Vector(((zone.spawn[0] - layout.origin[0]) * 2,
                           (zone.spawn[1] - layout.origin[1]) * 2, zone.level_index * 4 + 0.05))
        assert (obj.matrix_world.translation - expected).length < 0.001, (obj.name, obj.matrix_world.translation, expected)
    floors = [obj for obj in bpy.data.objects if obj.name.startswith("SS13_Collision_Floor")]
    heights = {round(max((obj.matrix_world @ vertex.co).z for vertex in obj.data.vertices), 3) for obj in floors}
    assert heights == {0, 4, 8}, heights
    # Check the deliberate hole at (3,3) on the bottom deck is not covered.
    hole = Vector((4, 4, 0))
    for obj in floors:
        points = [obj.matrix_world @ vertex.co for vertex in obj.data.vertices]
        if abs(max(p.z for p in points)) < 0.001:
            assert not (min(p.x for p in points) < hole.x < max(p.x for p in points)
                        and min(p.y for p in points) < hole.y < max(p.y for p in points))
    doom = export_doom(layout, output / "doom", "fixture")
    assert doom.is_file()
    print("PASS: three-deck Doom/VRChat packages, safe island spawns, portals, FBX round-trip meters, "
          "floor collision at 0/4/8 m, unfilled holes, PNG assets, and non-destructive staging cleanup")
