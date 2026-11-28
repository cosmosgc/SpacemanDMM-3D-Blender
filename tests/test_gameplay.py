import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dmm import Cell, parse_dmm
from export_doom import build_doom, export_doom
from gameplay import make_layout, rectangles


FIXTURE = Path(__file__).parent / "fixtures" / "gameplay.dmm"


class GameplayTests(unittest.TestCase):
    def test_multiple_decks_and_islands_have_safe_reachable_spawns(self):
        layout = make_layout(parse_dmm(FIXTURE).cells)
        self.assertEqual(layout.levels, [1, 3, 9])
        self.assertEqual(len(layout.zones), 4)
        for zone in layout.zones:
            self.assertIn(zone.spawn, zone.tiles)
            self.assertTrue(zone.tiles <= layout.floors[zone.z])
            self.assertFalse(zone.tiles & layout.walls[zone.z])
        self.assertEqual({zone["destination"] for zone in layout.manifest()["zones"]}, {0, 1, 2, 3})
        self.assertNotIn((3, 3), layout.floors[1])  # Space hole.
        self.assertIn((6, 2), layout.floors[1])  # Catwalk over space.

    def test_rectangles_preserve_holes_and_do_not_overlap(self):
        tiles = {(x, y) for x in range(5) for y in range(5)} - {(2, 2), (2, 3)}
        tiles.add((10, 10))
        covered = set()
        for x, y, width, height in rectangles(tiles):
            rectangle = {(xx, yy) for xx in range(x, x + width) for yy in range(y, y + height)}
            self.assertFalse(covered & rectangle)
            covered.update(rectangle)
        self.assertEqual(covered, tiles)

    def test_empty_and_overlapping_maps_fail_before_export(self):
        with self.assertRaisesRegex(ValueError, "no walkable"):
            make_layout([Cell(1, 1, 1, "/turf/template_noop", ())])
        cell = Cell(1, 1, 1, "/turf/open/floor", ())
        with self.assertRaisesRegex(ValueError, "Overlapping"):
            make_layout([cell, cell])

    def test_solid_three_d_floors_and_height_aware_teleports(self):
        layout = make_layout(parse_dmm(FIXTURE).cells)
        model, slabs = build_doom(layout, debug_portals=True)
        self.assertTrue(slabs)
        for slab in slabs:
            self.assertLess(slab["bottom"], slab["top"])
            control = model.sectors[slab["control"]]
            self.assertEqual(control["heightfloor"], slab["bottom"])
            self.assertEqual(control["heightceiling"], slab["top"])
            tag = model.sectors[slab["target"]]["id"]
            self.assertTrue(any(line.get("special") == 160 and line["arg0"] == tag for line in model.lines))
        destinations = [thing for thing in model.things if thing["type"] == 9044]
        portals = [thing for thing in model.things if thing["type"] == 15000]
        self.assertEqual(len(destinations), 4)
        self.assertEqual({portal["arg0"] for portal in portals}, {thing["id"] for thing in destinations})
        self.assertTrue(any(thing["height"] > 0 for thing in destinations))
        # Each linedef has a front sector; internal lines have no opaque midtexture.
        for line in model.lines:
            self.assertLess(line["v1"], len(model.vertices))
            self.assertLess(line["v2"], len(model.vertices))
            if "sideback" in line:
                self.assertTrue(line["twosided"])
                self.assertFalse(line["blocking"])
                self.assertEqual(model.sides[line["sidefront"]]["texturemiddle"], "-")
        for a in slabs:
            for b in slabs:
                if a is not b and a["target"] == b["target"]:
                    self.assertTrue(a["top"] <= b["bottom"] or b["top"] <= a["bottom"])

    def test_pk3_contains_valid_embedded_wad_and_generated_textures(self):
        with tempfile.TemporaryDirectory() as folder:
            path = export_doom(make_layout(parse_dmm(FIXTURE).cells), folder, "fixture")
            with zipfile.ZipFile(path) as archive:
                data = archive.read("MAP01.wad")
                magic, count, directory = struct.unpack_from("<4sii", data)
                self.assertEqual((magic, count), (b"PWAD", 3))
                lumps = {}
                for i in range(count):
                    offset, size, name = struct.unpack_from("<ii8s", data, directory + i * 16)
                    self.assertLessEqual(offset + size, directory)
                    lumps[name.rstrip(b"\0").decode()] = data[offset:offset + size]
                self.assertEqual(list(lumps), ["MAP01", "TEXTMAP", "ENDMAP"])
                self.assertIn(b'namespace = "ZDoom"', lumps["TEXTMAP"])
                self.assertTrue(archive.read("textures/DMMFLOOR.png").startswith(b"\x89PNG"))
            report = json.loads((Path(folder) / "gameplay.json").read_text())
            self.assertEqual(report["levels"], [1, 3, 9])


if __name__ == "__main__":
    unittest.main()
