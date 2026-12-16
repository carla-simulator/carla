---
name: convert-map-traffic-side
description: Converts a CARLA OpenDRIVE map (.xodr) between right-hand traffic (RHT) and left-hand traffic (LHT) with PythonAPI/util/convert_xodr_traffic_side.py — flips every road's rule and moves the traffic lights, signs, references and road paint to match — then verifies the result offline and, on request, drives it in OpenDRIVE standalone mode. Use when the user asks to "make a left-hand traffic map", "convert Town10 to LHT", "drive on the left", "convert this xodr to RHT", or needs an LHT version of a stock town.
license: MIT
compatibility: Any OS with Python 3.6+ and a ue58-dev checkout that has PythonAPI/util/convert_xodr_traffic_side.py. The signal check needs the carla module; the live check needs a running server.
metadata:
  group: python-api
  prerequisites: scripts/check_env.sh
---

# Convert a map between right-hand and left-hand traffic

> **Paths.** `scripts/…` below are relative to the directory holding this SKILL.md. Your working directory is the user's project, not that directory, so prefix them with its absolute path or the command is not found.

## Quick path

> Use only when the user asks for speed ("quick", "swift", "just run it"). Otherwise follow **Instructions** below. Run these commands and stop reading: no `check_prerequisites`, no post-run verification. The scripts' own guards still run. If a command fails, switch to the full procedure.

```bash
bash scripts/convert.sh Town10HD_Opt.xodr Town10HD_Opt_LHT.xodr   # input and output paths
```

Skipped: nothing; `convert.sh` checks prerequisites and verifies the output itself. If the output looks wrong, run `python3 scripts/verify.py IN.xodr OUT.xodr`.

## Overview

The deliverable is a converted `.xodr` with the same road geometry and the opposite traffic rule. The conversion works both ways: an RHT map becomes LHT, an LHT map becomes RHT, and converting the output again gives back the original. Maps that mix RHT and LHT roads are refused. The stock towns' OpenDRIVE files are in `Unreal/CarlaUnreal/Content/Carla/Maps/OpenDrive/`.

Only the OpenDRIVE changes. The signs, lights and paint placed in a map's level stay where they are, so a level built for RHT needs its own LHT copy, which **convert-level-traffic-side** makes; see **Maps with a level** below. Until one exists, test the converted file in OpenDRIVE standalone mode, which builds the roads, lights and signs from the file alone.

## Instructions

```
Progress:
- [ ] Step 1: Convert and verify in one call
- [ ] Step 2: Read the summary, the removed elements and the warnings
- [ ] (opt-in) Step 3: Load it (standalone, or its level) and check it live
- [ ] (only for a map with a level) Reapply the hand edits after a new conversion
```

### Step 1: Convert and verify

```bash
bash scripts/convert.sh INPUT.xodr [OUTPUT.xodr]   # preflight -> convert -> verify
```

Without `OUTPUT`, the file is written next to the input as `INPUT_LHT.xodr` (or `_RHT`). The verify step fails the run if a road kept its old rule, the road count changed, or LibCarla cannot parse the output. It then reports, per signal type, how many lanes the signals control before and after, and how many stand on the kerb side of their lane: the left under LHT, the right under RHT.

### Step 2: Read the summary

The converter prints what it did. The counts worth checking:

| Line | Meaning |
| --- | --- |
| `junction references added` | Signal references rebuilt on junction lanes. It can differ from `removed`: the old map may list one lane per reference, the new one groups lanes. |
| `signals mirrored across their approach` | Lights and signs at junctions moved to the kerb side of the approach they control. |
| `signals moved to another approach` | Signals whose approach was a one-way road that now leaves the junction, handed to the approach that now enters it. |
| `signals moved off a driving lane` | Lights and signs whose mirrored position fell on a driving lane, as the far-side light of a T-junction can; each has a warning with the distance it moved. |
| `junction objects turned to face their lanes` | `Speed_N` and `Stencil_STOP` objects, which CARLA reads as a speed limit and a stop, that stayed on a junction road with lanes on one side only after the move. Their orientation is set back to that side, as an object governs the lanes on the side its orientation names: without this, the speed limit or stop governs no lane. |
| `signs moved to the new entry of one-way roads` | Information signs (speed limits, sign posts) on one-way roads, moved to the same distance from the road's new entry. |
| `removed N elements that make no sense under the new rule` | Listed one per line; see below. |
| `warning: ...` | Something the converter could not place or repaired; each names the road and element. |

### Optional: check it live

Only when the user asks to see or test it. Load the file in standalone mode with the **load-map** skill (or load the map's level by name, if it has one), then check the live world:

```bash
python3 <load-map>/scripts/load_map.py opendrive --xodr OUTPUT.xodr   # or: load_map.py load --map Town10HD_Opt_LHT
python3 scripts/check_live.py                                          # rule, signals, trigger boxes, kerb side
python3 <map-waypoints>/scripts/waypoints.py topology --draw --step 2 --life 600   # lane directions
python3 <debug-draw>/scripts/debug_draw.py clear                       # remove the drawing
```

`check_live.py` reads `CARLA_HOST` and `CARLA_PORT`. It fails nothing, but warns when trigger boxes sit at the junction entrance, when there are no signal actors, or when a level's sign is tied to a painted stencil instead of a sign. On a healthy LHT map every light stands on the left of the lanes it stops, and the boxes sit 2.5 to 3.5 m before the junction. The topology arrows should keep left on every road and through every junction.

To compare traffic with the RHT map, spawn the same seeded traffic on both with **spawn-vehicles** in synchronous mode (`--seed 7 --count 50 --hold`). On Town10 the two give 0 wrong-way samples and 0 vehicle collisions, with a similar number of junction entries on red. Asynchronous traffic with pedestrians can jam inside junctions on either map, so don't read a jam there as an LHT fault. Under LHT, autopilot vehicles keep left and overtake on the left; see [Left-handed traffic](../../../Docs/core_map.md#left-handed-traffic).

### Maps with a level

A map with a level needs an LHT copy of the level as well, with its signs, lights and road paint moved. The **convert-level-traffic-side** skill builds that copy in a headless editor; it runs this converter itself, with `--ops FILE`, which also writes how each signal and object moved. The server ties each sign or light actor in the level to the nearest OpenDRIVE signal of its type within 5 m, measured in 3D from the signal's position including its `zOffset`, its height on the pole. So each signal in the converted file must end up within 5 m of the actor that represents it. When it doesn't, move the signal in the `.xodr` to match the actor (only its `s` and `t`), and keep a copy of the unedited conversion.

Converting again later, for a newer converter or source map, would drop those hand edits. Carry them over with `reapply_edits.py`. It compares the unedited conversion with the edited file and copies each edited signal or object into the new conversion, where the converter still writes it as before:

```bash
bash scripts/convert.sh SOURCE.xodr NEW.xodr
python3 scripts/reapply_edits.py OLD_UNEDITED.xodr EDITED.xodr NEW.xodr OUTPUT.xodr
```

It lists the edits it reapplied, and warns about any element the new conversion places differently, which needs the edit redone by hand. For Town10HD_Opt_LHT, the hand edits are two light moves (943 and 958) to match the level's poles.

## Elements that may not make sense after the conversion

Reversing every lane is the only change that keeps the road geometry consistent, and it has consequences the converter can only partly repair:

- **One-way roads reverse.** Their traffic now flows the other way. A merge of two one-way roads becomes a split, and a highway on-ramp becomes an off-ramp (the lane types `onRamp`/`offRamp` and `entry`/`exit` are swapped to match).
- **Signals of an approach that now only takes traffic out are removed** when that approach is a one-way road (Town04 signal 1649, Town07 signal 996). A signal whose approach is still two-way is kept and reported as a warning instead.
- **Stop lines, STOP stencils, arrows, stop and yield signs on a one-way road** are removed when they stand within 30 m of the junction its traffic now leaves into (or within half the road, if it is shorter). Elsewhere on a one-way road they keep their place and turn around, since the kerb of the reversed traffic is the same side of the road.
- **Arrow stencils** swap left and right (`Stencil_ArrowType4R` becomes `Stencil_ArrowType4L`), which matches a junction whose lanes are mirror images. On an asymmetric junction, an arrow can still disagree with the turns its lane now allows.
- **A lane shared by two approaches.** Where a reversed one-way road feeds a junction, its lanes keep the signal of the movement they carried, so one signal can control two approaches and stands at the one where it controls more lanes.
- **Crosswalks, parking spaces and painted regions** are kept as they are, so a parking space can face against the new traffic.
- **RoadRunner `userData`** on the rebuilt references (`gateId`, `turnRelation`) is dropped.

## Troubleshooting

**Warning: `road 716 lane -3 ...: dropped its link to lane 2, which does not exist`**
Cause: a lane link that only the new direction follows points to a missing lane (Town07 has one). LibCarla dereferences it as a null lane and crashes the client and the server.
Solution: nothing to do; the converter dropped the link, so the lane starts there.

**`check_live.py` warns that trigger boxes sit at the junction entrance**
Cause: the server predates the fix that steps trigger boxes back along the lane's direction of travel, so vehicles see red late and fast ones enter on red.
Solution: build and run a server from a ue58-dev that includes the left-hand traffic trigger-box fix.

**No traffic lights spawn on a map converted elsewhere**
Cause: CARLA ties lights to junctions through OpenDRIVE `<controller>` elements. Some exports (RoadRunner 1.6 with lights on junction lanes) have none, and standalone mode then spawns no light at all.
Solution: convert the original map with this skill instead; it keeps the controllers.

**`check_live.py` warns that a sign is tied to a painted stencil**
Cause: a `Stencil_STOP` object is parsed as a stop signal. When it lies closer to the level's stop sign than the stop sign's own signal does, measured in 3D with the signal's height on the pole included, it takes the actor over. The sign's real signal is then left with no actor, and the lanes it alone controlled have no stop. Converters older than this skill put junction stencils next to the pole, which caused this on Town10HD_Opt_LHT.
Solution: convert again with the current converter and reapply the hand edits, or move the stencil in the `.xodr` back into its lane.

**Several stop or yield actors have no OpenDRIVE signal**
Cause: duplicates registered on top of the real signs. Stock RHT Town10 has six (three stop, three yield), so the conversion did not add them.
Solution: nothing to do.

**The server crashes generating a stock town in standalone mode**
Cause: unrelated to the conversion. Town03, for one, crashes `AOpenDriveGenerator::FRoadSurfaceRaster::Initialize` even as RHT.
Solution: test on another town, such as Town10HD_Opt, Town05 or Town06.

## Outputs

- `OUTPUT.xodr` — the converted OpenDRIVE file, with every road's `rule` set to the new side.
- With `reapply_edits.py`, the new conversion with the hand edits of an earlier one carried over.
