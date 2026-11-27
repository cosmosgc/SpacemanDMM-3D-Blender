import unittest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dmm import parse_dmm_text


FIXTURE = '''// minimal map
"aa" = (
/turf/open/floor/plating,
/area/test)
"ab" = (
/obj/structure/door{dir = 4},
/turf/closed/wall,
/area/test)
(1,1,1) = {"
aaab
abaa
"}
(1,1,2) = {"
aaaa
"}
'''


class DmmParserTests(unittest.TestCase):
    def test_parses_symbols_rows_and_z_levels(self):
        parsed = parse_dmm_text(FIXTURE)
        self.assertEqual(parsed.symbol_width, 2)
        self.assertEqual(len(parsed.cells), 6)
        self.assertEqual(parsed.cells[0].z, 1)
        self.assertEqual(parsed.cells[0].y, 2)
        self.assertEqual(parsed.cells[0].turf, "/turf/open/floor/plating")
        wall = next(cell for cell in parsed.cells if cell.turf == "/turf/closed/wall")
        self.assertEqual(wall.objects, ("/obj/structure/door",))
        self.assertEqual(wall.object_directions, (4,))
        self.assertEqual(wall.area, "/area/test")
        self.assertEqual(sum(cell.z == 2 for cell in parsed.cells), 2)

    def test_preserves_mapped_wall_icon_and_state(self):
        text = FIXTURE.replace(
            "/turf/closed/wall,",
            """/turf/closed/wall{icon = 'icons/wall.dmi'; icon_state = "stripe;yellow"},""",
        )
        wall = next(cell for cell in parse_dmm_text(text).cells if cell.turf == "/turf/closed/wall")
        self.assertEqual(wall.turf_icon, "icons/wall.dmi")
        self.assertEqual(wall.turf_icon_state, "stripe;yellow")

    def test_preserves_entity_appearance_and_placement_overrides(self):
        text = FIXTURE.replace("dir = 4", """dir = NORTHWEST; name = "Alarm; custom";
            pixel_x = -32; pixel_y = 5; icon = 'icons/fixture.dmi';
            icon_state = "custom"; piping_layer = 2""")
        wall = next(cell for cell in parse_dmm_text(text).cells if cell.objects)
        self.assertEqual(wall.object_directions, (9,))
        values = wall.object_overrides[0]
        self.assertEqual(values["name"], "Alarm; custom")
        self.assertEqual(values["pixel_x"], "-32")
        self.assertEqual(values["icon"], "icons/fixture.dmi")
        self.assertEqual(values["icon_state"], "custom")
        self.assertEqual(values["piping_layer"], "2")

    def test_preserves_turf_direction_and_both_kinds_of_tint(self):
        text = FIXTURE.replace("dir = 4", 'dir = 4; color = "#ff8800"; alpha = 128')
        text = text.replace("/turf/closed/wall,", '/turf/closed/wall{dir = WEST; color = null; alpha = 200},')
        wall = next(cell for cell in parse_dmm_text(text).cells if cell.objects)
        self.assertEqual(wall.turf_overrides, {"dir": "WEST", "color": "null", "alpha": "200"})
        self.assertEqual(wall.object_overrides[0]["color"], "#ff8800")
        self.assertEqual(wall.object_overrides[0]["alpha"], "128")


if __name__ == "__main__":
    unittest.main()
