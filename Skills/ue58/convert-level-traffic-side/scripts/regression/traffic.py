#!/usr/bin/env python3
"""Runs seeded autopilot traffic on the world loaded on a running server and writes how it drove, as JSON.

    python3 traffic.py --seed 1 --count 50 --seconds 75 --out traffic_seed1.json

Synchronous mode at 20 Hz, Traffic Manager seeded, vehicles and spawn points picked by the seed, so two levels of
the same town get the same traffic. Reported:
  wrong_way   samples (one per vehicle per second, outside junctions) heading more than 90 degrees off its lane
  collisions  vehicles that hit another vehicle at least once
  stuck       vehicles slower than 0.5 m/s over the last 20 s
  distance    metres driven by all vehicles together
  speed_limits  per "road:lane", how many samples (one per vehicle per second) had each speed limit (km/h):
              the limit a vehicle carries is the last speed sign box it crossed (speed_limits.py compares two runs)
With --trace, also where: each wrong-way sample and each stuck vehicle's last place, lane, traffic light
(state) and nearest traffic.* actor within 20 m, so a bad count can be traced to a sign or box.
The world's settings are restored and every spawned actor destroyed on the way out.
"""
import argparse
import collections
import json
import math
import os
import random

import carla

DT = 0.05
STUCK_WINDOW = 20.0
STUCK_SPEED = 0.5


def where(world, carla_map, vehicle):
    """A stuck vehicle's place, lane, the light it waits at and the nearest traffic.* actor."""
    loc = vehicle.get_location()
    wp = carla_map.get_waypoint(loc)
    light = vehicle.get_traffic_light()
    near = min(((a.get_location().distance(loc), a) for a in world.get_actors().filter('traffic.*')
                if a.type_id != 'traffic.unknown' or hasattr(a, 'get_trigger_volumes')),
               default=(None, None), key=lambda x: x[0])
    return {'vehicle': vehicle.id, 'loc': [round(loc.x, 1), round(loc.y, 1)],
            'road': wp.road_id, 'lane': wp.lane_id, 'junction': wp.is_junction,
            'light': [light.id, str(light.get_state())] if light else None,
            'nearest': [near[1].id, near[1].type_id, round(near[0], 1)] if near[1] and near[0] < 20 else None}


def main():  # pylint: disable=too-many-locals,too-many-statements,too-many-branches
    """Spawns, drives, measures, cleans up."""
    parser = argparse.ArgumentParser(description=__doc__.split('\n', maxsplit=1)[0])
    parser.add_argument('--seed', type=int, default=1)
    parser.add_argument('--count', type=int, default=50)
    parser.add_argument('--seconds', type=float, default=75.0)
    parser.add_argument('--out', required=True)
    parser.add_argument('--trace', action='store_true')
    parser.add_argument('--host', default=os.environ.get('CARLA_HOST', '127.0.0.1'))
    parser.add_argument('--port', type=int, default=int(os.environ.get('CARLA_PORT', '2000')))
    parser.add_argument('--tm-port', type=int, default=int(os.environ.get('TM_PORT', '8000')))
    args = parser.parse_args()

    client = carla.Client(args.host, args.port)
    client.set_timeout(60.0)
    world = client.get_world()
    carla_map = world.get_map()
    original = world.get_settings()
    settings = world.get_settings()
    settings.synchronous_mode = True
    settings.fixed_delta_seconds = DT
    world.apply_settings(settings)
    tm = client.get_trafficmanager(args.tm_port)
    tm.set_synchronous_mode(True)
    tm.set_random_device_seed(args.seed)
    world.set_pedestrians_seed(args.seed)

    rng = random.Random(args.seed)
    blueprints = sorted((bp for bp in world.get_blueprint_library().filter('vehicle.*')
                         if int(bp.get_attribute('number_of_wheels')) == 4), key=lambda bp: bp.id)
    spawns = carla_map.get_spawn_points()
    rng.shuffle(spawns)
    vehicles, sensors = [], []
    hits = set()
    try:
        for tf in spawns:
            if len(vehicles) >= args.count:
                break
            bp = rng.choice(blueprints)
            if bp.has_attribute('color'):
                bp.set_attribute('color', rng.choice(bp.get_attribute('color').recommended_values))
            bp.set_attribute('role_name', 'autopilot')
            vehicle = world.try_spawn_actor(bp, tf)
            if vehicle is not None:
                vehicles.append(vehicle)
        world.tick()
        collision_bp = world.get_blueprint_library().find('sensor.other.collision')
        for vehicle in vehicles:
            vehicle.set_autopilot(True, args.tm_port)
            sensor = world.spawn_actor(collision_bp, carla.Transform(), attach_to=vehicle)
            vid = vehicle.id
            sensor.listen(lambda e, vid=vid: hits.add(vid) if e.other_actor.type_id.startswith('vehicle.') else None)
            sensors.append(sensor)

        ticks = int(round(args.seconds / DT))
        per_second = int(round(1.0 / DT))
        stuck_from = ticks - int(round(STUCK_WINDOW / DT))
        wrong_way = samples = 0
        trace_wrong = []
        limits = collections.defaultdict(collections.Counter)
        distance = 0.0
        last = {v.id: v.get_location() for v in vehicles}
        moved_late = {v.id: 0.0 for v in vehicles}
        for tick in range(ticks):
            world.tick()
            if tick % per_second:
                continue
            for vehicle in vehicles:
                tf = vehicle.get_transform()
                step = tf.location.distance(last[vehicle.id])
                last[vehicle.id] = tf.location
                distance += step
                if tick >= stuck_from:
                    moved_late[vehicle.id] += step
                wp = carla_map.get_waypoint(tf.location, project_to_road=False, lane_type=carla.LaneType.Driving)
                if wp is None:
                    continue
                limits[f'{wp.road_id}:{wp.lane_id}'][str(round(vehicle.get_speed_limit()))] += 1
                if wp.is_junction:
                    continue
                samples += 1
                a, b = tf.get_forward_vector(), wp.transform.get_forward_vector()
                if a.x * b.x + a.y * b.y < 0.0:
                    wrong_way += 1
                    if args.trace:
                        trace_wrong.append({'vehicle': vehicle.id, 't': round(tick * DT, 1),
                                            'loc': [round(tf.location.x, 1), round(tf.location.y, 1)],
                                            'road': wp.road_id, 'lane': wp.lane_id})
        stuck_ids = [vid for vid, m in moved_late.items() if m < STUCK_SPEED * STUCK_WINDOW]
        stuck = len(stuck_ids)
        result = {'map': carla_map.name, 'seed': args.seed, 'vehicles': len(vehicles), 'seconds': args.seconds,
                  'wrong_way': wrong_way, 'samples': samples, 'collisions': len(hits), 'stuck': stuck,
                  'distance': round(distance, 1),
                  'speed_limits': {k: dict(v) for k, v in sorted(limits.items())}}
        if args.trace:
            result['trace'] = {'wrong_way': trace_wrong,
                               'stuck': [where(world, carla_map, v) for v in vehicles if v.id in stuck_ids]}
    finally:
        for sensor in sensors:
            sensor.stop()
        client.apply_batch_sync([carla.command.DestroyActor(a) for a in sensors + vehicles])
        tm.set_synchronous_mode(False)
        world.apply_settings(original)
    with open(args.out, 'w', encoding='utf-8') as f:
        json.dump(result, f, indent=1)
    print(json.dumps({k: v for k, v in result.items() if k not in ('trace', 'speed_limits')}))
    return 0 if math.isfinite(distance) else 1


if __name__ == '__main__':
    raise SystemExit(main())
