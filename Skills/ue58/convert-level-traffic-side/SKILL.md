---
name: convert-level-traffic-side
description: Builds the left-hand (or right-hand) traffic copy of a CARLA UE 5.8 level, the umap, from the right-hand one — converts its OpenDRIVE file, then in a headless editor moves and mirrors the traffic lights, signs and the plates on them, mirrors or repaints the road arrows, stop lines and STOP text, turns spawn points and parked cars around, and regenerates the route planners — and verifies the result. Use when the user asks to "make an LHT version of Town10", "convert the level to left-hand traffic", "create Town10HD_Opt_LHT", or has a converted .xodr and needs the matching level.
license: MIT
compatibility: Linux, a ue58-dev checkout with its content and a built editor (carla-unreal-editor), and a Python with carla, numpy and matplotlib. Levels with or without World Partition.
metadata:
  group: ue58
  requires: convert-map-traffic-side
  prerequisites: scripts/check_env.sh
  reference: references/level_conversion.md
---

# Convert a level between right-hand and left-hand traffic

> **Beta.** CARLA maps differ too much in how their levels are built (actor types, paint meshes, junction layouts, World Partition or not) for one set of rules to convert every one right. Use the converted level as a baseline, review it in the editor (lights, stops, yields and road paint at each junction) and fix what the report and that review find.

> **Paths.** `scripts/…` and `references/…` below are relative to the directory holding this SKILL.md. Your working directory is the user's project, not that directory, so prefix them with its absolute path or the command is not found.

## Overview

The deliverable is a new level, `<TARGET>.umap` next to the source level under `Content/Carla/Maps/`, with its OpenDRIVE file, navmesh and marking meshes, built from an existing level with the opposite traffic rule. The source level is never modified. The work runs in five steps, two of them in a headless editor:

| Step | Where | What |
| --- | --- | --- |
| 1. Convert | Python | `convert_xodr_traffic_side.py --ops` converts the OpenDRIVE file and records how it moved each signal and object. |
| 2. Dump | headless editor | Every actor, component and bounding box of the source level, and the geometry of its road and marking meshes. |
| 3. Plan | Python, offline `carla.Map` | Where every actor goes and which paint moves, written to `plan.json` and `report.md`. |
| 4. Apply | headless editor | Duplicates the level, edits it, writes new marking meshes, regenerates the routes and saves. |
| 5. Verify | headless editor + Python | Dumps the new level and checks every planned edit landed. |

The plan never looks at a level's or a blueprint's name. It tells what each actor is by the CARLA class it derives from, or by the semantic label the server's Tagger gives its meshes from their asset folder, so a level built from CARLA's content needs no rules of its own:

| Actor | Recognised by | Rule |
| --- | --- | --- |
| Traffic lights | derives from `TrafficLightBase` | Follow the OpenDRIVE signal they are tied to, mirrored inside: the `Heads` array, the arm (a mesh that reaches out to one side along the light's X) and every part set off along X are mirrored, and the actor keeps scale 1. A pole left at the lane edge or far back from the kerb slides along its arm to the source level's kerb clearance; one that lands on the asphalt moves off it, along the lanes it faces, and takes its OpenDRIVE signal along. A light whose signal the conversion removed is deleted and taken out of every traffic light group that lists it. |
| Signs | derives from `TrafficSignBase` and has a mesh | Follow the signal of the type their sign state names (stop, yield, speed limit), keeping their face towards the traffic they serve. A sign with no signal is moved with the sign or light it stands on, mirrored across the street it stands beside (across the median for one carriageway of a divided road), or turned around on a one-way street; beside a junction, the street outside the junction counts. No sign or pole may land in a lane a vehicle can be in (driving, parking, shoulder, biking), in a junction or on the asphalt beside one: one that does is pushed out past the kerb. A sign's trigger boxes are mirrored with it. |
| Legacy stop triggers | derives from `TrafficSignBase`, no mesh | Each check box is reflected onto the opposite lane of the street it approaches the junction from (across the median on a divided street). A stop whose street is one-way, so that its traffic now leaves the junction, or whose reflected lane no longer meets a crossing or merging manoeuvre, has its boxes buried under the road. |
| Plates and sign posts | biggest mesh labelled `TrafficSigns` | Within 2.5 m of a light or sign: move with it. Otherwise: moved like a sign with no signal, when beside a road. |
| Spawn points, route planners | `VehicleSpawnPoint`, `RoutePlanner` | Spawn points go on the new lane at their place, facing the new direction. Route planners are deleted and regenerated by the `OpenDriveActor` from the new file; a level with no `OpenDriveActor` keeps them, as only the legacy autopilot reads them. |
| Parked vehicles | a mesh labelled `Car`, `Truck`, `Bus`, `Motorcycle` or `Bicycle`, on a shoulder or parking lane | Turned around their centre. |
| Arrow actors | a flat `RoadLines` mesh of one paint island centred on its pivot, on a driving lane, 1–7 m along it and not wider across than 1.5 times that | Mirrored to the lane across the road by negating their scale X, or moved before the junction at the other end of a reversed one-way road. One whose lane turns differently gets the arrow mesh and handedness that match, learnt from the level's own arrows. |
| Painted arrows, stop lines, STOP text | paint under the OpenDRIVE objects `Stencil_*` and `StopLine*`, in `RoadLines` meshes | Arrows and stop lines are mirrored with their object, or repainted when their lane turns differently; STOP text moves across the road unmirrored; paint whose object was removed is removed. |

The road meshes have holes cut under the paint, so old paint is not deleted: it stays where it was, as asphalt, in a material slot of its own. Decals, crosswalks and everything else stay where they are. The thresholds of these rules live in `references/recipes.json`.

World Partition levels (Town11, Town12, Town13, Town15) are read a chunk of actors at a time, copied with the engine's `WorldPartitionRenameDuplicateBuilder`, and edited with only the planned actors loaded; see `references/level_conversion.md`. Town11–13 hold no lights or signs in the level, as the server builds them from the OpenDRIVE file.

Levels split into streamed sublevels (the `_Opt` towns keep their layout in `Maps/Sublevels/<map>/`) get a copy of each sublevel the plan edits, under the same file name in `Maps/Sublevels/<TARGET>/`, so `load_map_layer` still finds them. The new level streams the copies; every other sublevel is shared with the source level.

## Instructions

```
Progress:
- [ ] Step 1: Dry run: convert, dump and plan, then read report.md
- [ ] Step 2: Clear the flags in the report, or accept them
- [ ] Step 3: Apply and verify in one call
- [ ] (opt-in) Step 4: Load the new level on a server and check it live
```

### Step 1: Dry run

```bash
bash scripts/convert_level.sh Town10HD_Opt Town10HD_Opt_LHT --dry-run --work /tmp/lht-town10
```

It checks prerequisites, converts the OpenDRIVE file, dumps the level (about 20 s) and plans, but changes nothing in the project. Read `/tmp/lht-town10/plan/report.md`. Pass `--work` so the files survive for step 3 and later checks; without it they go to a fresh temporary directory.

### Step 2: Read the report

| Section | Meaning |
| --- | --- |
| Flags | What needs a look: a light or sign on a driving lane or more than 4.5 m from its signal, a pole that meets another pole, a tree trunk or street furniture, paint the planner could not place. Each line names the actor or object. |
| Lights fitted to the kerb | Lights moved after mirroring, along their arm or off the road, with the kerb clearance before and after, and the signals that moved with them. |
| Signal actors | Every light and sign, its signal and how far it moved. |
| Markings | Each paint object: mirrored, moved, repainted or removed, and arrows whose lane allows more turns than they mark. |

A flagged pole that meets a street light is usually fine to accept; move one of them in the editor afterwards if it shows. The converter's own warnings (`signal 943: its mirrored position is on a driving lane, moved 9.4 m off it`) mean it already slid a light off the road; see **convert-map-traffic-side**.

### Step 3: Apply and verify

Stop every editor and server of this project first: a running one keeps the old level and meshes in memory and does not see the new files.

```bash
bash scripts/convert_level.sh Town10HD_Opt Town10HD_Opt_LHT --work /tmp/lht-town10
```

It refuses to overwrite an existing target level or OpenDRIVE file unless you pass `--force`. It ends with the verify step, which fails the run when an actor is not where the plan put it, a light's heads or arm are not mirrored, a planned deletion is still there, or a marking mesh is not on its actor:

```
PASS  240 actors where planned (worst 0.0 cm)
PASS  136 planned deletions done; 136 route planners regenerated
PASS  4 marking meshes in place
```

A small town takes about 3 minutes. A large World Partition level takes from half an hour to two hours, most of it in the copy of the level, which grows with the number of actor packages. New files, all left untracked in the content repository:

- `Maps/<TARGET>.umap`, `Maps/OpenDrive/<TARGET>.xodr`, `Maps/Nav/<TARGET>.bin` (a copy of the source navmesh); a level in a folder of its own gets them in that folder, its `OpenDrive/` and its `Nav/`, and a World Partition level also its actor packages under `__ExternalActors__`;
- `Maps/Sublevels/<TARGET>/` with the copies of the edited sublevels, when the level has sublevels;
- `Static/RoadLine/<TARGET>/` with the new marking meshes, named with the suffix: the part of the target name after the source name (`LHT` here); pass `--suffix` to choose another.

Pass `--map-defaults` to also copy the source level's weather entry in `Config/Weather/MapDefaults.json` to the new level.

To keep hand edits of the converted OpenDRIVE file (signals moved onto poles), pass that file and the `--ops` file of its conversion: `--xodr EDITED.xodr --ops OPS.json`. Lights and signs follow the edited signals.

Pass `--signs xodr` to build the stop, yield and speed-limit signs from the OpenDRIVE file instead of moving the level's sign actors. Before the conversion, `scripts/preconvert_signs.py` writes each sign into a copy of the file as a `<signal>` with `<signalReference>`s that rebuild its trigger boxes, and the plan deletes the sign actors, their overlays and their plates. The server then spawns the signs and builds their boxes from the converted file, so a junction that is not symmetric (Town04, Town06) no longer leaves boxes on the wrong lanes. The signs the server spawns are CARLA's stock models, not the level's own. Speed limits stay as they were: a speed sign tied to a `Speed_N` object keeps the object, and a speed sign on a road whose `<speed>` already sets the limit changes nothing, as in the source level. Lights are planned as without the option. `signs/report.md` in the work directory lists each sign, the signal it became, its references and how far each box the server builds stands from the hand-placed one. See `references/level_conversion.md` for the rules and the checks.

### Step 4 (opt-in): Check it live

Only when the user asks. Start a server on the new level with **run-carla-ue58-server**, then run the live check of **convert-map-traffic-side** and, to compare traffic with another level, seeded traffic with **spawn-vehicles**:

```bash
PORT=2000 bash <run-carla-ue58-server>/scripts/run_server.sh game Town10HD_Opt_LHT
python3 <convert-map-traffic-side>/scripts/check_live.py
```

Every light and sign should be tied to a signal, and the lights should stand on the left of the lanes they stop. On Town10, 50 seeded autopilot vehicles drove 75 s with 0 wrong-way samples and 0 collisions, as on the hand-made level.

## Troubleshooting

**`error: dump_level.py failed` or `apply_plan.py failed` with a Python traceback**
Cause: an editor API differs from what the script expects, or the level holds an actor kind it does not handle. The editor log is next to the work files (`dump_source.log`, `apply.log`).
Solution: read the traceback in the message; `references/level_conversion.md` lists the editor quirks the scripts work around.

**Paint shows black, or the road shows through it**
Cause: the source level's road meshes have holes under the paint, and paint flush with the road hides under it elsewhere. The plan keeps old paint as asphalt and lays moved paint 1.5 cm above the highest road point within 40 cm.
Solution: if some still shows, raise `PAINT_LIFT` in `scripts/plan_level.py` and apply again with `--force`.

**A light stands where the hand-made level has it elsewhere**
Cause: on T-junctions the mirror of a far-side light can have no kerb to stand on; the converter slides it off the road and the plan fits it to the kerb, which can differ from a designer's choice by a few metres.
Solution: accept it if the report has no flag for it, or move the signal in the converted OpenDRIVE file and run again with `--xodr`/`--ops`.

**`... no OpenDRIVE signal within 5 m; left in place`**
Cause: a light, or a sign beside no road, has no signal to follow.
Solution: check it in the report's Signal actors table and move it in the editor if it faces the wrong traffic.

**`error: dump_level.py failed` right after `Failed to find game directory` in the log, with a segmentation fault**
Cause: the editor crashed at startup, before running the script; it happened once, straight after a server on the same project stopped.
Solution: run the same command again.

**Vehicles disappear at the same spot when the converted map runs traffic**
Cause: the Traffic Manager removes vehicles at a lane with no next lane. Under LHT that is a lane that started from nothing under RHT, such as a lane added at a merge.
Solution: list them with `carla.Map.generate_waypoints` (a driving waypoint whose `next()` is empty) and end them in the OpenDRIVE file, or accept them.

## Limits

- Road paint in meshes outside `Static/RoadLine/` (Town15 keeps it in `Static/Ground/`) is not found and stays unchanged; the report flags each marking object over it.
- Actors whose meshes are stored outside CARLA's labelled folders (`Static/TrafficSign/`, `Static/RoadLine/`, `Static/Car/`, …) are not recognised and stay where they are. Lights and signs that do not derive from CARLA's `TrafficLightBase` and `TrafficSignBase` are not moved.
- The painted arrows and stop lines are found under the OpenDRIVE objects RoadRunner exports (`Stencil_*`, `StopLine*`); a map that names them otherwise needs `markings.objects` in `references/recipes.json`.
- Only paint that an OpenDRIVE object points at is converted. Paint the file does not list (no `Stencil_*` or `StopLine*` object near it), or paint fused with a lane line into one island, is not found and stays exactly where it was in the source level, even when it is now wrong for the new traffic side; the report cannot flag it. Town06 has a turn arrow fused with a lane edge line at about (300, 39) m that stays as in the right-hand level. Review the converted level in the editor for such paint.
- Arrows can only be repainted with arrow shapes the map already has. An arrow is kept only if it marks exactly the turns its new lane allows; else it is repainted with a shape of the map that does, or removed. Arrows that land in a junction or with no junction ahead are removed, and a turn arrow is never repainted as a straight-only one (on a lane that only goes on, it marks nothing).
- Stop lines and STOP text whose new lanes give way to nothing are removed, and no new ones are painted at new entries: a stop line is cut out of a lane-marking mesh with stubs of the lines it touches, so a copy looks wrong.

## Outputs

- `Content/Carla/Maps/<TARGET>.umap`, its OpenDRIVE file and navmesh, the copies of its edited sublevels, and the new marking meshes.
- `<work>/plan/report.md`, `plan.json` and `target.xodr` (the converted file with the signals that moved with their light), and the dumps of both levels, for review.
