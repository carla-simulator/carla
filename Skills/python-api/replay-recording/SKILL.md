---
name: replay-recording
description: Replays a CARLA .log recorded by the recorder — the whole run or a time window, at any speed, following a chosen actor, optionally regenerating sensors and restoring weather. Use when the user asks to "replay the recording", "play back the run", "watch it again in slow motion / at 2x", "follow vehicle N during replay", or "replay onto a different map", or to record sensors (cameras, lidar, a create-sensor rig) on a replayed vehicle.
license: MIT
compatibility: Any OS with the CARLA PythonAPI installed for the active interpreter and a reachable, already-running CARLA server. Needs a .log on the server (from the record-simulation skill). Does NOT need UE4_ROOT. Tested against CARLA 0.9.16.
metadata:
  group: python-api
  requires: record-simulation
  prerequisites: scripts/check_env.sh
  reference: references/replay.md
---

# Replay a CARLA recording

> **Paths.** `scripts/…` and `references/…` below are relative to the
> directory holding this SKILL.md. Your working directory is the user's
> project, not that directory, so prefix them with its absolute path or the
> command is not found.

Play back a `.log` produced by [`record-simulation`](../record-simulation/SKILL.md).
The server re-creates the recorded scene; `play` prints its summary. Confirm the
replay by watching the followed actor or by inspecting the same log with
[`query-recording`](../query-recording/SKILL.md).

## The scene, the holders and the clock

`play` puts the world into the state a replay needs, in this order:

1. **Stops local spawn holders and resident observers.** `spawn-vehicles` /
   `spawn-walkers` / `populate-world` / a held `create-sensor` stay resident by
   design, and so do a spectator `follow` (it would fight the replayer for the
   camera) and the `bounding-boxes` / traffic-light `draw` overlays (they would
   draw into the replay and into any `capture` image). Each one cleans up
   (its actors, its drawing, the clock) in a `finally`, so they are sent
   SIGINT rather than killed. Matching skips interpreter flags, so
   `python3 -u script.py` is found too. `--keep-scene` skips all of this.
2. **Puts the world back to asynchronous.** The replayer runs **server-side**,
   so no client has to tick anything. If a client still owned a synchronous
   clock the replay would advance only as fast as that client ticked; worse,
   with the holder gone and the world left synchronous, nothing ticks at all
   and the replay appears to do nothing.
3. **Clears the scene.** A replay RECREATES the actors in the log, so it adds
   to the world rather than replacing it: replaying a 50-car log into a live
   50-car scene gives 100 vehicles driving through each other. Traffic signs
   and the spectator survive — they belong to the map, not the scene.

The corollary for recording: **the recorder is free to be the synchronous
client.** Capturing under a fixed timestep is what makes a log reproducible,
and it costs the replay nothing, because playback is driven by the server.

Holder detection reads `/proc` argv rather than matching a command-line
substring — a shell whose own command line merely quotes
`vehicles.py spawn --hold` matches a substring search and gets signalled, which
kills the caller by accident.

## Instructions

```
Progress:
- [ ] Step 1: Check prerequisites (bash scripts/check_env.sh), clear FAILs
- [ ] Step 2: (optional) inspect the log first (query-recording) to pick times/ids
- [ ] Step 3: Play — whole log, or a window; set speed / follow as asked
- [ ] Step 4: Stop when done (decide keep-actors)
```

Commands need `CARLA_HOST`/`CARLA_PORT` from `scripts/env.sh`.

### Step 1: Check prerequisites

```bash
bash scripts/check_env.sh
```

### Step 3: Play

```bash
source scripts/env.sh

# whole log at real time
python3 scripts/replay.py play --file /tmp/run.log

# a 10s window from t=5s, following actor 87, at 2x
python3 scripts/replay.py play --file /tmp/run.log --start 5 --duration 10 --follow 87 --time-factor 2.0

# regenerate sensors and restore the recorded weather
python3 scripts/replay.py play --file /tmp/run.log --replay-sensors --replay-weather

# change speed of the running replay, e.g. slow motion
python3 scripts/replay.py speed --factor 0.25
```

`--start` is seconds from the beginning (negative counts from the end),
`--duration 0` plays to the end, `--follow 0` means don't move the spectator.

**Following an actor.** The server places the spectator at the followed
actor's transform plus an offset in the actor's frame
(`CarlaReplayerHelper::SetCameraPosition`). `play` passes a chase offset of
10 m behind, 5 m up and pitch -25, the API default; tune it with
`--follow-distance`, `--follow-height` and `--follow-pitch`. A zero offset
(`carla.Transform()`, which this script passed before) puts the camera at the
car's origin, inside the car at road level.

A followed replay is jerky in asynchronous mode: the server steps at a varying
rate and re-places the camera at a varying delta. So `play --follow` takes a
synchronous clock at `--delta` (20 Hz by default) and ticks it until the replay
ends; **it blocks for the replay's length**, then restores asynchronous mode.
When the world is already synchronous (a `read-sensor save` capture owns the
clock) it only starts the replay and returns. `--no-sync` keeps the old
return-at-once behaviour.

### Record sensors on a replayed vehicle (`capture`)

```bash
# RGB + semantic segmentation where the followed spectator sits, 5 s at 20 Hz
python3 scripts/replay.py capture --file /tmp/run.log --follow 67 \
    --type camera.rgb,camera.semantic_segmentation --seconds 5 --out ./capture
# cameras are 800x600 (blueprint default); size them with --attr image_size_x=1280 --attr image_size_y=720

# any create-sensor set on its own mount, or a whole rig (preset or JSON file)
python3 scripts/replay.py capture --file /tmp/run.log --follow 67 \
    --type camera.rgb,lidar.ray_cast --x 0 --z 2.4 --pitch 0 --out ./capture
python3 scripts/replay.py capture --file /tmp/run.log --follow 67 --rig av --seconds 2 --out ./capture
```

`capture` takes a synchronous clock (`--delta`, 20 Hz) **before** calling
`replay_file`, so the replay advances only on its ticks. Spawning the sensors,
the auto-exposure warm-up (`--warmup`, 15 frames) and slow writes cost no
replay time, and the replay cannot end while the sensors are still saving. If
you spawn sensors with create-sensor *after* a free-running replay has started,
you race it: the replay keeps going while the sensors spawn and warm up.

- **Sensors** come from create-sensor's own code: `--type a,b,c` (one mount,
  `--attr key=value` applied to each blueprint that has it) or `--rig` (`av`,
  `surround`, or a rig JSON). Without `--x/--y/--z/--pitch/--yaw/--roll`, a
  `--type` set mounts where the followed spectator sits, so it sees what the
  window shows. They attach to the replayed actor, not the spectator, so they
  move rigidly with it.
- **Speed**: PNGs are encoded on a bounded thread pool (read-sensor), so
  encoding no longer bounds the capture. Measured: two 1280x720 cameras, 5 s,
  9.3 s wall (33 s when encoded one at a time); at 800x600, 8.6 s, bound by
  server rendering.
- **Output** is read-sensor's frame-aligned `save`: `<out>/<id>_<type>/`
  (PNG for cameras, `.ply` for lidar, `data.jsonl` for the rest) and
  `<out>/frames.jsonl`.
- **The replayed actor** is found by its recorded id, falling back to the
  actor of the logged type nearest its logged spawn point. The replayer can
  give replayed actors new ids.
- When it finishes, it destroys the sensors and restores asynchronous mode, and the
  replay carries on to its end. The replay window must hold the warm-up plus
  `--seconds`, or it warns.
- It clears the scene first, like `play`; with `--keep-scene` it refuses a world
  whose synchronous clock another client owns.

### Step 4: Stop

```bash
python3 scripts/replay.py stop                 # remove replayed actors
python3 scripts/replay.py stop --keep-actors   # leave them in the world
python3 scripts/replay.py stop --clear-scene   # also sweep the world
```

On CARLA 1.0 and earlier, `stop_replayer(False)` leaves the replayed actors
behind (always once the replay has reached its end), so they pile up over
play/stop cycles. There, add `--clear-scene`: it removes every vehicle, walker,
controller and sensor still in the world, the same sweep `play` does before
replaying, including anything you spawned yourself.

## Examples

**Example 1: watch it back**

User says: "replay that run"

`play --file /tmp/run.log`. Server summary prints; watch in the CARLA window.

**Example 2: slow-mo on one car**

User says: "replay following car 87 at quarter speed"

`play --file /tmp/run.log --follow 87 --time-factor 0.25`.

**Example 3: record, replay following a car, capture cameras at the spectator**

User says: "Record the simulation for 15 seconds. Then replay it following the
same car, and record 5 seconds of an RGB camera and a semantic segmentation
one, both at the spectator."

Two commands, nothing else to read. "The same car" is the id already being
followed (control-spectator `follow --id N`); the recorder keeps actor ids, so
that id is valid in the log.

```bash
python3 ../record-simulation/scripts/record.py clip --file /tmp/run.log --seconds 15
python3 scripts/replay.py capture --file /tmp/run.log --follow <id> \
    --type camera.rgb,camera.semantic_segmentation --seconds 5 --out ./capture
```

`capture` clears the live traffic (its holder is released), replays the log
with the spectator chasing the car, mounts both cameras exactly where the
spectator sits, and saves 101 frame-aligned 800x600 PNGs per camera. It also
stops a running traffic holder, spectator `follow` and debug `draw` overlays
first. Measured end to end on Town10HD_Opt with 50 cars and 20 walkers
(populate, follow, boxes, then these two): 11.8 s for the clip, 9.6 s for the
capture. Do not
assemble this from create-sensor + read-sensor + `play` by hand: a
free-running replay races the sensors' spawn and warm-up.

**Example 4: regenerate recorded sensors**

User says: "the recording had a camera on the ego; replay it with that camera"

`play --file /tmp/run.log --replay-sensors`. The recorder stored no images; the
sensors in the log are re-spawned and produce data again. For a new sensor set,
use `capture`.

## Troubleshooting

**Problem: `play` prints a file-not-found / parse error**
Cause: the `.log` is not on the server at that path.
Solution: use the server-side path; a relative name resolves under
CarlaUE4/Saved/. Verify with `query-recording info` first.

**Problem: replay shows nothing / wrong map**
Cause: the log was recorded on a different map than the one loaded.
Solution: replay loads the recorded map automatically; for OpenDRIVE-only logs
use `--map-override <Name>`.

**Problem: no sensor images during replay**
Cause: `--replay-sensors` not set, or no sensors attached.
Solution: attach sensors, then replay with `--replay-sensors`.

**Problem: actors vanish when replay ends**
Cause: `stop` removes replayed actors by default.
Solution: `stop --keep-actors` to keep them.

**Problem: replayed vehicles pile up after each play/stop**
Cause: the server's `stop_replayer(False)` does not remove them (CARLA 1.0 and earlier).
Solution: `stop --clear-scene`.

## Outputs

Server state: the recorded scene re-enacted on the running server. Optionally
regenerated sensor data (with `--replay-sensors`). No file is produced.

Detail (time window semantics, sensors/weather, map override, sync interaction)
in [references/replay.md](references/replay.md).
