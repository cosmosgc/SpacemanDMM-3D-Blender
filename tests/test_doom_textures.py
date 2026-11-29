import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import zipfile
import zlib
from dataclasses import replace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dmm import Cell, parse_dmm_text
from doom_textures import (composite_rgba, crop_rgba, decode_png, encode_png, scale_rgba,
                           tint_rgba)
from export_doom import (DoomSurfaces, animation_schedule, build_doom, compose_animations,
                         export_doom, validate_doom)
from gameplay import make_layout


def solid(width, height, color):
    return bytes(color) * (width * height)


class PngTests(unittest.TestCase):
    def test_decode_four_bit_palette_png(self):
        def chunk(kind, body):
            return (struct.pack(">I", len(body)) + kind + body +
                    struct.pack(">I", zlib.crc32(kind + body) & 0xffffffff))

        # Three 4-bit palette indices (1, 2, 3), padded in the low nibble.
        data = (b"\x89PNG\r\n\x1a\n"
                + chunk(b"IHDR", struct.pack(">IIBBBBB", 3, 1, 4, 3, 0, 0, 0))
                + chunk(b"PLTE", bytes((10, 20, 30, 40, 50, 60, 70, 80, 90,
                                         100, 110, 120)))
                + chunk(b"tRNS", bytes((255, 128, 0, 255)))
                + chunk(b"IDAT", zlib.compress(b"\x00\x12\x30"))
                + chunk(b"IEND", b""))
        width, height, pixels = decode_png(data)
        self.assertEqual((width, height), (3, 1))
        self.assertEqual(pixels, bytes((40, 50, 60, 128,
                                        70, 80, 90, 0,
                                        100, 110, 120, 255)))

    def test_international_dmi_metadata_and_unrelated_text_chunks(self):
        from source_assets import read_dmi_info
        def chunk(kind, body):
            return (struct.pack(">I", len(body)) + kind + body +
                    struct.pack(">I", zlib.crc32(kind + body) & 0xffffffff))
        description = b'width = 1\nheight = 1\nstate = "animation"\nframes = 2\ndelay = 2,4\n'
        with tempfile.TemporaryDirectory() as folder:
            for compressed in (0, 1):
                content = zlib.compress(description) if compressed else description
                metadata = chunk(b"iTXt", b"Description\0" + bytes((compressed, 0)) + b"\0\0" + content)
                unrelated = chunk(b"zTXt", b"Comment\0\0" + zlib.compress(b"not DMI metadata"))
                image = encode_png(2, 1, solid(2, 1, (20, 30, 40, 255)))
                path = Path(folder) / f"itxt-{compressed}.dmi"
                path.write_bytes(image[:33] + metadata + unrelated + image[33:])
                self.assertEqual(read_dmi_info(path).states["animation"].delays, (2, 4))
    def test_movement_variant_does_not_replace_normal_state(self):
        from source_assets import read_dmi_info
        description = ('width = 1\nheight = 1\nstate = "idle"\ndirs = 1\nframes = 1\n'
                       'state = "idle"\ndirs = 1\nframes = 2\nmovement = 1\n'
                       'delay = 2,3\nloop = 2\n')
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "movement.dmi"
            path.write_bytes(encode_png(3, 1, solid(3, 1, (1, 2, 3, 255)),
                                        description=description))
            info = read_dmi_info(path)
            self.assertEqual(info.states["idle"].first_frame, 0)
            self.assertEqual(info.states["idle"].frames, 1)
            movement = info.movement_states["idle"]
            self.assertEqual((movement.first_frame, movement.frames, movement.loop), (1, 2, 2))
            self.assertEqual(movement.delays, (2, 3))
    def test_alpha_composite_preserves_background_and_clips(self):
        base = (2, 1, solid(2, 1, (0, 0, 200, 255)))
        overlay = (2, 1, bytes((200, 0, 0, 128, 0, 255, 0, 255)))
        result = composite_rgba(base, overlay, x=1)
        self.assertEqual(result[2][:4], bytes((0, 0, 200, 255)))
        self.assertEqual(result[2][4:], bytes((100, 0, 100, 255)))

    def test_sprite_offsets_follow_engine_png_format(self):
        data = encode_png(2, 2, solid(2, 2, (200, 40, 60, 255)),
                          offset=(-1, 2))
        position = 8
        chunks = {}
        while position < len(data):
            size, kind = struct.unpack_from(">I4s", data, position)
            chunks[kind] = data[position + 8:position + 8 + size]
            position += size + 12
        self.assertEqual(len(chunks[b"grAb"]), 8)
        self.assertEqual(struct.unpack(">ii", chunks[b"grAb"]), (-1, 2))
        self.assertIn(b"IDAT", chunks)

    def test_round_trip_crop_scale_and_tint(self):
        width, height = 4, 2
        pixels = bytearray()
        for y in range(height):
            for x in range(width):
                pixels.extend((x * 20, y * 40, 7, 255))
        data = encode_png(width, height, bytes(pixels), offset=(2, 2),
                          description="hello")
        decoded_width, decoded_height, decoded = decode_png(data)
        self.assertEqual((decoded_width, decoded_height), (width, height))
        self.assertEqual(decoded, bytes(pixels))
        cropped = crop_rgba(width, height, decoded, 1, 0, 2, 2)
        self.assertEqual(cropped[0:2], (2, 2))
        scaled = scale_rgba(*cropped, 4, 4)
        self.assertEqual(scaled[0:2], (4, 4))
        tinted = tint_rgba(scaled[2], (0.5, 1.0, 1.0, 1.0))
        self.assertLess(tinted[0], scaled[2][0])
        self.assertEqual(tinted[1], scaled[2][1])


class DoomTextureTests(unittest.TestCase):
    def test_all_source_atoms_and_unresolved_overrides_are_accounted_for(self):
        text = ('"a" = (/obj/structure/test{transform = matrix(2,0,0,0,2,0)},'
                '/mob/living/test,/turf/open/floor/test,/area/test)\n'
                '(1,1,1) = {"\na\n"}\n')
        cells = parse_dmm_text(text).cells
        self.assertEqual([atom.path for atom in cells[0].atoms],
                         ["/obj/structure/test", "/mob/living/test", "/turf/open/floor/test", "/area/test"])
        self.assertEqual(cells[0].atoms[0].overrides["transform"], "matrix(2,0,0,0,2,0)")
        with tempfile.TemporaryDirectory() as folder:
            export_doom(make_layout(cells), folder, "atoms", cells=cells)
            report = json.loads((Path(folder) / "diagnostics.json").read_text())
            self.assertEqual(report["sourceAtomCount"], 4)
            self.assertEqual(sum(report["atomCounts"].values()), 4)
            self.assertEqual(report["atoms"][1]["reason"], "unsupported source atom category")
            self.assertEqual(report["atoms"][0]["overrides"]["transform"], "matrix(2,0,0,0,2,0)")

    def test_large_stacked_map_uses_high_tag_byte(self):
        cells = [Cell(x * 2, 1, z, "/turf/open/floor", ()) for x in range(300) for z in (1, 2)]
        model, slabs = build_doom(make_layout(cells))
        tags = {model.sectors[slab["target"]]["id"] for slab in slabs}
        encoded = {line["arg0"] | (line["arg4"] << 8) for line in model.lines if line.get("special") == 160}
        self.assertEqual(tags, encoded)
        self.assertIn(300, tags)
        self.assertTrue(validate_doom(model, slabs)["valid"])

    def _animated_codebase(self, folder):
        root = self._codebase(folder)
        dm = root / "code" / "test.dm"
        with dm.open("a") as stream:
            stream.write('\n/obj/structure/animated\n\ticon = \'icons/animated.dmi\'\n'
                         '\ticon_state = "active"\n')
        # Asymmetric, non-square frames: 3 animation frames * 4 directions.
        # Colors identify both axes.
        width, height = 24, 3
        pixels = bytearray()
        for y in range(height):
            for x in range(width):
                frame, direction = (x // 2) // 4, (x // 2) % 4
                pixels.extend((40 + frame * 60, 20 + direction * 50, y * 40, 128))
        description = ('# BEGIN DMI\nversion = 4.0\nwidth = 2\nheight = 3\n'
                       'state = "active"\ndirs = 4\nframes = 3\ndelay = 1,2,3\n'
                       'rewind = 1\nloop = 0\n# END DMI\n')
        (root / "icons" / "animated.dmi").write_bytes(encode_png(width, height, pixels, description=description))
        return root

    def test_animated_directional_props_and_floor_timings(self):
        from source_assets import CodebaseAssets, read_dmi_info
        with tempfile.TemporaryDirectory() as folder:
            root = self._animated_codebase(Path(folder) / "codebase")
            info = read_dmi_info(root / "icons" / "animated.dmi")
            self.assertEqual(info.states["active"].delays, (1, 2, 3))
            self.assertEqual(animation_schedule(info.states["active"]), [(0, 4), (1, 6), (2, 11), (1, 7)])
            assets = CodebaseAssets(root)
            cell = Cell(1, 1, 1, "/turf/open/floor/test", ("/obj/structure/animated",),
                        turf_icon="icons/animated.dmi", turf_icon_state="active",
                        turf_overrides={"dir": "WEST"},
                        object_overrides=({"color": "#80ffff", "alpha": "128"},))
            layout = make_layout([cell])
            surfaces = DoomSurfaces(layout, [cell], assets)
            model, slabs = build_doom(layout, surfaces=surfaces)
            self.assertEqual(len(surfaces.sprites), 24)  # 3 frames * 8 engine views.
            self.assertEqual(surfaces.sprites["P000A1"][:2], (4, 6))
            south = surfaces.sprites["P000A1"][2][:4]
            north = surfaces.sprites["P000A5"][2][:4]
            east = surfaces.sprites["P000A3"][2][:4]
            west = surfaces.sprites["P000A7"][2][:4]
            self.assertEqual([south[1], north[1], east[1], west[1]], [20, 70, 120, 170])
            self.assertEqual(south, bytes((20, 20, 0, 128)))
            self.assertAlmostEqual(surfaces.actors[0]["opacity"], 128 / 255)
            self.assertEqual(surfaces.sprites["P000C1"][2][0], 80)
            self.assertIn("P000 B 6", surfaces.decorate())
            self.assertIn("P000 C 11", surfaces.decorate())
            self.assertIn("Loop", surfaces.decorate())
            floor = surfaces.floor(1, 1, 1)
            self.assertEqual(surfaces.images[floor][2][1], 170)
            self.assertIn(f"flat {floor}", surfaces.animdefs())
            self.assertEqual([ticks for _, ticks in surfaces.animations[floor]], [4, 6, 11, 7])
            self.assertTrue(validate_doom(model, slabs, surfaces)["valid"])
            path = export_doom(layout, Path(folder) / "out", "animation", cells=[cell], assets=assets)
            with zipfile.ZipFile(path) as archive:
                self.assertIn("ANIMDEFS", archive.namelist())
                self.assertIn("sprites/P000C8.png", archive.namelist())

    def test_composite_animation_uses_both_independent_timelines(self):
        red = (1, 1, bytes((200, 0, 0, 255)))
        blue = (1, 1, bytes((0, 0, 200, 255)))
        clear = (1, 1, bytes((0, 0, 0, 0)))
        green = (1, 1, bytes((0, 200, 0, 255)))
        frames, sequence = compose_animations([
            (([red, blue], [(0, 4), (1, 4)]), 0, 0),
            (([clear, green], [(0, 2), (1, 2)]), 0, 0)])
        self.assertEqual([frames[i][2] for i, _ in sequence],
                         [red[2], green[2], blue[2], green[2]])
        self.assertEqual(sum(ticks for _, ticks in sequence), 8)

    def test_long_sprite_animation_allocates_legal_frame_letters(self):
        from source_assets import CodebaseAssets
        with tempfile.TemporaryDirectory() as folder:
            assets = CodebaseAssets(self._codebase(Path(folder) / "codebase"))
            cells = [Cell(1, 1, 1, "/turf/open/floor/test", ())]
            surfaces = DoomSurfaces(make_layout(cells), cells, assets)
            images = [(1, 1, bytes((frame, 20, 30, 255))) for frame in range(27)]
            actor = surfaces._add_actor(images[0], animation=(
                [{0: image} for image in images], [(frame, 3) for frame in range(27)], 2, True, 1.0))
            self.assertIn("P000Z0", surfaces.sprites)
            self.assertIn("P001A0", surfaces.sprites)
            self.assertTrue(all("A" <= name[4] <= "Z" for name in surfaces.sprites))
            decorate = surfaces.decorate()
            self.assertEqual(decorate.count("P001 A 3"), 2)
            self.assertIn("P000 A -1", decorate)  # Finite rewind returns to the first image.
            self.assertEqual(actor["loop"], 2)

    def test_material_boundaries_connected_sectors_and_shaft(self):
        from source_assets import CodebaseAssets
        with tempfile.TemporaryDirectory() as folder:
            assets = CodebaseAssets(self._codebase(Path(folder) / "codebase"))
            floor = Cell(1, 1, 1, "/turf/open/floor/test", ())
            cells = [floor, replace(floor, x=2, turf_icon_state="wall"),
                     replace(floor, x=10),
                     replace(floor, z=3, turf="/turf/open/openspace"),
                     replace(floor, z=9, turf_icon_state="prop")]
            layout = make_layout(cells)
            surfaces = DoomSurfaces(layout, cells, assets)
            model, slabs = build_doom(layout, surfaces=surfaces)
            self.assertTrue(validate_doom(model, slabs, surfaces)["valid"])
            self.assertEqual(len(slabs), 1)
            self.assertEqual((slabs[0]["bottom"], slabs[0]["top"]), (248, 256))
            self.assertEqual(model.sectors[slabs[0]["control"]]["textureceiling"],
                             surfaces.floor(1, 1, 9))
            self.assertEqual(len(model.sectors) - len(slabs), 3)
            self.assertTrue(any("sideback" in line for line in model.lines))
            self.assertFalse(any(thing["type"] == 15000 for thing in model.things))
            self.assertNotEqual(surfaces.floor(1, 1, 1), surfaces.floor(2, 1, 1))

    def test_collision_safe_spawn_decals_rules_and_upper_props(self):
        from source_assets import CodebaseAssets
        art = dict(icon="icons/test.dmi", icon_state="prop")
        with tempfile.TemporaryDirectory() as folder:
            assets = CodebaseAssets(self._codebase(Path(folder) / "codebase"))
            floor = Cell(1, 1, 1, "/turf/open/floor/test", ())
            cells = [replace(floor, x=x, z=z) for x in range(1, 6) for z in (1, 2)]
            cells[0] = replace(cells[0], objects=("/obj/machinery/vending",),
                               object_overrides=(art,))
            cells[1] = replace(cells[1], objects=("/obj/structure/test",))
            cells[2] = replace(cells[2], objects=("/obj/effect/turf_decal/test",),
                               object_overrides=({**art, "alpha": "128"},))
            cells[4] = replace(cells[4], objects=("/obj/machinery/door/airlock",))
            layout = make_layout(cells)
            surfaces = DoomSurfaces(layout, cells, assets,
                                    rules={"/obj/structure/test": {"mode": "upright", "height": .25}})
            model, slabs = build_doom(layout, surfaces=surfaces, debug_portals=True)
            self.assertTrue(validate_doom(model, slabs, surfaces)["valid"])
            self.assertEqual(surfaces.stats["open_doors"], 1)
            self.assertEqual(surfaces.stats["baked_floor_objects"], 1)
            self.assertNotEqual(surfaces.floor(1, 1, 1), surfaces.floor(2, 1, 1))
            self.assertIn("+SOLID", surfaces.decorate())
            upper = next(prop for prop in surfaces.things if prop["sourceZ"] == 2)
            self.assertAlmostEqual(upper["z"], 128 + .253 * 64)
            thing = next(t for t in model.things if t["type"] == upper["actor"])
            self.assertAlmostEqual(thing["height"], upper["z"])
            self.assertEqual(len(surfaces.diagnostics), sum(len(c.objects) for c in cells))
            spawn = next(t for t in model.things if t["type"] == 1)
            self.assertGreaterEqual(abs(spawn["x"] - 0.192), 16 + 22)

    def test_strict_assets_rejects_unresolved_and_preserves_previous_package(self):
        from source_assets import CodebaseAssets
        with tempfile.TemporaryDirectory() as folder:
            assets = CodebaseAssets(self._codebase(Path(folder) / "codebase"))
            cell = Cell(1, 1, 1, "/turf/open/floor/test", ("/obj/unresolved",))
            output = Path(folder) / "out"
            output.mkdir()
            previous = output / "strict.pk3"
            previous.write_bytes(b"previous successful export")
            with self.assertRaisesRegex(ValueError, "Strict asset"):
                export_doom(make_layout([cell]), output, "strict",
                            cells=[cell], assets=assets, strict_assets=True)
            self.assertEqual(previous.read_bytes(), b"previous successful export")

    def test_solid_window_splits_navigation_without_removing_floor_geometry(self):
        from source_assets import CodebaseAssets
        with tempfile.TemporaryDirectory() as folder:
            assets = CodebaseAssets(self._codebase(Path(folder) / "codebase"))
            cells = [Cell(x, 1, 1, "/turf/open/floor/test", ()) for x in (1, 2, 3)]
            cells[1] = replace(cells[1], objects=("/obj/structure/window/test",),
                               object_overrides=({"icon": "icons/test.dmi", "icon_state": "prop"},))
            output = Path(folder) / "out"
            export_doom(make_layout(cells), output, "window", cells=cells, assets=assets)
            report = json.loads((output / "gameplay.json").read_text())
            self.assertEqual(len(report["zones"]), 2)
            self.assertEqual([zone["tiles"] for zone in report["zones"]], [1, 1])
            self.assertEqual(report["sectors"], 1)  # One continuous rendered floor.
            diagnostics = json.loads((output / "diagnostics.json").read_text())
            self.assertEqual(diagnostics["unlinkedZones"], [1])

    def test_offset_floor_art_spans_neighbor_tiles_without_cropping(self):
        from source_assets import CodebaseAssets
        with tempfile.TemporaryDirectory() as folder:
            assets = CodebaseAssets(self._codebase(Path(folder) / "codebase"))
            cells = [Cell(x, 1, 1, "/turf/open/floor/test", ()) for x in (1, 2)]
            cells[0] = replace(cells[0], objects=("/obj/effect/turf_decal/test",),
                               object_overrides=({"icon": "icons/test.dmi", "icon_state": "prop",
                                                  "pixel_x": "16"},))
            surfaces = DoomSurfaces(make_layout(cells), cells, assets)
            left = surfaces.images[surfaces.floor(1, 1, 1)][2]
            right = surfaces.images[surfaces.floor(2, 1, 1)][2]
            self.assertEqual(left[:4], bytes((220, 40, 40, 255)))
            self.assertEqual(left[63 * 4:64 * 4], bytes((40, 70, 200, 255)))
            self.assertEqual(right[:4], bytes((40, 70, 200, 255)))
            self.assertEqual(right[63 * 4:64 * 4], bytes((220, 40, 40, 255)))
            self.assertEqual(surfaces.diagnostics[0]["tiles"], [[1, 1, 1], [2, 1, 1]])

    def test_validator_rejects_open_boundary(self):
        model, slabs = build_doom(make_layout(self._map().cells))
        model.lines.pop()
        with self.assertRaisesRegex(ValueError, "Unclosed"):
            validate_doom(model, slabs)

    def test_upper_zone_start_has_sector_relative_height(self):
        cells = [Cell(1, 1, z, "/turf/open/floor", ()) for z in (1, 3, 9)]
        model, _ = build_doom(make_layout(cells), start_zone=2)
        player = next(thing for thing in model.things if thing["type"] == 1)
        self.assertEqual(player["height"], 256)
        with self.assertRaisesRegex(ValueError, "Start zone"):
            build_doom(make_layout(cells), start_zone=3)

    def _codebase(self, folder):
        root = Path(folder)
        (root / "code").mkdir(parents=True)
        (root / "icons").mkdir()
        (root / "tgstation.dme").write_text('#include "code\\test.dm"\n', encoding="utf-8")
        (root / "code" / "test.dm").write_text(
            "/turf/closed/wall/test\n"
            "\ticon = 'icons/test.dmi'\n"
            "\ticon_state = \"wall\"\n"
            "/turf/open/floor/test\n"
            "\ticon = 'icons/test.dmi'\n"
            "\ticon_state = \"floor\"\n"
            "/obj/structure/test\n"
            "\tname = \"Test prop\"\n"
            "\ticon = 'icons/test.dmi'\n"
            "\ticon_state = \"prop\"\n", encoding="utf-8")
        frames = [solid(32, 32, (220, 40, 40, 255)),
                  solid(32, 32, (40, 180, 60, 255)),
                  solid(32, 32, (40, 70, 200, 255))]
        image = bytes().join([frames[0][row * 32 * 4:(row + 1) * 32 * 4] +
                              frames[1][row * 32 * 4:(row + 1) * 32 * 4] +
                              frames[2][row * 32 * 4:(row + 1) * 32 * 4]
                              for row in range(32)])
        description = ('# BEGIN DMI\nversion = 4.0\n\twidth = 32\n\theight = 32\n'
                       'state = "floor"\n\tdirs = 1\n\tframes = 1\n'
                       'state = "wall"\n\tdirs = 1\n\tframes = 1\n'
                       'state = "prop"\n\tdirs = 1\n\tframes = 1\n# END DMI\n')
        (root / "icons" / "test.dmi").write_bytes(encode_png(96, 32, image, description=description))
        return root

    def _map(self):
        text = ('"a" = (/turf/open/floor/test,/obj/structure/test)\n'
                '"b" = (/turf/closed/wall/test)\n'
                '(1,1,1) = {"\nbbb\nbab\nbbb\n"}\n')
        return parse_dmm_text(text)

    def test_resolved_turf_wall_and_prop_assets_are_packaged(self):
        from source_assets import CodebaseAssets
        with tempfile.TemporaryDirectory() as folder:
            assets = CodebaseAssets(self._codebase(Path(folder) / "codebase"))
            dmm = self._map()
            layout = make_layout(dmm.cells)
            surfaces = DoomSurfaces(layout, dmm.cells, assets)
            build_doom(layout, surfaces=surfaces)
            self.assertEqual(len(surfaces.images), 2)  # one floor, one wall
            self.assertEqual(len(surfaces.things), 1)
            self.assertEqual(len(surfaces.actors), 1)
            floor_name = next(name for name in surfaces.images if name.startswith("F"))
            wall_name = next(name for name in surfaces.images if name.startswith("W"))
            self.assertEqual(surfaces.images[floor_name][:2], (64, 64))
            self.assertEqual(surfaces.images[wall_name][:2], (64, 128))

            out = Path(folder) / "out"
            path = export_doom(layout, out, "textured", cells=dmm.cells, assets=assets)
            with zipfile.ZipFile(path) as archive:
                names = set(archive.namelist())
                self.assertIn(f"textures/{floor_name}.png", names)
                self.assertIn(f"flats/{floor_name}.png", names)
                self.assertIn(f"textures/{wall_name}.png", names)
                self.assertIn("sprites/P000A0.png", names)
                text = archive.read("MAP01.wad")
                decorate = archive.read("DECORATE").decode()
                self.assertIn("actor DMMProp0000 16000", decorate)
                self.assertIn("P000 A -1", decorate)
                # Read the embedded TEXTMAP out of the WAD.
                _, count, directory = struct.unpack_from("<4sii", text)
                lumps = {}
                for i in range(count):
                    offset, size, name = struct.unpack_from("<ii8s", text, directory + i * 16)
                    lumps[name.rstrip(b"\0").decode()] = text[offset:offset + size]
                udmf = lumps["TEXTMAP"].decode()
                self.assertIn(f'texturefloor = "{floor_name}"', udmf)
                self.assertIn(f'texturemiddle = "{wall_name}"', udmf)
                self.assertEqual(udmf.count("type = 16000"), 1)
            report = json.loads((out / "gameplay.json").read_text())
            self.assertTrue(report["textured"])
            self.assertEqual(report["props"], 1)
            self.assertGreaterEqual(report["textures"], 2)

    def test_without_assets_keeps_generated_fallbacks(self):
        dmm = self._map()
        layout = make_layout(dmm.cells)
        path = Path(tempfile.mkdtemp()) / "fallback.pk3"
        export_doom(layout, path.parent, "fallback")
        with zipfile.ZipFile(path) as archive:
            self.assertFalse(any(name.startswith("sprites/") for name in archive.namelist()))
            wad = archive.read("MAP01.wad")
        _, count, directory = struct.unpack_from("<4sii", wad)
        for i in range(count):
            offset, size, name = struct.unpack_from("<ii8s", wad, directory + i * 16)
            if name.rstrip(b"\0") == b"TEXTMAP":
                udmf = wad[offset:offset + size].decode()
                break
        self.assertIn('texturefloor = "DMMFLOOR"', udmf)


if __name__ == "__main__":
    unittest.main()
