"""Shared, deterministic navigation layout for game exports (no Blender dependency)."""

from collections import deque
from dataclasses import dataclass

from entity_placement import is_type


NEIGHBORS = ((0, 1), (1, 0), (0, -1), (-1, 0))


@dataclass(frozen=True)
class Zone:
    index: int
    z: int
    level_index: int
    tiles: frozenset[tuple[int, int]]
    spawn: tuple[int, int]

    @property
    def spawn_name(self):
        return f"SS13_Spawn_{self.index:04d}"

    @property
    def portal_name(self):
        return f"SS13_Portal_{self.index:04d}"


@dataclass
class GameplayLayout:
    levels: list[int]
    floors: dict[int, set[tuple[int, int]]]
    walls: dict[int, set[tuple[int, int]]]
    zones: list[Zone]
    origin: tuple[int, int]

    def manifest(self):
        return {
            "levels": self.levels,
            "origin": list(self.origin),
            "zones": [
                {"index": zone.index, "z": zone.z, "levelIndex": zone.level_index,
                 "tiles": len(zone.tiles), "spawn": list(zone.spawn),
                 "spawnName": zone.spawn_name, "portalName": zone.portal_name,
                 "destination": (zone.index + 1) % len(self.zones)}
                for zone in self.zones
            ],
        }


def floor_cell(cell):
    if is_type(cell.turf, "/turf/closed"):
        return False
    # Catwalk/lattice surfaces remain usable over space.
    if any(is_type(path, prefix) for path in cell.objects
           for prefix in ("/obj/structure/lattice", "/obj/structure/catwalk", "/obj/structure/grating")):
        return True
    return not any(is_type(cell.turf, path) for path in (
        "/turf/open/space", "/turf/space", "/turf/template_noop", "/turf/open/openspace",
        "/turf/open/chasm", "/turf/open/lava",
    ))


def rectangles(tiles):
    """Greedy, exact rectangular cover. Never bridges a hole or a disconnected island."""
    remaining = set(tiles)
    while remaining:
        x, y = min(remaining, key=lambda p: (p[1], p[0]))
        width = 1
        while (x + width, y) in remaining:
            width += 1
        height = 1
        while all((xx, y + height) in remaining for xx in range(x, x + width)):
            height += 1
        remaining.difference_update((xx, yy) for yy in range(y, y + height) for xx in range(x, x + width))
        yield x, y, width, height


def make_layout(cells):
    if not cells:
        raise ValueError("Cannot generate gameplay for an empty map")
    levels = sorted({cell.z for cell in cells})
    floors = {z: set() for z in levels}
    walls = {z: set() for z in levels}
    objects = {}
    seen = set()
    for cell in cells:
        key = cell.x, cell.y, cell.z
        if key in seen:
            raise ValueError(f"Overlapping DMM coordinate: {key}")
        seen.add(key)
        objects[key] = len(cell.objects)
        if is_type(cell.turf, "/turf/closed"):
            walls[cell.z].add((cell.x, cell.y))
        elif floor_cell(cell):
            floors[cell.z].add((cell.x, cell.y))
    zones = []
    for level_index, z in enumerate(levels):
        remaining = set(floors[z])
        components = []
        while remaining:
            seed = min(remaining)
            remaining.remove(seed)
            component = {seed}
            queue = deque([seed])
            while queue:
                x, y = queue.popleft()
                for dx, dy in NEIGHBORS:
                    point = x + dx, y + dy
                    if point in remaining:
                        remaining.remove(point)
                        component.add(point)
                        queue.append(point)
            components.append(component)
        # Largest room network is the default spawn; every island gets a portal.
        for component in sorted(components, key=lambda c: (-len(c), min(c))):
            cx = sum(x for x, _ in component) / len(component)
            cy = sum(y for _, y in component) / len(component)
            def score(point):
                x, y = point
                edges = sum((x + dx, y + dy) not in component for dx, dy in NEIGHBORS)
                return edges, objects[x, y, z], (x - cx) ** 2 + (y - cy) ** 2, x, y
            zones.append(Zone(len(zones), z, level_index, frozenset(component), min(component, key=score)))
    if not zones:
        raise ValueError("Map has no walkable floor: cannot place a safe player spawn")
    return GameplayLayout(levels, floors, walls, zones,
                          (min(cell.x for cell in cells), min(cell.y for cell in cells)))
