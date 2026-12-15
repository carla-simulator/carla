#!/usr/bin/env python3
"""Replay a recorded CARLA .log, control its speed, follow an actor, and stop.

Commands:

    play  --file run.log                     replay the whole log
    play  --file run.log --start 5 --duration 10 --follow 87
    play  --file run.log --time-factor 2.0   replay at 2x
    play  --file run.log --replay-sensors --replay-weather
    speed --factor 0.5                       change speed of the running replay
    stop  [--keep-actors] [--clear-scene]    stop replaying

`play` re-creates the recorded scene on the server and prints the server's replay
summary. `--follow` moves the spectator with that actor id (0 = no follow).
`--start` seconds from the beginning (negative = from the end), `--duration` 0 =
to the end. `--replay-sensors` regenerates sensor data from re-attached sensors;
`--replay-weather` restores the recorded weather. `--map-override` replays onto a
different map (for OpenDRIVE-only logs).

Time factor is a replayer setting, so it is applied before `play` and can be
changed live with `speed`.

Connection comes from the environment (see env.sh): CARLA_HOST/PORT/TIMEOUT.
"""
from __future__ import annotations

import argparse
import re
import os
import time

import carla  # provided by the active interpreter; check_env.sh verifies this


def _client() -> carla.Client:
    client = carla.Client(os.environ.get("CARLA_HOST", "127.0.0.1"),
                          int(os.environ.get("CARLA_PORT", "2000")))
    client.set_timeout(float(os.environ.get("CARLA_TIMEOUT", "60.0")))
    return client


def _stop_holders():
    """SIGINT any local spawn skill that is holding actors in the world.

    The spawn skills stay resident on purpose (their Traffic Manager and walker
    controllers die with the client), and each one cleans up and restores the
    clock in a `finally`. So the right way to end them is SIGINT, not a kill:
    they then remove their own actors and hand the world back asynchronous,
    which is what a replay wants -- the replayer runs SERVER-side, so nothing
    needs to own the clock during playback, and a client that does own it just
    paces the replay to its own tick rate.

    Matching is done on /proc argv, not on a command-line substring: a shell
    whose own command line merely *quotes* "vehicles.py spawn --hold" matches a
    substring search and gets signalled, which is a good way to kill the caller
    by accident (observed). argv[0] has to be a python interpreter and argv[1]
    the script itself.

    Local processes only: a holder on another machine cannot be signalled from
    here. Linux only, too: without /proc (Windows) there is nothing to match
    argv against, and on Windows os.kill() with anything but a console event
    TERMINATES the target -- a holder killed that way never cleans up.
    """
    import signal
    if os.name == "nt" or not os.path.isdir("/proc"):
        print("note: cannot look for resident spawn holders here (no /proc); stop "
              "any `--hold` spawn with Ctrl+C yourself, or its actors stay in the "
              "replay")
        return []
    scripts = ("vehicles.py", "walkers.py", "sensors.py", "populate.py")
    # Resident observers that would spoil a replay: a spectator `follow` fights
    # the replayer for the camera (and keeps aiming at a destroyed actor), and
    # the debug overlays draw into the replay -- and into any camera capture.
    observers = {"spectator.py": "follow", "bounding_boxes.py": "draw",
                 "traffic_lights.py": "draw"}
    stopped = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/cmdline", "rb") as handle:
                argv = handle.read().split(b"\0")
        except OSError:
            continue
        argv = [a.decode("utf-8", "replace") for a in argv if a]
        if len(argv) < 3:
            continue
        if os.path.basename(argv[0]).split(".")[0] not in ("python", "python3"):
            continue
        # Skip interpreter flags (`python3 -u script.py ...`, `-I`, `-X opt`)
        # so the script is found wherever it sits; matching argv[1] alone
        # missed every holder started with -u.
        i = 1
        while i < len(argv) and argv[i].startswith("-"):
            i += 2 if argv[i] in ("-X", "-W") else 1
        argv = [argv[0]] + argv[i:]
        if len(argv) < 3:
            continue
        name = os.path.basename(argv[1])
        if name in scripts:
            if "spawn" not in argv[2:] or "--hold" not in argv:
                continue
        elif name in observers:
            if argv[2] != observers[name]:
                continue
        else:
            continue
        pid = int(entry)
        if pid == os.getpid():
            continue
        try:
            os.kill(pid, signal.SIGINT)
        except OSError:
            continue
        stopped.append((pid, os.path.basename(argv[1])))
        print(f"stopped holder pid {pid}: {os.path.basename(argv[1])} "
              "(SIGINT, so it cleans up its own actors)")
    # Let each one run its finally block: destroy its actors, restore the clock.
    # Bounded, and it has to actually sleep: a bare counter spun through its
    # budget in microseconds and returned before any holder had exited.
    deadline = time.monotonic() + 20.0
    while any(_alive(pid) for pid, _ in stopped) and time.monotonic() < deadline:
        time.sleep(0.1)
    return stopped


def _alive(pid):
    if os.name == "nt":
        return False   # os.kill(pid, 0) would terminate it on Windows
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _release_clock_if_stalled(client):
    """Put the world back to asynchronous if nothing is ticking it.

    After the holders exit there is no clock owner, and a synchronous world
    with no ticker does not advance -- the replay would sit there doing
    nothing. The replayer is server-driven, so asynchronous is the correct
    mode for it.
    """
    world = client.get_world()
    settings = world.get_settings()
    if not settings.synchronous_mode:
        return
    settings.synchronous_mode = False
    settings.fixed_delta_seconds = None
    world.apply_settings(settings)
    print("world set back to asynchronous: the replayer is server-side and "
          "needs no client to tick it")


def _clear_scene(client, note="before replaying (--keep-scene to replay on top "
                              "of what is there)"):
    """Empty the world before replaying.

    A replay RECREATES every actor the log holds, so anything already in the
    world is duplicated rather than replaced: replaying a 50-car log into a
    live 50-car scene gives 100 vehicles driving through each other, which is
    what made the first replay here unreadable. Clearing first means what you
    see is the recording and nothing else.

    Traffic signs and the spectator stay -- they belong to the map, not to the
    scene.
    """
    world = client.get_world()
    world.wait_for_tick()
    doomed = [a for a in world.get_actors()
              if a.type_id.startswith(("vehicle.", "walker.", "controller.",
                                       "sensor."))]
    if not doomed:
        return 0
    # Controllers before their walkers, or the walkers leave ghost actors.
    doomed.sort(key=lambda a: 0 if a.type_id.startswith("controller.") else 1)
    for a in doomed:
        if a.type_id.startswith("controller."):
            try:
                a.stop()
            except RuntimeError:
                pass
    try:
        responses = client.apply_batch_sync(
            [carla.command.DestroyActor(a.id) for a in doomed], False)
        gone = sum(1 for r in responses if not r.error)
    except RuntimeError:
        gone = 0
        for a in doomed:
            try:
                if a.destroy():
                    gone += 1
            except RuntimeError:
                pass
    print(f"cleared the scene: removed {gone} actor(s) {note}")
    return gone


def cmd_play(args: argparse.Namespace) -> None:
    client = _client()
    if not args.keep_scene:
        _stop_holders()
        _release_clock_if_stalled(client)
        _clear_scene(client)
    if args.ignore_hero:
        client.set_replayer_ignore_hero(True)
    if args.ignore_spectator:
        client.set_replayer_ignore_spectator(True)
    client.set_replayer_time_factor(args.time_factor)  # applied before replay starts
    # The server places the spectator at the followed actor's transform plus
    # this offset, in the actor's frame (CarlaReplayerHelper::SetCameraPosition).
    # A zero Transform() puts the camera at the actor's origin -- inside the
    # car, at road level -- so always pass a real chase offset. The defaults
    # match the API's own default for replay_file.
    offset = carla.Transform(
        carla.Location(x=-args.follow_distance, y=0.0, z=args.follow_height),
        carla.Rotation(pitch=args.follow_pitch),
    )
    ret = client.replay_file(
        args.file, args.start, args.duration, args.follow,
        args.replay_sensors, args.replay_weather,
        offset, args.map_override,
    )
    follow_note = (f" (spectator {args.follow_distance:g} m behind, "
                   f"{args.follow_height:g} m up, pitch {args.follow_pitch:g})"
                   if args.follow else "")
    print(f"replaying {args.file}  start={args.start}s duration="
          f"{'all' if args.duration == 0 else str(args.duration)+'s'} "
          f"follow={args.follow}{follow_note} time_factor={args.time_factor}")
    if ret:
        print(ret)  # server's summary (or an error string if the file is bad)
    if args.follow and not args.no_sync:
        _tick_followed_replay(client, ret or "", args)


def _tick_followed_replay(client, info, args):
    """Drive a followed replay from a synchronous clock until it ends.

    The replayer runs server-side, so asynchronous mode plays it, but a
    followed spectator is jerky to watch there: the server steps at a varying
    rate and the camera is re-placed at a varying delta each frame. Owning a
    fixed-step synchronous clock gives one replay step, one camera placement
    and one rendered frame per tick. Already synchronous means another client
    (a read-sensor capture, a holder) owns the clock: observe, never tick.
    """
    world = client.get_world()
    previous = world.get_settings()
    if previous.synchronous_mode:
        print("world is already synchronous — another client owns the clock; not ticking")
        return
    m = re.search(r"Replaying from ([\d.]+) s - ([\d.]+) s", info)
    if not m:
        return  # no replay started (bad file, map load pending): nothing to drive
    span = (float(m.group(2)) - float(m.group(1))) / max(args.time_factor, 1e-6)
    settings = world.get_settings()
    settings.synchronous_mode = True
    settings.fixed_delta_seconds = args.delta
    world.apply_settings(settings)
    print(f"world was asynchronous -> synchronous, fixed_delta_seconds={args.delta:g} "
          f"({1.0 / args.delta:g} Hz); ticking the {span:g} s replay (Ctrl-C stops early)")
    try:
        start = None
        while True:
            world.tick()
            now = world.get_snapshot().timestamp.elapsed_seconds
            start = now if start is None else start
            if now - start >= span:
                break
    except KeyboardInterrupt:
        pass
    finally:
        world.apply_settings(previous)
        print("replay finished; world settings restored (asynchronous)")


def _sibling(skill, module):
    """Import a sibling skill's script (create-sensor, read-sensor) as a module."""
    import importlib, sys
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", skill, "scripts")
    if path not in sys.path:
        sys.path.insert(0, path)
    return importlib.import_module(module)


def _find_replayed(client, world, log, follow_id):
    """The live actor that replays recorded actor `follow_id`.

    The replayer may give replayed actors new ids (its MappedId table is not
    exposed), so the recorded id is only a first guess. The log's Create record
    gives the type and spawn point; fall back to the actor of that type nearest
    to it.
    """
    info = client.show_recorder_file_info(log, False)
    m = re.search(rf"Create {follow_id}: (\S+) \(\d+\) at \(([-\d.]+), ([-\d.]+), ([-\d.]+)\)", info)
    if not m:
        raise SystemExit(f"actor {follow_id} is not created in {log}; pick an id from "
                         "query-recording info --file LOG")
    type_id = m.group(1)
    spawn = carla.Location(*(float(m.group(i)) / 100.0 for i in (2, 3, 4)))  # log is in cm
    same = world.get_actor(follow_id)
    if same is not None and same.type_id == type_id:
        return same
    candidates = [a for a in world.get_actors() if a.type_id == type_id]
    if not candidates:
        raise SystemExit(f"no replayed {type_id} found in the world")
    return min(candidates, key=lambda a: a.get_location().distance(spawn))


def cmd_capture(args: argparse.Namespace) -> None:
    """Replay a log and record a set of sensors on the followed actor, frame-locked.

    The clock is taken BEFORE replay_file, so the replay advances only on this
    client's ticks: spawning the sensors, the auto-exposure warm-up and slow
    writes cost no replay time, and the replay cannot run out while a capture
    is still saving. Spawning sensors after a free-running replay has started
    races the replay instead.

    The sensors are spawned by create-sensor (`--type` + mount, or `--rig`) and
    saved by read-sensor's frame-aligned writer, so the output is the same as
    `read-sensor save --ids ...`: one directory per sensor and frames.jsonl.
    """
    sensors_mod = _sibling("create-sensor", "sensors")
    reader = _sibling("read-sensor", "read_sensor")
    if bool(args.type) == bool(args.rig):
        raise SystemExit("give the sensor set with exactly one of --type or --rig")

    client = _client()
    world = client.get_world()
    if args.keep_scene:
        if world.get_settings().synchronous_mode:
            raise SystemExit("world is synchronous and owned by another client; capture "
                             "needs the clock (stop that client, or drop --keep-scene)")
    else:
        _stop_holders()
        _release_clock_if_stalled(client)
        _clear_scene(client)
    previous = world.get_settings()
    settings = world.get_settings()
    settings.synchronous_mode = True
    settings.fixed_delta_seconds = args.delta
    world.apply_settings(settings)

    sensors = []
    try:
        follow_offset = carla.Transform(
            carla.Location(x=-args.follow_distance, y=0.0, z=args.follow_height),
            carla.Rotation(pitch=args.follow_pitch))
        client.set_replayer_time_factor(1.0)
        info = client.replay_file(args.file, args.start, args.duration, args.follow,
                                  False, False, follow_offset, "")
        m = re.search(r"Replaying from ([\d.]+) s - ([\d.]+) s", info or "")
        if not m:
            raise SystemExit(f"replay did not start:\n{info}")
        span = float(m.group(2)) - float(m.group(1))
        world.tick()  # the replayer creates the recorded actors on this frame
        target = _find_replayed(client, world, args.file, args.follow)

        if args.rig:
            path = (args.rig if os.path.isfile(args.rig)
                    else sensors_mod.rig_path(preset=args.rig))
            sensors = [s for _, s in sensors_mod.spawn_rig(world, path, target)]
            where = f"rig {args.rig}"
        else:
            # Without a mount, the sensors sit where the followed spectator
            # does, so they see what the window shows.
            mount = dict(x=-args.follow_distance, y=0.0, z=args.follow_height,
                         pitch=args.follow_pitch, yaw=0.0, roll=0.0)
            for k in mount:
                if getattr(args, k) is not None:
                    mount[k] = getattr(args, k)
            ns = argparse.Namespace(
                ros=False, ros_name=None, ros_topic_name=None, ros_frame_id=None,
                no_ros_tf=False, attr=args.attr, parent_id=target.id, attach_to=None,
                attachment=args.attachment, **mount)
            types = [t.strip() for t in args.type.split(",") if t.strip()]
            sensors = sensors_mod._spawn_many(world, types, ns)
            where = "mount ({x:g},{y:g},{z:g}) pitch {pitch:g} yaw {yaw:g}".format(**mount)
        print(f"replaying {args.file} ({span:g} s), following id={target.id} ({target.type_id}); "
              f"{len(sensors)} sensor(s) on it, {where}")

        needed = (args.warmup + args.seconds / args.delta + 2) * args.delta
        if needed > span:
            print(f"warning: warm-up + capture need {needed:g} s but the replay window is "
                  f"{span:g} s; the last frames show the scene after the replay ended")

        save_args = argparse.Namespace(out=args.out, delta=args.delta, no_sync=False,
                                       warmup=args.warmup, frame_timeout=args.frame_timeout,
                                       frames=args.frames, seconds=args.seconds)
        reader._save_many(world, sensors, save_args, clock_owned=True)
    finally:
        for s in sensors:  # read-sensor has already stopped them
            try:
                s.destroy()
            except RuntimeError:
                pass
        world.apply_settings(previous)
        print("sensors destroyed; world settings restored (the replay carries on asynchronously)")


def cmd_speed(args: argparse.Namespace) -> None:
    _client().set_replayer_time_factor(args.factor)
    print(f"replay time_factor set to {args.factor} "
          f"({'faster' if args.factor > 1 else 'slower' if args.factor < 1 else 'real-time'})")


def cmd_stop(args: argparse.Namespace) -> None:
    client = _client()
    client.stop_replayer(args.keep_actors)
    print(f"replay stopped (keep_actors={args.keep_actors})")
    if args.clear_scene:
        # For servers whose stop_replayer(False) leaves the replayed actors
        # behind (CARLA 1.0 and earlier, and any replay that had already
        # reached its end there). It removes every actor, not only replayed
        # ones, so it is opt-in.
        _clear_scene(client, note="left in the world")


def main() -> None:
    p = argparse.ArgumentParser(description="Replay a CARLA recording.")
    sub = p.add_subparsers(dest="cmd", required=True)

    pp = sub.add_parser("play", help="replay a .log")
    pp.add_argument("--file", required=True, help="server-side .log path")
    pp.add_argument("--start", type=float, default=0.0, help="start time s (negative = from end)")
    pp.add_argument("--duration", type=float, default=0.0, help="seconds to replay (0 = all)")
    pp.add_argument("--follow", type=int, default=0, help="actor id for the spectator to follow (0 = none)")
    pp.add_argument("--follow-distance", type=float, default=10.0,
                    help="metres the spectator sits behind the followed actor (default 10)")
    pp.add_argument("--follow-height", type=float, default=5.0,
                    help="metres the spectator sits above the followed actor (default 5)")
    pp.add_argument("--follow-pitch", type=float, default=-25.0,
                    help="spectator pitch in degrees, negative looks down (default -25)")
    pp.add_argument("--delta", type=float, default=0.05,
                    help="fixed_delta_seconds when a followed replay takes the clock (default 0.05 = 20 Hz)")
    pp.add_argument("--no-sync", action="store_true",
                    help="with --follow, return at once and let the replay run asynchronously (jerky camera)")
    pp.add_argument("--time-factor", type=float, default=1.0, help="playback speed (1.0 = real time)")
    pp.add_argument("--replay-sensors", action="store_true", help="regenerate sensor data")
    pp.add_argument("--replay-weather", action="store_true", help="restore recorded weather")
    pp.add_argument("--map-override", default="", help="replay onto a different map")
    pp.add_argument("--ignore-hero", action="store_true", help="do not replay the hero actor")
    pp.add_argument("--ignore-spectator", action="store_true", help="do not move the spectator")
    pp.add_argument("--keep-scene", action="store_true",
                    help="do not clear the world first. The replay recreates "
                         "the log's actors, so anything already there is "
                         "duplicated — 50 live cars plus a 50-car log is 100 "
                         "vehicles sharing the same road")
    pp.set_defaults(func=cmd_play)

    pc = sub.add_parser("capture", help="replay and record a set of sensors on the followed actor, frame-locked")
    pc.add_argument("--file", required=True, help="server-side .log path")
    pc.add_argument("--follow", type=int, required=True,
                    help="recorded actor id to follow (spectator) and mount the sensors on")
    pc.add_argument("--out", required=True, help="output directory (read-sensor layout)")
    src = pc.add_argument_group("sensor set (create-sensor): exactly one of")
    src.add_argument("--type", help="comma-separated types on one mount, e.g. "
                     "camera.rgb,camera.semantic_segmentation,lidar.ray_cast")
    src.add_argument("--rig", help="create-sensor rig: a preset (av, surround) or a JSON rig file")
    mnt = pc.add_argument_group("mount for --type (default: where the followed spectator sits)")
    for k in ("x", "y", "z", "pitch", "yaw", "roll"):
        mnt.add_argument(f"--{k}", type=float)
    mnt.add_argument("--attachment", choices=("Rigid", "SpringArm", "SpringArmGhost"), default="Rigid")
    mnt.add_argument("--attr", action="append",
                     help="blueprint attribute key=value, repeatable; applied to every sensor that has it "
                          "(e.g. --attr image_size_x=1280 --attr image_size_y=720)")
    pc.add_argument("--seconds", type=float, default=5.0, help="simulated seconds to save (default 5)")
    pc.add_argument("--frames", type=int, default=0, help="stop after this many frames instead")
    pc.add_argument("--start", type=float, default=0.0, help="replay start time s (negative = from end)")
    pc.add_argument("--duration", type=float, default=0.0, help="seconds to replay (0 = all)")
    pc.add_argument("--delta", type=float, default=0.05, help="fixed_delta_seconds (default 0.05 = 20 Hz)")
    pc.add_argument("--warmup", type=int, default=15,
                    help="frames discarded first so auto exposure settles (default 15)")
    pc.add_argument("--follow-distance", type=float, default=10.0, help="spectator metres behind (default 10)")
    pc.add_argument("--follow-height", type=float, default=5.0, help="spectator metres up (default 5)")
    pc.add_argument("--follow-pitch", type=float, default=-25.0, help="spectator pitch (default -25)")
    pc.add_argument("--frame-timeout", type=float, default=10.0,
                    help="seconds to wait for a sensor frame before giving up")
    pc.add_argument("--keep-scene", action="store_true", help="do not clear the world first")
    pc.set_defaults(func=cmd_capture)

    psp = sub.add_parser("speed", help="change the running replay's speed")
    psp.add_argument("--factor", type=float, required=True, help="time factor (2.0 = 2x, 0.5 = half)")
    psp.set_defaults(func=cmd_speed)

    pst = sub.add_parser("stop", help="stop replaying and remove the replayed actors")
    pst.add_argument("--keep-actors", action="store_true", help="leave replayed actors in the world")
    pst.add_argument("--clear-scene", action="store_true",
                     help="then remove every vehicle, walker, controller and sensor, "
                          "for servers that leave replayed actors behind")
    pst.set_defaults(func=cmd_stop)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
