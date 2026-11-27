"""Generate a GZDoom UDMF/PK3 gameplay blockout, including solid stacked floors."""

import argparse
import json
from pathlib import Path
import struct
import zipfile
import zlib

from dmm import parse_dmm
from gameplay import make_layout


def wad_bytes(lumps):
    body = bytearray()
    directory = bytearray()
    for name, data in lumps:
        directory.extend(struct.pack("<ii8s", 12 + len(body), len(data), name.encode("ascii").ljust(8, b"\0")))
        body.extend(data)
    return struct.pack("<4sii", b"PWAD", len(lumps), 12 + len(body)) + body + directory


def checker_png(color, accent):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    pixels = b"".join(b"\0" + b"".join(bytes(accent if x in (0, 63) or y in (0, 63) else color)
                                      for x in range(64)) for y in range(64))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 64, 64, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b""))


class Udmf:
    def __init__(self):
        self.vertices = []
        self.sides = []
        self.lines = []
        self.sectors = []
        self.things = []
        self._vertices = {}
        self._edges = {}

    def vertex(self, point):
        if point not in self._vertices:
            self._vertices[point] = len(self.vertices)
            self.vertices.append(dict(x=point[0], y=point[1]))
        return self._vertices[point]

    def sector(self, bottom, top, tag=0):
        index = len(self.sectors)
        self.sectors.append(dict(heightfloor=bottom, heightceiling=top, texturefloor="DMMFLOOR",
                                 textureceiling="DMMCEIL", lightlevel=208, id=tag))
        return index

    def edge(self, a, b, sector):
        a, b = self.vertex(a), self.vertex(b)
        side = len(self.sides)
        self.sides.append(dict(sector=sector, texturetop="DMMWALL", texturebottom="DMMWALL",
                               texturemiddle="DMMWALL"))
        if (b, a) in self._edges:
            index = self._edges[b, a]
            line = self.lines[index]
            if "sideback" in line:
                raise ValueError("Non-manifold Doom map boundary")
            line.update(sideback=side, twosided=True, blocking=False)
            self.sides[line["sidefront"]]["texturemiddle"] = "-"
            self.sides[side]["texturemiddle"] = "-"
            return index
        index = len(self.lines)
        self.lines.append(dict(v1=a, v2=b, sidefront=side, blocking=True))
        self._edges[a, b] = index
        return index

    def square(self, x, y, size, sector):
        corners = ((x, y), (x, y + size), (x + size, y + size), (x + size, y))
        return [self.edge(corners[i], corners[(i + 1) % 4], sector) for i in range(4)]

    def thing(self, x, y, height, kind, **fields):
        self.things.append(dict(x=x, y=y, height=height, type=kind, angle=90,
                                skill1=True, skill2=True, skill3=True, skill4=True, skill5=True,
                                single=True, coop=True, dm=True, **fields))

    def text(self):
        lines = ['namespace = "ZDoom";']
        for kind, entries in (("vertex", self.vertices), ("sector", self.sectors), ("sidedef", self.sides),
                              ("linedef", self.lines), ("thing", self.things)):
            for entry in entries:
                lines.append(kind + " { " + " ".join(f"{key} = {json.dumps(value)};" for key, value in entry.items()) + " }")
        return "\n".join(lines) + "\n"


def build_doom(layout, tile_units=64, level_height=128):
    if tile_units < 48 or level_height < 72:
        raise ValueError("Doom needs tiles >= 48 units and levels >= 72 units for player clearance")
    result = Udmf()
    coordinates = set().union(*layout.floors.values())
    columns = {point: tuple(point in layout.floors[z] for z in layout.levels) for point in coordinates}
    profiles = {}
    for profile in sorted(set(columns.values())):
        first, last = profile.index(True), len(profile) - 1 - profile[::-1].index(True)
        tag = len(profiles) + 1
        sector = result.sector(first * level_height, (last + 1) * level_height, tag)
        profiles[profile] = sector
    ox, oy = layout.origin
    for (x, y), profile in sorted(columns.items()):
        sector = profiles[profile]
        left, bottom = (x - ox - 0.5) * tile_units, (y - oy - 0.5) * tile_units
        corners = ((left, bottom), (left, bottom + tile_units),
                   (left + tile_units, bottom + tile_units), (left + tile_units, bottom))
        for i, (dx, dy) in enumerate(((-1, 0), (0, 1), (1, 0), (0, -1))):
            if columns.get((x + dx, y + dy)) != profile:
                result.edge(corners[i], corners[(i + 1) % 4], sector)

    # Control sectors live outside the playable boundary. Each profile shares a
    # tag, so a whole deck uses one slab instead of one control sector per tile.
    control_x = (max(x for x, _ in columns) - ox + 4) * tile_units
    slabs = []
    for profile, sector in profiles.items():
        first, last = profile.index(True), len(profile) - 1 - profile[::-1].index(True)
        intervals = []
        for i in range(first + 1, last + 1):
            bottom, top = ((i * level_height - 8, i * level_height) if profile[i]
                           else (i * level_height, (i + 1) * level_height))
            if intervals and bottom <= intervals[-1][1]:
                intervals[-1] = intervals[-1][0], max(top, intervals[-1][1])
            else:
                intervals.append((bottom, top))
        for bottom, top in intervals:
            # Merge overlapping solids so a missing deck and the next floor do
            # not create intersecting 3D-floor control volumes.
            control = result.sector(bottom, top)
            line = result.square(control_x, len(slabs) * 32, 16, control)[0]
            result.lines[line].update(special=160, arg0=result.sectors[sector]["id"],
                                      arg1=1, arg2=0, arg3=255)
            slabs.append(dict(target=sector, bottom=bottom, top=top, control=control))

    for zone in layout.zones:
        x, y = zone.spawn
        sx, sy = (x - ox) * tile_units, (y - oy) * tile_units
        sector = profiles[columns[x, y]]
        height = zone.level_index * level_height - result.sectors[sector]["heightfloor"]
        # 9044 is TeleportDest with Z: ordinary type 14 would land on the bottom deck.
        result.thing(sx, sy, height, 9044, id=zone.index + 1)
        if zone.index == 0:
            result.thing(sx, sy, height, 1)
        if len(layout.zones) > 1:
            result.thing(sx, sy + tile_units * 0.3, height, 15000,
                         special=70, arg0=(zone.index + 1) % len(layout.zones) + 1)
    return result, slabs


def export_doom(layout, output, name, tile_units=64):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    model, slabs = build_doom(layout, tile_units)
    text = model.text()
    wad = wad_bytes([("MAP01", b""), ("TEXTMAP", text.encode()), ("ENDMAP", b"")])
    path = output / f"{name}.pk3"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("maps/MAP01.wad", wad)
        archive.writestr("MAPINFO", f"map MAP01 {json.dumps(name)} {{ levelnum = 1 }}\n")
        archive.writestr("DECORATE", """actor DMMFloorLift 15000
{
  Radius 8
  Height 48
  +NOGRAVITY
  +USESPECIAL
  States { Spawn: TLMP A -1
    Stop
  }
}
""")
        for texture, color, accent in (
            ("DMMFLOOR", (83, 91, 103), (48, 55, 65)),
            ("DMMWALL", (122, 139, 149), (65, 78, 89)),
            ("DMMCEIL", (55, 64, 75), (43, 50, 60)),
        ):
            archive.writestr(f"textures/{texture}.png", checker_png(color, accent))
    (output / "TEXTMAP.txt").write_text(text, encoding="utf-8")
    report = {**layout.manifest(), "format": "GZDoom UDMF", "tileUnits": tile_units,
              "levelHeight": 128, "solid3dFloors": slabs, "sectors": len(model.sectors),
              "linedefs": len(model.lines), "mode": "traversable blockout"}
    (output / "gameplay.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    (output / "README.txt").write_text(
        f'Run: gzdoom -iwad doom2.wad -file "{name}.pk3" +map MAP01\n'
        "Freedoom 2 can also supply the IWAD. This targets GZDoom, not vanilla Doom.\n"
        "Stacked decks use solid 3D floors. Each disconnected walkable area gets a\n"
        "lamp: face it and press Use to travel to the next area/deck in a cycle.\n"
        "Doors are open passages. Sprites, mobs, machinery logic, enemies and objectives\n"
        "are not converted: this is an editable gameplay blockout with generated textures.\n"
        "Open the PK3 in Ultimate Doom Builder to add Doom-specific gameplay.\n", encoding="utf-8")
    return path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dmm", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    source = Path(args.dmm)
    print(export_doom(make_layout(parse_dmm(source).cells), args.output, source.stem))
