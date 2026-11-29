Run: gzdoom -iwad doom2.wad -file "BoxStation.pk3" +map MAP01
Zandronum 3.1 also works; use -warp 1 there. Freedoom 2 can supply the IWAD.
Stacked decks use solid 3D floors. With --debug-portals, each disconnected
area gets a lamp: press Use to travel to the next area/deck in a cycle.
Doors are open passages. Station textures/props come from the resolved
codebase when the export was given one; otherwise generated textures are used.
Mobs, machinery logic, enemies and objectives are not converted: this is an
editable gameplay map with static props and explicit furniture/glass collision proxies.
See diagnostics.json for unsupported features and provenance.json for source assets.
Open the PK3 in Ultimate Doom Builder to add Doom-specific gameplay.
