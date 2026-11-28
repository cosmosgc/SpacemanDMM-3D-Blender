"""Generate a GZDoom UDMF/PK3 gameplay map, including solid stacked floors."""

import argparse
from collections import Counter
from contextlib import contextmanager
from dataclasses import replace
import hashlib
import json
import math
from pathlib import Path
import struct
import subprocess
import tempfile
import zipfile
import zlib

from appearance import appearance_rgba
from dmm import Atom, parse_dmm
from doom_textures import (composite_rgba, crop_frame, decode_png, encode_png, has_partial_alpha,
                           scale_rgba, tint_rgba)
from entity_placement import (classify, direction_value, entity_direction,
                              is_type, load_rules, place)
from gameplay import GameplayLayout, make_layout


DIRS = ((-1, 0), (0, 1), (1, 0), (0, -1))
FACE_DIRECTION = {(0, 1): 1, (0, -1): 2, (1, 0): 4, (-1, 0): 8}
DOOM_ANGLE = {1: 90, 2: 270, 4: 0, 8: 180, 5: 45, 6: 315, 9: 135, 10: 225}
BASE36 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
# Doom rotations run front, front-left, left, back-left, back, back-right,
# right, front-right. SS13's south-facing art is the front view.
ROTATION_DIRECTIONS = (2, 6, 4, 5, 1, 9, 8, 10)
DECORATE_LAMP = """actor DMMFloorLift 15000
{
  Radius 8
  Height 48
  +NOGRAVITY
  +USESPECIAL
  States { Spawn: TLMP A -1
    Stop
  }
}
"""


def animation_schedule(state):
    """DMI deciseconds -> Doom's 35 Hz ticks, preserving cumulative timing."""
    frames = list(range(state.frames))
    if state.rewind and state.frames > 2:
        frames += list(range(state.frames - 2, 0, -1))
    result, elapsed, previous = [], 0.0, 0
    for frame in frames:
        delay = state.delays[frame % len(state.delays)] if state.delays else 1.0
        if not math.isfinite(delay) or delay <= 0:
            raise ValueError(f"Invalid DMI delay in {state.name!r}: {delay}")
        elapsed += delay * 3.5
        end = max(previous + 1, round(elapsed))
        result.append((frame, end - previous))
        previous = end
    return result


def compose_animations(layers):
    """Composite independently timed floor layers over their common repeat cycle."""
    periods = [sum(ticks for _, ticks in schedule) if len(frames) > 1 else 1
               for (frames, schedule), _, _ in layers]
    period = math.lcm(*periods)
    if period > 35000:
        raise ValueError("Combined DMI floor animation exceeds 1000 seconds; simplify this tile's layers")
    boundaries = {0, period}
    for ((frames, schedule), _, _), duration in zip(layers, periods):
        if len(frames) == 1:
            continue
        for start in range(0, period, duration):
            time = start
            for _, ticks in schedule:
                boundaries.add(time)
                time += ticks
    if len(boundaries) > 8193:
        raise ValueError("Combined DMI floor animation exceeds 8192 frames")
    times = sorted(boundaries)
    frames, sequence, cache = [], [], {}
    for start, end in zip(times, times[1:]):
        selected = []
        for ((images, schedule), px, py), duration in zip(layers, periods):
            time = start % duration
            index = schedule[-1][0]
            for candidate, ticks in schedule:
                if time < ticks:
                    index = candidate
                    break
                time -= ticks
            selected.append((images[index], px, py))
        image = selected[0][0]
        for overlay, px, py in selected[1:]:
            image = composite_rgba(image, overlay,
                                   round(px * image[0] + (image[0] - overlay[0]) / 2),
                                   round(-py * image[1] + (image[1] - overlay[1]) / 2))
        if image not in cache:
            cache[image] = len(frames)
            frames.append(image)
        index = cache[image]
        if sequence and sequence[-1][0] == index:
            sequence[-1] = index, sequence[-1][1] + end - start
        else:
            sequence.append((index, end - start))
    return frames, sequence


def wad_bytes(lumps):
    body = bytearray()
    directory = bytearray()
    for name, data in lumps:
        directory.extend(struct.pack("<ii8s", 12 + len(body), len(data), name.encode("ascii").ljust(8, b"\0")))
        body.extend(data)
    return struct.pack("<4sii", b"PWAD", len(lumps), 12 + len(body)) + body + directory


@contextmanager
def staged_archive(path):
    """Publish a complete PK3 only after every resource was successfully written."""
    with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".pk3.tmp", delete=False) as stream:
        temporary = Path(stream.name)
    try:
        with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
            yield archive
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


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

    def sector(self, bottom, top, tag=0, texturefloor="DMMFLOOR", textureceiling="DMMCEIL", light=208):
        index = len(self.sectors)
        self.sectors.append(dict(heightfloor=bottom, heightceiling=top, texturefloor=texturefloor,
                                 textureceiling=textureceiling, lightlevel=light, id=tag))
        return index

    def edge(self, a, b, sector, texture="DMMWALL"):
        a, b = self.vertex(a), self.vertex(b)
        if (a, b) in self._edges:
            raise ValueError("Duplicate oriented Doom map boundary")
        side = len(self.sides)
        self.sides.append(dict(sector=sector, texturetop=texture, texturebottom=texture,
                               texturemiddle=texture))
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

    def square(self, x, y, size, sector, texture="DMMWALL"):
        corners = ((x, y), (x, y + size), (x + size, y + size), (x + size, y))
        return [self.edge(corners[i], corners[(i + 1) % 4], sector, texture) for i in range(4)]

    def thing(self, x, y, height, kind, **fields):
        values = dict(x=x, y=y, height=height, type=kind,
                      skill1=True, skill2=True, skill3=True, skill4=True, skill5=True,
                      single=True, coop=True, dm=True)
        values.update(fields)
        values.setdefault("angle", 90)
        self.things.append(values)

    def text(self):
        lines = ['namespace = "ZDoom";']
        for kind, entries in (("vertex", self.vertices), ("sector", self.sectors), ("sidedef", self.sides),
                              ("linedef", self.lines), ("thing", self.things)):
            for entry in entries:
                lines.append(kind + " { " + " ".join(f"{key} = {json.dumps(value)};" for key, value in entry.items()) + " }")
        return "\n".join(lines) + "\n"


class DoomSurfaces:
    """Resolved source textures and decorative props for a Doom map."""

    def __init__(self, layout, cells, assets, tile_units=64, level_height=128, rules=None):
        self.layout = layout
        self.assets = assets
        self.tile_units = tile_units
        self.level_height = level_height
        self.cells = {(cell.x, cell.y, cell.z): cell for cell in cells}
        self.images = {}
        self.flat_names = set()
        self.sprites = {}
        self.actors = []
        self.things = []
        self.stats = Counter()
        self.diagnostics = []
        self.provenance = {}
        self.dmi_catalog = {}
        self.rules = rules or {}
        self._png = {}
        self._hashes = {}
        self._floors = {}
        self._walls = {}
        self._actor_by_image = {}
        self._overlays = {}
        self.asset_warnings = {}
        self._sprite_counter = 0
        self.animations = {}
        self._build_props()

    # -- texture helpers -------------------------------------------------
    def _decoded(self, path):
        if path not in self._png:
            data = Path(path).read_bytes()
            self._png[path] = decode_png(data)
            self._hashes[path] = hashlib.sha256(data).hexdigest()
        return self._png[path]

    def _record_image(self, image, info, state, direction, frame=0):
        width, height, pixels = image
        key = hashlib.sha256(struct.pack(">II", width, height) + pixels).hexdigest()
        self.provenance[key] = dict(icon=str(info.path), state=state, direction=direction,
                                    frame=frame,
                                    sourceSha256=self._hashes[info.path],
                                    width=width, height=height)
        if str(info.path) not in self.dmi_catalog:
            def metadata(entry):
                return dict(directions=entry.dirs, frames=entry.frames, delays=entry.delays,
                            loop=entry.loop, rewind=entry.rewind, movement=entry.movement)
            self.dmi_catalog[str(info.path)] = {
                "sha256": self._hashes[info.path],
                "frameSize": [info.frame_width, info.frame_height],
                "states": {name: metadata(entry) for name, entry in info.states.items()},
                "movementStates": {name: metadata(entry) for name, entry in info.movement_states.items()},
            }
        return image

    def _cell_overrides(self, cell):
        overrides = dict(cell.turf_overrides)
        if cell.turf_icon is not None:
            overrides["icon"] = cell.turf_icon
        if cell.turf_icon_state is not None:
            overrides["icon_state"] = cell.turf_icon_state
        return overrides

    def _resolved(self, type_path, overrides):
        properties = self.assets.properties(type_path)
        merged = {**properties, **overrides}
        _, unresolved = appearance_rgba(merged)
        if unresolved:
            self.asset_warnings[f"appearance:{type_path}:{unresolved}"] = dict(
                type=type_path, reason="unresolved appearance expression", fields=unresolved)
        icon = overrides.get("icon", properties.get("icon"))
        state = overrides.get("icon_state", properties.get("icon_state", properties.get("base_icon_state")))
        loaded = self.assets.turf_texture(type_path, icon, state)
        if loaded is None and state:
            loaded = self.assets.turf_texture(type_path, icon, None)
        if loaded is not None:
            info, actual = loaded
            if actual not in info.states:
                actual = ""
            if state is not None and state != actual:
                key = f"{type_path}|{icon}|{state}"
                self.asset_warnings[key] = dict(type=type_path, requested=state, resolved=actual,
                                                reason="source state fallback")
            loaded = info, actual
        return merged, loaded

    def _frame_image(self, type_path, overrides, direction, wall=False, frame=0):
        merged, loaded = self._resolved(type_path, overrides)
        if loaded is None:
            return None
        info, state_name = loaded
        direction = direction_value(merged.get("dir")) or direction
        width, height, pixels = self._decoded(info.path)
        cropped = crop_frame(width, height, pixels, info, state_name, direction, frame)
        if cropped is None:
            return None
        width, height, pixels = cropped
        color = appearance_rgba(merged)[0]
        pixels = tint_rgba(pixels, color)
        target = (self.tile_units, self.level_height) if wall else (self.tile_units, self.tile_units)
        return self._record_image(scale_rgba(width, height, pixels, *target),
                                  info, state_name, direction, frame)

    def _surface_animation(self, path, overrides, direction, wall=False, sprite=False, scale=1):
        _, loaded = self._resolved(path, overrides)
        if loaded is None:
            return None
        info, name = loaded
        state = info.states[name]
        frames = []
        for frame in range(state.frames):
            image = (self._sprite_image(path, overrides, direction, frame) if sprite else
                     self._frame_image(path, overrides, direction, wall, frame))
            if scale != 1:
                image = scale_rgba(*image, max(1, round(image[0] * scale)),
                                   max(1, round(image[1] * scale)))
            frames.append(image)
        if state.loop:
            self.asset_warnings[f"flat-loop:{path}:{name}"] = {
                "type": path, "reason": "ANIMDEFS surface animation repeats; finite DMI loop count unsupported"}
        return frames, animation_schedule(state) if state.frames > 1 else [(0, 1)]

    def _register_animation(self, prefix, frames, schedule, flat=False):
        if len(frames) == 1:
            return self._register(prefix, frames[0], flat)
        # The animation identity includes all frames/timing, not just frame zero.
        hasher = hashlib.sha256(repr(schedule).encode())
        names = []
        for image in frames:
            names.append(self._register("T", image, flat))
            hasher.update(names[-1].encode())
        name = prefix + hasher.hexdigest()[:7].upper()
        sequence = [(names[frame], ticks) for frame, ticks in schedule]
        if name in self.images and (self.images[name] != frames[0] or self.animations.get(name) != sequence):
            raise ValueError("Animated material resource hash collision")
        self.images[name] = frames[0]
        if flat:
            self.flat_names.add(name)
        self.animations[name] = sequence
        return name

    def animdefs(self):
        lines = []
        for name, sequence in sorted(self.animations.items()):
            kinds = ("texture", "flat") if name in self.flat_names else ("texture",)
            for kind in kinds:
                lines.append(f"{kind} {name}")
                lines.extend(f"  pic {frame} tics {ticks}" for frame, ticks in sequence)
        return "\n".join(lines) + "\n"

    def _register(self, prefix, image, flat=False):
        width, height, pixels = image
        digest = hashlib.sha1(struct.pack(">II", width, height) + pixels).hexdigest().upper()
        name = prefix + digest[:7]
        if name in self.images and self.images[name] != image:
            for salt in range(1, 100):
                candidate = prefix + hashlib.sha1((digest + str(salt)).encode()).hexdigest()[:7].upper()
                if candidate not in self.images or self.images[candidate] == image:
                    name = candidate
                    break
            else:
                raise ValueError("Doom material resource hash collision")
        self.images[name] = image
        if flat:
            self.flat_names.add(name)
        return name

    def floor(self, x, y, z):
        key = (x, y, z)
        if key not in self._floors:
            cell = self.cells.get(key)
            animation = None
            if cell is not None:
                direction = direction_value(cell.turf_overrides.get("dir")) or 2
                animation = self._surface_animation(cell.turf, self._cell_overrides(cell), direction)
            if animation is None:
                self.stats["fallback_floors"] += 1
                if not self._overlays.get(key):
                    self._floors[key] = "DMMFLOOR"
                    return "DMMFLOOR"
                fallback = scale_rgba(*decode_png(checker_png((83, 91, 103), (48, 55, 65))),
                                      self.tile_units, self.tile_units)
                animation = [fallback], [(0, 1)]
            layers = [(animation, 0, 0), *self._overlays.get(key, ())]
            frames, schedule = compose_animations(layers)
            self._floors[key] = self._register_animation("F", frames, schedule, flat=True)
        return self._floors[key]

    def wall(self, x, y, dx, dy):
        """Texture for the face between floor (x,y) and its neighbour (x+dx,y+dy)."""
        key = (x, y, dx, dy)
        if key in self._walls:
            return self._walls[key]
        texture = "DMMWALL"
        for z in self.layout.levels:
            neighbor = self.cells.get((x + dx, y + dy, z))
            if neighbor is not None and is_type(neighbor.turf, "/turf/closed"):
                direction = FACE_DIRECTION.get((-dx, -dy), 2)
                animation = self._surface_animation(neighbor.turf, self._cell_overrides(neighbor),
                                                    direction, wall=True)
                if animation is not None:
                    texture = self._register_animation("W", *animation)
                else:
                    self.stats["fallback_walls"] += 1
                break
        self._walls[key] = texture
        return texture

    # -- decorative props ------------------------------------------------
    def _sprite_name(self, index):
        digits = []
        value = index
        for _ in range(3):
            digits.append(BASE36[value % 36])
            value //= 36
        return "P" + "".join(reversed(digits))

    def _add_actor(self, image, collision=None, animation=None):
        width, height, pixels = image
        views, schedule, loop, rewind, opacity = animation or ([{0: image}], [(0, -1)], 0, False, 1.0)
        hasher = hashlib.sha256(repr((collision, schedule, loop, rewind, opacity)).encode())
        for frame in views:
            for rotation, (w, h, rgba) in sorted(frame.items()):
                hasher.update(struct.pack(">III", rotation, w, h) + rgba)
        digest = hasher.hexdigest()
        if digest in self._actor_by_image:
            return self._actor_by_image[digest]
        if len(self.actors) >= 16000:
            raise ValueError("Doom actor range exhausted (16000..31999)")
        index = len(self.actors)
        actor = {
            "name": f"DMMProp{index:04d}",
            "number": 16000 + index,
            "height": collision[1] if collision else max(8, min(254, height)),
            "radius": collision[0] if collision else 1,
            "solid": collision is not None,
            "translucent": opacity < 1 or any(has_partial_alpha(view[2]) for frame in views for view in frame.values()),
            "opacity": opacity,
        }
        frame_names = []
        for frame_index, frame in enumerate(views):
            if frame_index % 26 == 0:
                if self._sprite_counter >= 36 ** 3:
                    raise ValueError("Doom sprite namespace exhausted")
                prefix = self._sprite_name(self._sprite_counter)
                self._sprite_counter += 1
            letter = chr(ord("A") + frame_index % 26)
            frame_names.append((prefix, letter))
            for rotation, view in frame.items():
                self.sprites[f"{prefix}{letter}{rotation}"] = view
        actor["states"] = [(*frame_names[frame], ticks) for frame, ticks in schedule]
        actor["loop"] = loop
        actor["rewind"] = rewind
        actor["sprite"] = frame_names[0][0]
        self.actors.append(actor)
        self._actor_by_image[digest] = actor
        return actor

    def _build_props(self):
        walls = {(x, y, z) for z, points in self.layout.walls.items() for x, y in points}
        for cell in sorted(self.cells.values(), key=lambda c: (c.z, c.y, c.x)):
            object_indices = [i for i, atom in enumerate(cell.atoms) if atom.path.startswith("/obj/")]
            for index, path in enumerate(cell.objects):
                atom_index = object_indices[index] if object_indices else f"obj:{index}"
                diagnostic = dict(id=f"{cell.x}:{cell.y}:{cell.z}:{atom_index}",
                                  xyz=[cell.x, cell.y, cell.z], type=path, objectIndex=index)
                self.diagnostics.append(diagnostic)
                overrides = cell.object_overrides[index] if index < len(cell.object_overrides) else {}
                properties = self.assets.properties(path)
                merged = {**properties, **overrides}
                rule = classify(path, merged, self.rules)
                if rule.mode in ("skip", "underfloor"):
                    self.stats["skipped"] += 1
                    diagnostic.update(status="skipped", reason=rule.reason)
                    continue
                if is_type(path, "/obj/machinery/door"):
                    self.stats["open_doors"] += 1
                    diagnostic.update(status="skipped", reason="static-open door fallback")
                    continue
                mapped = cell.object_directions[index] if index < len(cell.object_directions) else None
                direction = entity_direction(path, merged, mapped)
                placement = place(rule, cell, walls, direction, {**merged, "_path": path}, index)
                px, py = cell.x + placement.x, cell.y + placement.y
                tile = (int(px + 0.5), int(py + 0.5))
                bake_floor = rule.mode == "floor" and not is_type(path, "/obj/structure/table")
                if not bake_floor and tile not in self.layout.floors.get(cell.z, ()):
                    self.stats["outside_floor"] += 1
                    diagnostic.update(status="skipped", reason="no supporting playable floor")
                    continue
                image = self._sprite_image(path, overrides, direction)
                if image is None:
                    self.stats["missing"] += 1
                    diagnostic.update(status="unresolved", reason="no resolvable icon/state")
                    continue
                if rule.scale != 1:
                    image = scale_rgba(*image, max(1, round(image[0] * rule.scale)),
                                       max(1, round(image[1] * rule.scale)))
                if bake_floor:
                    animation = self._surface_animation(path, overrides, direction,
                                                        sprite=True, scale=rule.scale)
                    half_width = image[0] / self.tile_units / 2
                    half_height = image[1] / self.tile_units / 2
                    targets = []
                    for ty in range(math.floor(py - half_height + .5), math.ceil(py + half_height + .5)):
                        for tx in range(math.floor(px - half_width + .5), math.ceil(px + half_width + .5)):
                            if (tx, ty) not in self.layout.floors.get(cell.z, ()):
                                continue
                            targets.append([tx, ty, cell.z])
                            self._overlays.setdefault((tx, ty, cell.z), []).append(
                                (animation, px - tx, py - ty))
                    if not targets:
                        self.stats["outside_floor"] += 1
                        diagnostic.update(status="skipped", reason="no playable floor under image footprint")
                        continue
                    diagnostic.update(status="exported", reason="baked floor surface", tiles=targets)
                    self.stats["baked_floor_objects"] += 1
                    continue
                collision = None
                # Explicit gameplay proxies; source sprite bounds are not collision.
                for prefix, radius, height in (
                    ("/obj/structure/window", 30, 64), ("/obj/structure/grille", 30, 64),
                    ("/obj/structure/table", 18, 32), ("/obj/structure/closet", 22, 56),
                    ("/obj/machinery/vending", 22, 64), ("/obj/machinery/computer", 20, 48),
                ):
                    if is_type(path, prefix) and rule.mode != "wall":
                        collision = (radius * self.tile_units / 64,
                                     height * self.tile_units / 64)
                        break
                animation = self._sprite_animation(path, overrides, rule.scale)
                actor = self._add_actor(image, collision, animation)
                level_index = self.layout.levels.index(cell.z)
                level_z = level_index * self.level_height
                z = level_z + placement.z * self.tile_units
                if rule.mode == "wall":
                    z += self.level_height * 0.4
                    if not placement.wall_found:
                        self.stats["missing_wall_support"] += 1
                self.things.append({
                    "tile": tile, "path": path, "sourceZ": cell.z,
                    "x": px, "y": py, "z": z,
                    "actor": actor["number"], "angle": DOOM_ANGLE.get(direction, 90),
                    "collision": collision,
                })
                diagnostic.update(status="exported", reason="directional/animated billboard",
                                  actor=actor["number"], placement=rule.mode,
                                  wallSupport=placement.wall_found, overrides=overrides,
                                  collision=collision)
                self.stats["props"] += 1

    def _sprite_image(self, type_path, overrides, direction, frame=0, bake_opacity=True):
        merged, loaded = self._resolved(type_path, overrides)
        if loaded is None:
            return None
        info, state_name = loaded
        width, height, pixels = self._decoded(info.path)
        cropped = crop_frame(width, height, pixels, info, state_name, direction, frame)
        if cropped is None:
            return None
        width, height, pixels = cropped
        rgba = appearance_rgba(merged)[0]
        pixels = tint_rgba(pixels, rgba if bake_opacity else (*rgba[:3], 1))
        # Preserve native aspect ratio and the configured map scale.
        factor = self.tile_units / 32
        return self._record_image(scale_rgba(width, height, pixels, max(1, round(width * factor)),
                                             max(1, round(height * factor))), info, state_name, direction, frame)

    def _sprite_animation(self, path, overrides, scale):
        merged, loaded = self._resolved(path, overrides)
        info, state_name = loaded
        state = info.states[state_name]
        views = []
        for frame in range(state.frames):
            rotations = {}
            for rotation, direction in (enumerate(ROTATION_DIRECTIONS, 1)
                                         if state.dirs > 1 else [(0, 2)]):
                if state.dirs == 4:
                    direction = {6: 2, 5: 4, 9: 1, 10: 8}.get(direction, direction)
                image = self._sprite_image(path, overrides, direction, frame, bake_opacity=False)
                if scale != 1:
                    image = scale_rgba(*image, max(1, round(image[0] * scale)),
                                       max(1, round(image[1] * scale)))
                rotations[rotation] = image
            views.append(rotations)
        if state.movement:
            self.asset_warnings[f"movement:{path}:{state_name}"] = {
                "type": path, "reason": "movement-only DMI state played as static-prop animation"}
        return (views, animation_schedule(state) if state.frames > 1 else [(0, -1)],
                state.loop, state.rewind, appearance_rgba(merged)[0][3])

    def decorate(self):
        lines = []
        for actor in self.actors:
            style = 'RenderStyle "Translucent"' if actor["translucent"] else 'RenderStyle "Normal"'
            states = actor["states"]
            if actor["loop"] > 100:
                raise ValueError("DMI finite loop count exceeds 100; refusing excessive DECORATE output")
            sequence = states * max(1, actor["loop"])
            if actor["loop"] and actor["rewind"] and len(states) > 1:
                sequence.append((*states[0][:2], -1))
            state_text = "".join(f"    {sprite} {frame} {ticks}\n" for sprite, frame, ticks in sequence)
            ending = "Wait" if len(states) == 1 or actor["loop"] else "Loop"
            lines.append(
                f'actor {actor["name"]} {actor["number"]}\n'
                "{\n"
                f'  Radius {actor["radius"]}\n'
                f'  Height {actor["height"]}\n'
                f'  Alpha {actor["opacity"]:.8f}\n'
                "  +NOGRAVITY\n"
                + ("  +SOLID\n" if actor["solid"] else "")
                + f"  {style}\n"
                "  States {\n  Spawn:\n"
                + state_text + f"    {ending}\n"
                + "  }\n"
                "}\n")
        return "".join(lines)


def build_doom(layout, tile_units=64, level_height=128, surfaces=None, debug_portals=False, start_zone=0):
    if tile_units < 48 or level_height < 72:
        raise ValueError("Doom needs tiles >= 48 units and levels >= 72 units for player clearance")
    if not 0 <= start_zone < len(layout.zones):
        raise ValueError(f"Start zone must be in 0..{len(layout.zones) - 1}")
    result = Udmf()
    coordinates = set().union(*layout.floors.values())
    columns = {point: tuple(point in layout.floors[z] for z in layout.levels) for point in coordinates}
    keys = {}
    for point, profile in columns.items():
        textures = tuple(surfaces.floor(point[0], point[1], z) if point in layout.floors[z] else None
                         for z in layout.levels) if surfaces else tuple(None for _ in layout.levels)
        closed = tuple(point in layout.walls[z] for z in layout.levels)
        areas = tuple(surfaces.cells[point[0], point[1], z].area
                      if (point[0], point[1], z) in surfaces.cells else None
                      for z in layout.levels) if surfaces else ()
        keys[point] = (profile, textures, closed, areas)

    # A sector is a connected compatible region, never a global material bucket.
    signatures = keys
    keys = {}
    sector_map = {}
    for point in sorted(signatures):
        if point in keys:
            continue
        signature = signatures[point]
        key = (*signature, len(sector_map))
        queue = [point]
        keys[point] = key
        while queue:
            x, y = queue.pop()
            for dx, dy in DIRS:
                neighbor = x + dx, y + dy
                if neighbor not in keys and signatures.get(neighbor) == signature:
                    keys[neighbor] = key
                    queue.append(neighbor)
        profile, textures, _, _ = signature
        first, last = profile.index(True), len(profile) - 1 - profile[::-1].index(True)
        sector_map[key] = result.sector(
            first * level_height, (last + 1) * level_height, tag=len(sector_map) + 1,
            texturefloor=textures[first] or "DMMFLOOR")

    ox, oy = layout.origin
    for (x, y), key in sorted(keys.items()):
        sector = sector_map[key]
        left, bottom = (x - ox - 0.5) * tile_units, (y - oy - 0.5) * tile_units
        corners = ((left, bottom), (left, bottom + tile_units),
                   (left + tile_units, bottom + tile_units), (left + tile_units, bottom))
        for i, (dx, dy) in enumerate(DIRS):
            if keys.get((x + dx, y + dy)) != key:
                texture = surfaces.wall(x, y, dx, dy) if surfaces else "DMMWALL"
                result.edge(corners[i], corners[(i + 1) % 4], sector, texture)

    # Control sectors live outside the playable boundary. Each sector gets its
    # own tagged control lines so different deck materials stay independent.
    control_x = (max(x for x, _ in columns) - ox + 4) * tile_units
    slabs = []
    for key, sector in sector_map.items():
        profile, textures, closed, _, _ = key
        first, last = profile.index(True), len(profile) - 1 - profile[::-1].index(True)
        intervals = []
        for i in range(first + 1, last + 1):
            if profile[i]:
                interval = (i * level_height - 8, i * level_height, textures[i] or "DMMFLOOR")
            elif closed[i]:
                interval = (i * level_height, (i + 1) * level_height, "DMMCEIL")
            else:
                # Open space, shafts and absent template cells are air, not solids.
                continue
            if intervals and interval[0] <= intervals[-1][1]:
                bottom, top, top_texture = intervals[-1]
                intervals[-1] = (bottom, max(top, interval[1]),
                                 interval[2] if interval[1] >= top else top_texture)
            else:
                intervals.append(interval)
        for bottom, top, top_texture in intervals:
            # Merge overlapping solids so a missing deck and the next floor do
            # not create intersecting 3D-floor control volumes.
            control = result.sector(bottom, top, texturefloor="DMMCEIL", textureceiling=top_texture)
            line = result.square(control_x, len(slabs) * 32, 16, control)[0]
            tag = result.sectors[sector]["id"]
            if tag > 65535:
                raise ValueError("Stacked map exceeds the 65535 target tag limit")
            result.lines[line].update(special=160, arg0=tag & 255,
                                      arg1=1, arg2=0, arg3=255, arg4=tag >> 8)
            slabs.append(dict(target=sector, bottom=bottom, top=top, control=control))

    for zone in layout.zones:
        x, y = zone.spawn
        if surfaces:
            solid = [prop for prop in surfaces.things
                     if prop["sourceZ"] == zone.z and prop["collision"]]
            def safe(point):
                return all(abs((point[0] - prop["x"]) * tile_units) >= 16 + prop["collision"][0]
                           or abs((point[1] - prop["y"]) * tile_units) >= 16 + prop["collision"][0]
                           for prop in solid)
            choices = sorted(zone.tiles, key=lambda p: (
                p != zone.spawn,
                sum((p[0] + dx, p[1] + dy) not in zone.tiles for dx, dy in DIRS),
                (p[0] - x) ** 2 + (p[1] - y) ** 2, p))
            spawn = next((point for point in choices if safe(point)), None)
            if spawn is None:
                raise ValueError(f"No prop-clear spawn in zone {zone.index} on source Z{zone.z}")
            x, y = spawn
        sx, sy = (x - ox) * tile_units, (y - oy) * tile_units
        sector = sector_map[keys[x, y]]
        height = zone.level_index * level_height - result.sectors[sector]["heightfloor"]
        # 9044 is TeleportDest with Z: ordinary type 14 would land on the bottom deck.
        result.thing(sx, sy, height, 9044, id=zone.index + 1)
        if zone.index == start_zone:
            result.thing(sx, sy, height, 1)
        if debug_portals and len(layout.zones) > 1:
            result.thing(sx + tile_units * 0.3, sy, height, 15000,
                         special=70, arg0=(zone.index + 1) % len(layout.zones) + 1)

    if surfaces is not None:
        for prop in surfaces.things:
            tile = prop["tile"]
            key = keys.get(tile)
            if key is None:
                continue
            sector = sector_map[key]
            height = prop["z"] - result.sectors[sector]["heightfloor"]
            result.thing((prop["x"] - ox) * tile_units, (prop["y"] - oy) * tile_units,
                         height, prop["actor"], angle=prop["angle"])
    # Source tiles are centered on integer coordinates. Align image corners to
    # the half-tile boundaries, including textures transferred from 3D controls.
    for sector in result.sectors:
        sector.update(xpanningfloor=tile_units / 2, ypanningfloor=tile_units / 2,
                      xpanningceiling=tile_units / 2, ypanningceiling=tile_units / 2)
    return result, slabs


def validate_doom(model, slabs, surfaces=None):
    """Reject broken references, open sector rings and invalid control volumes."""
    textures = {"DMMFLOOR", "DMMCEIL", "DMMWALL", "-"}
    actors = {1, 9044, 15000}
    if surfaces:
        textures.update(surfaces.images)
        actors.update(actor["number"] for actor in surfaces.actors)
    balance = Counter()
    for line in model.lines:
        for key in ("v1", "v2"):
            if not 0 <= line[key] < len(model.vertices):
                raise ValueError("Invalid linedef vertex")
        if line["v1"] == line["v2"]:
            raise ValueError("Zero-length linedef")
        for side_key, sign in (("sidefront", 1), ("sideback", -1)):
            if side_key not in line:
                continue
            side_index = line[side_key]
            if not 0 <= side_index < len(model.sides):
                raise ValueError("Invalid sidedef index")
            sector = model.sides[side_index]["sector"]
            if not 0 <= sector < len(model.sectors):
                raise ValueError("Invalid sector index")
            balance[sector, line["v1"]] += sign
            balance[sector, line["v2"]] -= sign
    if any(balance.values()):
        raise ValueError("Unclosed sector boundary")
    for record in [*model.sectors, *model.sides]:
        for key, value in record.items():
            if key.startswith("texture") and value not in textures:
                raise ValueError(f"Missing texture reference: {value}")
    if any(thing["type"] not in actors for thing in model.things):
        raise ValueError("Unregistered thing type")
    by_target = {}
    for slab in slabs:
        if slab["bottom"] >= slab["top"]:
            raise ValueError("Non-positive solid volume")
        by_target.setdefault(slab["target"], []).append((slab["bottom"], slab["top"]))
    for target, intervals in by_target.items():
        previous = model.sectors[target]["heightfloor"]
        for bottom, top in sorted(intervals):
            if bottom < previous:
                raise ValueError("Overlapping solid volumes")
            if 0 < bottom - previous < 56:
                raise ValueError("Insufficient player clearance between slabs")
            previous = top
    return dict(valid=True, sectors=len(model.sectors), lines=len(model.lines),
                things=len(model.things), closedBoundaries=True)


def collision_layout(layout, cells, surfaces):
    """Navigation excludes solid proxies; rendered terrain still keeps every floor."""
    blocked = set()
    for prop in surfaces.things:
        if not prop["collision"]:
            continue
        radius = (16 + prop["collision"][0]) / surfaces.tile_units
        for y in range(math.floor(prop["y"] - radius), math.ceil(prop["y"] + radius) + 1):
            for x in range(math.floor(prop["x"] - radius), math.ceil(prop["x"] + radius) + 1):
                if abs(x - prop["x"]) < radius and abs(y - prop["y"]) < radius:
                    blocked.add((x, y, prop["sourceZ"]))
    navigation = make_layout([
        replace(cell, turf="/turf/closed/doom_collision")
        if (cell.x, cell.y, cell.z) in blocked else cell for cell in cells
    ])
    return GameplayLayout(layout.levels, layout.floors, layout.walls, navigation.zones, layout.origin)


def atom_accounting(cells, layout, surfaces):
    """Report an outcome for every original ordered atom, including unsupported types."""
    objects = {(tuple(record["xyz"]), record["objectIndex"]): record
               for record in surfaces.diagnostics} if surfaces else {}
    records = []
    for cell in sorted(cells or (), key=lambda c: (c.z, c.y, c.x)):
        xyz = cell.x, cell.y, cell.z
        atoms = cell.atoms or (Atom(cell.turf), *(Atom(path) for path in cell.objects),
                               *((Atom(cell.area),) if cell.area else ()))
        object_index = 0
        for index, atom in enumerate(atoms):
            record = dict(id=f"{cell.x}:{cell.y}:{cell.z}:{index}", xyz=list(xyz),
                          type=atom.path, overrides=atom.overrides,
                          sourceOrder="original" if cell.atoms else "synthetic")
            supported = {"name", "icon", "icon_state", "dir", "pixel_x", "pixel_y", "pixel_z",
                         "layer", "plane", "piping_layer", "hide", "invisibility", "color", "alpha"}
            record["unsupportedOverrides"] = {key: value for key, value in atom.overrides.items()
                                               if key not in supported}
            if atom.path.startswith("/obj/"):
                outcome = objects.get((xyz, object_index))
                record.update(status=outcome["status"] if outcome else "skipped",
                              reason=outcome["reason"] if outcome else "blockout without source assets")
                object_index += 1
            elif atom.path.startswith("/turf/"):
                if (cell.x, cell.y) in layout.floors[cell.z]:
                    name = surfaces._floors.get(xyz, "DMMFLOOR") if surfaces else "DMMFLOOR"
                    record.update(status="exported" if name != "DMMFLOOR" else "proxy",
                                  reason="floor surface", material=name)
                elif (cell.x, cell.y) in layout.walls[cell.z]:
                    record.update(status="exported", reason="wall boundary/solid volume")
                else:
                    record.update(status="skipped", reason="void or template: no floor invented")
            elif atom.path == "/area" or atom.path.startswith("/area/"):
                record.update(status="metadata", reason="area identity retained")
            else:
                record.update(status="skipped", reason="unsupported source atom category")
            records.append(record)
    return records


def export_doom(layout, output, name, tile_units=64, level_height=128, cells=None, assets=None,
                rules=None, debug_portals=False, strict_assets=False, start_zone=0):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    if strict_assets and not (cells and assets):
        raise ValueError("--strict-assets requires a codebase and source cells")
    surfaces = DoomSurfaces(layout, cells, assets, tile_units, level_height, rules) if cells and assets else None
    if surfaces:
        layout = collision_layout(layout, cells, surfaces)
    model, slabs = build_doom(layout, tile_units, level_height, surfaces, debug_portals, start_zone)
    validation = validate_doom(model, slabs, surfaces)
    if strict_assets and (surfaces.asset_warnings or any(surfaces.stats[key] for key in
                         ("missing", "fallback_floors", "fallback_walls"))):
        raise ValueError(f"Strict asset validation failed: {dict(surfaces.stats)}; "
                         f"{len(surfaces.asset_warnings)} state fallbacks")
    revision = None
    if assets:
        try:
            revision = subprocess.run(["git", "-C", str(assets.root), "rev-parse", "HEAD"],
                                      capture_output=True, text=True, check=True).stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            pass
    diagnostics = {
        "schemaVersion": 1, "sourceRevision": revision,
        "objects": surfaces.diagnostics if surfaces else [],
        "assetFallbacks": list(surfaces.asset_warnings.values()) if surfaces else [],
        "unsupported": [
            "DM runtime initialization, machinery logic, mobs and objectives",
            "Source-linked stairs/elevators; travel lamps are debug exploration only",
            "Moving doors: static-open fallback",
            "Wall fixtures use camera-facing billboards, not wall-aligned models",
            "Windows/grilles use full-tile actor collision proxies, including directional windows",
            "Per-deck wall art on overlapping XY boundaries; lowest resolved wall is used",
            "Source wall sprites stretched vertically; authored side views are not available",
            "Runtime appearance transforms/overlays, source layer sorting and gameplay-driven state changes",
        ],
        "validation": validation,
        "portalPolicy": "debug cycle" if debug_portals else "none; isolated regions reported",
        "unlinkedZones": [zone.index for zone in layout.zones if zone.index != start_zone] if not debug_portals else [],
        "deckMapping": [{"sourceZ": z, "base": i * level_height} for i, z in enumerate(layout.levels)],
    }
    diagnostics["atoms"] = atom_accounting(cells, layout, surfaces)
    diagnostics["atomCounts"] = dict(Counter(record["status"] for record in diagnostics["atoms"]))
    diagnostics["sourceAtomCount"] = len(diagnostics["atoms"])
    provenance = {"sourceRoot": str(assets.root) if assets else None, "revision": revision,
                  "images": list(surfaces.provenance.values()) if surfaces else [],
                  "dmiCatalog": surfaces.dmi_catalog if surfaces else {},
                  "resources": {}}
    if surfaces:
        for resource, image in {**surfaces.images, **surfaces.sprites}.items():
            w, h, pixels = image
            provenance["resources"][resource] = hashlib.sha256(struct.pack(">II", w, h) + pixels).hexdigest()
    text = model.text()
    wad = wad_bytes([("MAP01", b""), ("TEXTMAP", text.encode()), ("ENDMAP", b"")])
    path = output / f"{name}.pk3"
    with staged_archive(path) as archive:
        # Keep the WAD at the archive root: Zandronum 3.1 (and older ZDoom
        # derivatives) do not scan the maps/ folder inside PK3s.
        archive.writestr("MAP01.wad", wad)
        archive.writestr("MAPINFO", f"map MAP01 {json.dumps(name)} {{ levelnum = 1 }}\n")
        archive.writestr("DECORATE", DECORATE_LAMP + (surfaces.decorate() if surfaces else ""))
        if surfaces and surfaces.animations:
            archive.writestr("ANIMDEFS", surfaces.animdefs())
        archive.writestr("docs/diagnostics.json", json.dumps(diagnostics, indent=2))
        archive.writestr("docs/provenance.json", json.dumps(provenance, indent=2))
        archive.writestr("docs/attribution.txt",
                         f"Source assets: {provenance['sourceRoot']}\nRevision: {revision}\n"
                         "Art remains under its source codebase's licenses; see that repository's "
                         "LICENSE/COPYING and per-asset attribution. Generated checker art is procedural.\n")
        for texture, color, accent in (
            ("DMMFLOOR", (83, 91, 103), (48, 55, 65)),
            ("DMMWALL", (122, 139, 149), (65, 78, 89)),
            ("DMMCEIL", (55, 64, 75), (43, 50, 60)),
        ):
            archive.writestr(f"textures/{texture}.png", checker_png(color, accent))
        if surfaces is not None:
            for texture, (width, height, pixels) in surfaces.images.items():
                data = encode_png(width, height, pixels)
                archive.writestr(f"textures/{texture}.png", data)
                if texture in surfaces.flat_names:
                    archive.writestr(f"flats/{texture}.png", data)
            for sprite, (width, height, pixels) in surfaces.sprites.items():
                archive.writestr(f"sprites/{sprite}.png",
                                 encode_png(width, height, pixels, offset=(width // 2, height)))
    (output / "TEXTMAP.txt").write_text(text, encoding="utf-8")
    report = {**layout.manifest(), "format": "GZDoom UDMF", "tileUnits": tile_units,
              "levelHeight": level_height, "solid3dFloors": slabs, "sectors": len(model.sectors),
              "linedefs": len(model.lines), "mode": "textured exploration" if surfaces else "blockout",
              "textured": surfaces is not None, "validation": validation, "startZone": start_zone,
              "portalPolicy": diagnostics["portalPolicy"], "deckMapping": diagnostics["deckMapping"]}
    for zone, destination in zip(report["zones"], (t for t in model.things if t["type"] == 9044)):
        zone["spawn"] = [destination["x"] / tile_units + layout.origin[0],
                         destination["y"] / tile_units + layout.origin[1]]
        if not debug_portals:
            zone["destination"] = None
    if surfaces is not None:
        report.update({"textures": len(surfaces.images), "sprites": len(surfaces.sprites),
                       "actorClasses": len(surfaces.actors), "animatedSurfaces": len(surfaces.animations),
                       "animatedActors": sum(len(actor["states"]) > 1 for actor in surfaces.actors),
                       "props": len(surfaces.things), "propStats": dict(surfaces.stats)})
    (output / "gameplay.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    (output / "diagnostics.json").write_text(json.dumps(diagnostics, indent=2), encoding="utf-8")
    (output / "provenance.json").write_text(json.dumps(provenance, indent=2), encoding="utf-8")
    (output / "README.txt").write_text(
        f'Run: gzdoom -iwad doom2.wad -file "{name}.pk3" +map MAP01\n'
        "Zandronum 3.1 also works; use -warp 1 there. Freedoom 2 can supply the IWAD.\n"
        "Stacked decks use solid 3D floors. With --debug-portals, each disconnected\n"
        "area gets a lamp: press Use to travel to the next area/deck in a cycle.\n"
        "Doors are open passages. Station textures/props come from the resolved\n"
        "codebase when the export was given one; otherwise generated textures are used.\n"
        "Mobs, machinery logic, enemies and objectives are not converted: this is an\n"
        "editable gameplay map with static props and explicit furniture/glass collision proxies.\n"
        "See diagnostics.json for unsupported features and provenance.json for source assets.\n"
        "Open the PK3 in Ultimate Doom Builder to add Doom-specific gameplay.\n", encoding="utf-8")
    return path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dmm", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--codebase", help="Resolve turf/wall textures and props from this SS13 codebase")
    parser.add_argument("--tile-units", type=int, default=64)
    parser.add_argument("--level-height", type=int, default=128)
    parser.add_argument("--placement-rules", help="Shared longest-prefix placement rules JSON")
    parser.add_argument("--map-switch", default="map", choices=("map", "compile"))
    parser.add_argument("--debug-portals", action="store_true", help="Add exploration lamps linking all regions/decks")
    parser.add_argument("--strict-assets", action="store_true", help="Fail on missing assets or state fallbacks")
    parser.add_argument("--start-zone", type=int, default=0, help="Initial region index from gameplay.json")
    args = parser.parse_args()
    source = Path(args.dmm)
    print("PROGRESS 0/3 Reading DMM", flush=True)
    dmm = parse_dmm(source)
    assets = None
    if args.codebase:
        from source_assets import CodebaseAssets
        print("PROGRESS 1/3 Indexing source appearances", flush=True)
        assets = CodebaseAssets(args.codebase, map_switch=args.map_switch)
    print("PROGRESS 2/3 Compiling Doom geometry and DMI animation", flush=True)
    print(export_doom(make_layout(dmm.cells), args.output, source.stem,
                      args.tile_units, args.level_height,
                      cells=dmm.cells, assets=assets,
                      rules=load_rules(args.placement_rules) if args.placement_rules else None,
                      debug_portals=args.debug_portals, strict_assets=args.strict_assets,
                      start_zone=args.start_zone))
    print("PROGRESS 3/3 Doom export complete", flush=True)
