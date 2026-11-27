"""Blender -> Unity/VRChat source package with dedicated collision and deck portals."""

import json
import math
from pathlib import Path
import re
import shutil
import zipfile

import bpy
from mathutils import Matrix

from gameplay import rectangles


def gamma_color(color):
    return [12.92 * v if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055 for v in color[:3]] + [color[3]]


def export_vrchat(root, layout, output, name, tile_size=1, source_level_gap=4,
                  tile_meters=2, level_height=4):
    if not all(math.isfinite(v) and v > 0 for v in (tile_size, source_level_gap, tile_meters, level_height)):
        raise ValueError("VRChat dimensions must be finite positive numbers")
    if tile_meters < 1.5 or level_height < max(2.5, tile_meters + 0.3):
        raise ValueError("VRChat needs tiles >= 1.5 m and deck spacing >= max(2.5 m, tile width + 0.3 m)")
    # The directory key is distinct from the display name, and safe in Unity asset paths.
    asset_name = re.sub(r"[^A-Za-z0-9_-]", "_", name) or "Map"
    output = Path(output)
    assets_root = output / "Assets" / "SS13Maps"
    folder = assets_root / asset_name
    (folder / "Textures").mkdir(parents=True, exist_ok=True)
    staging = bpy.data.collections.new("SS13 VRChat export staging")
    bpy.context.scene.collection.children.link(staging)
    originals = list(bpy.context.selected_objects)
    active = bpy.context.view_layer.objects.active
    created_meshes = []
    materials = set()
    collider_count = 0
    ratio = tile_meters / tile_size
    ox, oy = layout.origin

    def clone_object(obj, name, transform):
        clone = bpy.data.objects.new(name, obj.data)
        staging.objects.link(clone)
        clone.matrix_world = transform @ obj.matrix_world
        return clone

    def box(name, x, y, z, width, depth, height):
        nonlocal collider_count
        # Import here to avoid a module cycle when the main exporter calls us.
        from generate_blender import MeshBuilder
        builder = MeshBuilder()
        builder.box(x, y, z, width, depth, height, 0)
        obj = builder.create_object(name, staging)
        created_meshes.append(obj.data)
        collider_count += 1

    def marker(name, location):
        obj = bpy.data.objects.new(name, None)
        staging.objects.link(obj)
        obj.location = location
        obj.empty_display_type = "PLAIN_AXES"

    try:
        for level_index, z in enumerate(layout.levels):
            level = next((collection for collection in root.children if collection.name == f"Z-level {z}"), None)
            if level is None:
                raise ValueError(f"Missing Blender collection for Z-level {z}")
            offset = level_index * (level_height - source_level_gap * ratio)
            transform = Matrix.Translation((0, 0, offset)) @ Matrix.Scale(ratio, 4)
            excluded = set()
            windows = set()
            def visit(collection, skip=False, window=False):
                base = re.sub(r"\.\d+$", "", collection.name)
                skip = skip or base in ("Doors", "Proxy Geometry", "Underfloor", "Space")
                window = window or base == "Windows"
                if skip:
                    excluded.update(collection.all_objects)
                if window:
                    windows.update(collection.all_objects)
                for child in collection.children:
                    visit(child, skip, window)
            visit(level)
            for obj in level.all_objects:
                if obj.type != "MESH" or obj in excluded:
                    continue
                clone_object(obj, f"SS13_Visual_{len(staging.objects):06d}", transform)
                materials.update(mat for mat in obj.data.materials if mat)
                if obj in windows:
                    clone_object(obj, f"SS13_Collision_Window_{collider_count:06d}", transform)
                    collider_count += 1
            for kind, tiles in (("Floor", layout.floors[z]), ("Wall", layout.walls[z])):
                for x, y, width, depth in rectangles(tiles):
                    box(f"SS13_Collision_{kind}_{collider_count:06d}",
                        (x - ox - 0.5) * tile_meters, (y - oy - 0.5) * tile_meters,
                        level_index * level_height - (0.1 if kind == "Floor" else 0),
                        width * tile_meters, depth * tile_meters,
                        0.1 if kind == "Floor" else tile_meters)
        for zone in layout.zones:
            x, y = zone.spawn
            position = ((x - ox) * tile_meters, (y - oy) * tile_meters, zone.level_index * level_height + 0.05)
            marker(zone.spawn_name, position)
            marker(zone.portal_name, (position[0] + tile_meters * 0.35, position[1], position[2]))
        surfaces = []
        images = {}
        for material in sorted(materials, key=lambda item: item.name):
            image = next((node.image for node in material.node_tree.nodes
                          if node.type == "TEX_IMAGE" and node.image), None) if material.use_nodes else None
            texture = ""
            if image:
                if image not in images:
                    texture = f"Textures/Atlas_{len(images):04d}.png"
                    images[image] = texture
                    old_path, old_format = image.filepath_raw, image.file_format
                    try:
                        image.filepath_raw = str(folder / texture)
                        image.file_format = "PNG"
                        image.save()
                    finally:
                        image.filepath_raw, image.file_format = old_path, old_format
                texture = images[image]
            transparent = material.diffuse_color[3] < 1
            surfaces.append(dict(name=material.name, color=gamma_color(material.diffuse_color),
                                 texture=texture, transparent=transparent,
                                 cutout=bool(image) and not transparent and not material.name.endswith(" - opaque")))
        bpy.ops.object.select_all(action="DESELECT")
        for obj in staging.objects:
            obj.select_set(True)
        bpy.context.view_layer.update()
        result = bpy.ops.export_scene.fbx(
            filepath=str(folder / "Map.fbx"), use_selection=True,
            object_types={"MESH", "EMPTY"}, global_scale=1, apply_unit_scale=True,
            apply_scale_options="FBX_SCALE_ALL", axis_forward="-Z", axis_up="Y",
            bake_anim=False, use_custom_props=True, path_mode="STRIP",
        )
        if "FINISHED" not in result:
            raise RuntimeError("VRChat FBX export failed")
        manifest = {**layout.manifest(), "schemaVersion": 1, "name": asset_name, "model": "Map.fbx",
                    "metersPerTile": tile_meters, "levelHeight": level_height,
                    "colliders": collider_count, "materials": surfaces,
                    "doors": "open passages", "portalPolicy": "cycle through every connected area on every deck"}
        (folder / "gameplay.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        for source, destination in (("SS13MapImporter.cs", "Editor"), ("SS13FloorPortal.cs", "Scripts"),
                                    ("SS13PixelSurface.shader", "Shaders"), ("SS13TransparentSurface.shader", "Shaders")):
            target = assets_root / destination
            target.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(Path(__file__).parent / "unity" / source, target / source)
        (output / "README.txt").write_text(
            "1. Create/open a PC Worlds project using VRChat Creator Companion (Worlds SDK + UdonSharp).\n"
            "2. Copy this Assets folder into the Unity project and let scripts/assets compile.\n"
            "3. Tools > SS13 Maps > Build VRChat scene; select the generated gameplay.json inside Assets.\n"
            "4. Use VRChat SDK > Build & Test, then publish through the SDK when ready.\n"
            "The importer creates a scene descriptor, dedicated floor/wall/window collision,\n"
            "labelled inter-deck/area travel buttons, and a fall-recovery trigger.\n"
            "Doors are open; props are visual only. Runtime SS13 machinery is not simulated.\n"
            "Deck spacing and avatar-scale tiles are retained in the manifest. Source holes stay holes.\n"
            "Desktop/PC materials use double-sided Standard surface shaders; Quest/mobile optimization is separate.\n",
            encoding="utf-8")
        archive_path = output / f"{asset_name}.vrchat.zip"
        with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in sorted((output / "Assets").rglob("*")):
                if path.is_file():
                    archive.write(path, path.relative_to(output))
            archive.write(output / "README.txt", "README.txt")
        return archive_path
    finally:
        bpy.data.batch_remove(tuple(staging.objects))
        bpy.data.collections.remove(staging)
        for mesh in created_meshes:
            if mesh.users == 0:
                bpy.data.meshes.remove(mesh)
        bpy.ops.object.select_all(action="DESELECT")
        for obj in originals:
            obj.select_set(True)
        bpy.context.view_layer.objects.active = active
