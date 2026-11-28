"""Build reproducible synthetic art + a three-deck Doom acceptance fixture.

Usage: python tests/doom_runtime_fixture.py --output <temporary directory>
No source-game artwork or Blender installation is required.
"""

import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dmm import Cell
from doom_textures import encode_png
from export_doom import export_doom
from gameplay import make_layout
from source_assets import CodebaseAssets


def build_fixture(output, start_zone=0):
    root = output / "synthetic-codebase"
    (root / "icons").mkdir(parents=True, exist_ok=True)
    (root / "code").mkdir(exist_ok=True)
    (root / "tgstation.dme").write_text('#include "code/fixture.dm"\n')
    definitions = []
    for path, state in (("/turf/open/floor/fixture", "iron"),
                        ("/turf/closed/wall/fixture", "wall")):
        definitions.append(f'{path}\n\ticon = \'icons/terrain.dmi\'\n\ticon_state = "{state}"\n')
    for path in ("/obj/machinery/vending/fixture", "/obj/structure/window/fixture",
                 "/obj/machinery/power/apc/fixture", "/obj/structure/table/fixture",
                 "/obj/item/fixture"):
        definitions.append(f'{path}\n\ticon = \'icons/machine.dmi\'\n\ticon_state = "active"\n')
    (root / "code/fixture.dm").write_text("\n".join(definitions))
    pixels = bytearray()
    for y in range(32):
        for x in range(160):
            tile, xx = divmod(x, 32)
            color = ((80, 110, 145), (140, 100, 60), (155, 160, 175),
                     (125, 65, 145), (60, 145, 80))[tile]
            if xx in (0, 31) or y in (0, 31):
                color = (25, 25, 30)
            if xx == 8 and 8 <= y < 24:
                color = (230, 230, 230)
            pixels.extend((*color, 255))
    description = '# BEGIN DMI\nversion = 4.0\nwidth = 32\nheight = 32\n'
    for state in ("iron", "tile", "wall", "middle", "upper"):
        description += f'state = "{state}"\ndirs = 1\nframes = 1\n'
    (root / "icons/terrain.dmi").write_bytes(encode_png(160, 32, pixels, description=description))
    pixels = bytearray()
    for y in range(48):
        for x in range(384):
            slot, xx = divmod(x, 32)
            frame, direction = divmod(slot, 4)
            color = (0, 0, 0, 0)
            if 3 <= xx < 29 and 2 <= y < 47:
                color = (45 + direction * 35, 60, 80, 255)
                if 8 <= xx < 24 and 8 <= y < 28:
                    color = (*((220, 40, 40), (40, 220, 40), (40, 40, 220))[frame], 255)
                if xx < 6 or y > 43:
                    color = (210, 210, 210, 255)
                if 31 <= y < 36 and 8 <= xx < 9 + direction * 4:
                    color = (255, 210, 20, 255)
            pixels.extend(color)
    description = ('# BEGIN DMI\nversion = 4.0\nwidth = 32\nheight = 48\n'
                   'state = "active"\ndirs = 4\nframes = 3\ndelay = 4,4,4\nrewind = 1\n')
    (root / "icons/machine.dmi").write_bytes(encode_png(384, 48, pixels, description=description))
    cells = []
    for z in (1, 3, 9):
        for y in range(1, 8):
            for x in range(1, 10):
                wall = x in (1, 9) or y in (1, 7)
                turf = "/turf/closed/wall/fixture" if wall else "/turf/open/floor/fixture"
                if (x, y, z) == (7, 5, 3):
                    turf = "/turf/open/openspace"
                objects, overrides, directions = (), (), ()
                if (x, y) == (4, 6):
                    objects = ("/obj/machinery/vending/fixture",)
                elif (x, y) == (7, 5):
                    objects = ("/obj/structure/table/fixture",)
                elif (x, y) == (6, 6):
                    objects = ("/obj/structure/window/fixture",)
                    overrides = ({"alpha": "100"},)
                elif (x, y) == (1, 4):
                    objects = ("/obj/machinery/power/apc/fixture",)
                    directions = (4,)
                elif (x, y) == (4, 5):
                    objects = ("/obj/item/fixture",)
                    overrides = ({"color": "#80ffff"},)
                elif (x, y) == (5, 2):
                    objects = ("/obj/machinery/door/airlock",)
                cells.append(Cell(x, y, z, turf, objects,
                                  turf_icon="icons/machine.dmi" if (x, y) == (4, 4) else None,
                                  turf_icon_state=("active" if (x, y) == (4, 4) else
                                                   {1: "tile", 3: "middle", 9: "upper"}[z]
                                                   if not wall and x >= 5 else None),
                                  object_directions=directions, object_overrides=overrides))
    assets = CodebaseAssets(root)
    path = export_doom(make_layout(cells), output / f"fixture-{start_zone}", "dmi_fixture",
                       cells=cells, assets=assets, debug_portals=True, start_zone=start_zone,
                       rules={"/obj/machinery/power/apc": {"mode": "wall", "scale": .5}})
    print(path)
    print("Fixture: Z1/Z3/Z9; two floor materials; animated 4-direction machines, tinted item,")
    print("wall-mounted APC, solid glass/table proxies, open-door fallback, Z3 shaft, travel lamps.")
    print("Right-hand floor colors identify deck height: Z1 orange, Z3 purple, Z9 green.")
    return path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--start-zone", type=int, default=0)
    args = parser.parse_args()
    build_fixture(args.output, args.start_zone)
