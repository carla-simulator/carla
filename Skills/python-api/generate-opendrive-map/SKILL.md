---
name: generate-opendrive-map
description: Creates a new CARLA road network as an OpenDRIVE (.xodr) file from a description in words — junctions with any number of arms, one-way roads, lane drops and tapers, motorway ramps, bridges and elevation — by writing a short Python road program and compiling it with scripts/compile_layout.py, which reports every problem by road or junction name, loads the result with CARLA's own parser and checks routes. Use when the user asks to "generate a map", "make a map with a five-way junction", "build a roundabout / an on-ramp / an overpass map", "create an OpenDRIVE file from this description", or needs a road layout that no stock town has.
license: MIT
compatibility: Any OS with Python 3.9+ and shapely, and a ue58-dev checkout or package that has PythonAPI/util/layout_dsl. matplotlib draws the picture, and the carla module lets CARLA's parser check the map. No simulator is needed to generate a map, only to load it.
metadata:
  group: python-api
  prerequisites: scripts/check_env.sh
---

# Generate an OpenDRIVE map from a description

> **Paths.** `scripts/…` below are relative to the directory holding this SKILL.md. Your working directory is the user's project, not that directory, so prefix them with its absolute path or the command is not found.

## Quick path

> Use only when the user asks for speed ("quick", "swift", "just run it"). Otherwise follow **Instructions** below. Run these commands and stop reading: no `check_prerequisites`, no route checks. The script's own guards still run. If a command fails, switch to the full procedure.

```bash
cp assets/examples/asym_t.py my_map.py                                   # closest example, then edit it
python3 scripts/compile_layout.py my_map.py -o my_map.xodr --png my_map.png
```

Skipped: the decomposition, the route checks and loading the map in a server.

## Overview

The deliverable is a `.xodr` file that CARLA loads, plus the road program it was compiled from. Keep both: the program is the editable source of the map, so a later change is a small edit and a recompile.

Do not write OpenDRIVE by hand. A four-way junction of roads with two lanes each way takes about 700 lines of OpenDRIVE, with 72 lane links that must agree with each other, and a wrong link is usually not a parse error: the file loads and the lane leads nowhere. The road program states only what the map is, roads with their cross-sections and which road ends meet, and the compiler derives every connecting road and lane link from that. When the description does not hold together, the compiler says where, by name:

```
[warning] joint west.end~east.start: west.end shoulder lane -2 (2.50 m at [-6.00,-3.50]) meets nothing on east.start
[error] roads east & cross: roads east and cross overlap (42 m² around (50, 0)) at the same height without a joint or junction; connect them with a junction, move one, or separate them vertically (≥ 4.5 m)
```

The DSL is described in [references/layout-dsl.md](references/layout-dsl.md), with five complete programs in `assets/examples/`. The compiler itself is the `layout_dsl` package in `PythonAPI/util/`, which `scripts/compile_layout.py` finds in the checkout it is in.

## Instructions

```
Progress:
- [ ] Step 1: Decompose the request into profiles, roads and connections
- [ ] Step 2: Write the road program
- [ ] Step 3: Compile, read every error and warning, fix, repeat
- [ ] Step 4: Check the routes the request implies
- [ ] Step 5: Look at the picture
- [ ] (opt-in) Step 6: Load the map in a running server
```

### Step 1: Decompose the request

Most of the work is here. Before any code, write down:

- **Profiles**: every distinct cross-section. Lanes each way, widths, shoulders, sidewalks, bike lanes.
- **Roads**: where each one starts, its geometry, its profile at each end and where the profile changes.
- **Connections**: which road ends continue into each other (a joint), and which meet (a junction). Note one-way arms and forbidden movements.

Put this at the top of the program as a comment block. When the user leaves something open, such as lane counts or lengths, choose ordinary values (3.5 m lanes, 100 to 200 m roads) and tell the user what you chose.

### Step 2: Write the road program

Read [references/layout-dsl.md](references/layout-dsl.md) once, then start from the nearest example in `assets/examples/`. The program is ordinary Python with the DSL names already imported. It builds a `Layout` and must end with `net = L.compile()`:

```python
# PROFILES     main: 2+2 lanes, 3.5 m, sidewalks.  side: 1+1 lanes, 3.0 m
# ROADS        west, east: straight, on the x axis.  stem: leaves the junction heading south
# CONNECTIONS  junction J: west.end, east.start, stem.start
L = Layout("t_junction")
main = two_way(2, 3.5, sidewalk=2.0)
side = two_way(1, 3.0)

west = L.road("west", start=(-120, 0, 0), geometry=[line(104)], profile=main)
east = L.road("east", start=radial(0, 0, 0, 16), geometry=[line(104)], profile=main)
stem = L.road("stem", start=radial(0, 0, -90, 16), geometry=[line(80)], profile=side)
L.junction("J", [west.end, east.start, stem.start])

net = L.compile()
```

Keep road names short and unique: letters, digits, `_` and `-`.

### Step 3: Compile and repair

```bash
python3 scripts/compile_layout.py my_map.py -o my_map.xodr --png my_map.png
```

The script runs the program, prints the report and writes the `.xodr` **only when there are no errors**. When a run fails, it also removes the `.xodr` that an earlier run left at that path, so a file there always matches the program. Each error and warning names a road, a joint or a junction and says what is wrong there. Fix the geometry or the profiles and run it again. Do not work around a lane error by forcing lane pairs: it nearly always means two cross-sections that do not line up.

Warnings describe defects you can see when driving: kinks, width steps, arms that overlap. Fix them unless the user asked for that feature.

When you need exact numbers, such as where a port is or which lanes cross it, ask for them instead of guessing:

```bash
python3 scripts/compile_layout.py my_map.py --describe west --describe J
```

With the `carla` module installed, the script also loads the result with CARLA's own OpenDRIVE parser and prints how many waypoints and topology edges it found. Without it, that check is skipped and says so.

| Exit code | Meaning |
|---|---|
| 0 | The map compiled and passed every check asked for |
| 1 | The program failed, or the map has errors. No file was written, and an earlier file at the output path was removed |
| 2 | CARLA's parser could not load the map, or found no driving lanes |
| 3 | A route check failed |
| 4 | The `layout_dsl` package was not found. Run `scripts/check_env.sh` |

### Step 4: Check the routes

A map can compile and still not be the map that was asked for. Check each movement the request implies, and each one that must be impossible:

```bash
python3 scripts/compile_layout.py my_map.py -o my_map.xodr \
    --route west:-1 stem:-1 \
    --route stem:1 east:-1 \
    --no-route ramp:-1 main_in:-1
```

Each end is `road:lane`. Right lanes are -1, -2, ... from the inside out and run along the road. Left lanes are 1, 2, ... and run against it. So `west:-1` is travelling along `west`, and `stem:1` is travelling back toward the start of `stem`. `--no-route` passes only when no route exists, which is how to confirm that nothing enters a one-way road the wrong way.

### Step 5: Look at the picture

Open the `--png` image and compare it with the request. It shows each lane by type, junction movements as blue lines, open ports as red circles, and the heights of elevated roads. Things only the picture shows: an arm on the wrong side, a curve bending the wrong way, a ramp joining from the left.

### Step 6 (opt-in): Load it in a running server

Only when the user asks to see or drive it. Load the file in OpenDRIVE standalone mode with the **load-map** skill, which builds the road mesh from the file alone:

```bash
python3 <load-map>/scripts/load_map.py opendrive --xodr my_map.xodr
python3 <map-waypoints>/scripts/waypoints.py topology --draw --step 2 --life 600   # lane directions
```

Then use **spawn-vehicles** or **populate-world** as on any other map.

## Gotchas

- **CARLA's y axis points the other way.** The program uses x east and y north. A point `(x, y)` in the program is at `carla.Location(x, -y)` in the simulator, and headings turn the other way.
- **A port meets one thing.** Each road end joins at most one joint or one junction. Two junctions cannot share a port: put a short road between them.
- **Junction arms need room.** Arm ports closer to the centre than about the widest arm's width plus 4 m overlap each other, and the connecting roads get too tight to drive. Use `radial()` with a radius of 10 to 25 m.
- **A joint needs the same cross-section on both sides.** Change the profile inside a road with `at(...)`, or start the next road at the port so that it inherits the profile.
- **One-way roads.** The reference line is the carriageway's left edge, not its middle. A one-way road that ends at a junction is inbound, and one that starts there is outbound.
- **Crossing roads need 4.5 m of clearance** unless they meet at a junction. Junctions are level, so a ramp climbs on its own road first.
- **Grades.** An eased climb peaks at 1.5 × rise ÷ run. Above 8% is a warning and above 15% an error, so a 6.5 m rise needs about 125 m of road.
- **Open ports are map edges.** A vehicle that reaches one has nowhere to go: on a 1.0 server an autopilot vehicle is removed about 20 m before the end of the road. Close the network into loops when the user wants traffic that keeps circulating.
- **The program is run as Python.** Only compile programs you or the user wrote.

## What this skill does not do

- **Traffic lights and signs.** The maps have none yet. Junctions work as uncontrolled junctions.
- **Left-hand traffic.** Maps are right-hand traffic. Convert the result with **convert-map-traffic-side**.
- **Buildings, props and terrain.** Standalone mode builds the road surface only. For a map with a level, see **import-carla-ue58-map**.
- **Real places.** For a map of an existing area, load an OpenStreetMap file with **load-map** (`osm`).

## Reference

The DSL and the write, compile and repair procedure come from *CARLAGen4D: A Multi-Agent Framework for Text-Driven 4D Scene Generation in CARLA* (ICLR 2027), <https://openreview.net/forum?id=HkRmyOsHE3>.
