#!/usr/bin/env python3
"""Checks the traffic side of the world loaded on a running server: rule, lights and their trigger boxes."""
# pylint: disable=too-many-locals,too-many-branches,too-many-statements

import os
import sys

import carla


def main():
    """Reports the rule, the signal actors and where their trigger boxes and lights stand."""
    client = carla.Client(os.environ.get('CARLA_HOST', '127.0.0.1'), int(os.environ.get('CARLA_PORT', '2000')))
    client.set_timeout(30.0)
    world = client.get_world()
    carla_map = world.get_map()
    waypoints = carla_map.generate_waypoints(20.0)
    rules = {w.is_rht for w in waypoints}
    rule = 'mixed' if len(rules) > 1 else ('RHT' if rules.pop() else 'LHT')
    print(f'map {carla_map.name}: {rule}')

    lights = list(world.get_actors().filter('traffic.traffic_light'))
    signs = list(world.get_actors().filter('traffic.stop')) + list(world.get_actors().filter('traffic.yield'))
    print(f'traffic lights {len(lights)}, stop and yield signs {len(signs)}')
    if not lights and not signs:
        print('WARN  no signal actors: a map whose OpenDRIVE has no <controller> spawns no lights')

    # A level's sign is tied to the nearest OpenDRIVE signal in 3D, so a painted stencil can take it over.
    names = {lm.id: lm.name for lm in carla_map.get_all_landmarks()}
    untied = 0
    for actor in lights + signs:
        signal_id = actor.get_opendrive_id()
        if not signal_id:
            untied += 1
        elif names.get(signal_id, '').startswith('Stencil'):
            print(f'WARN  {actor.type_id} at {actor.get_location()} is tied to the painted {names[signal_id]} '
                  f'{signal_id}, not to a sign; move the stencil or the signal apart')
    if untied:
        print(f'note  {untied} signal actors have no OpenDRIVE signal (stock Town10 has six such duplicates)')

    # Each trigger box should sit about 3 m before the junction it leads into.
    distances = []
    for actor in lights + signs:
        box = actor.trigger_volume
        location = actor.get_transform().transform(box.location)
        waypoint = carla_map.get_waypoint(location, project_to_road=True, lane_type=carla.LaneType.Driving)
        if waypoint is None:
            continue
        distance = 0.0
        while not waypoint.is_junction and distance < 60.0:
            following = waypoint.next(0.5)
            if not following:
                break
            waypoint = following[0]
            distance += 0.5
        if waypoint.is_junction:
            distances.append(distance)
    if distances:
        distances.sort()
        median = distances[len(distances) // 2]
        level = 'PASS' if median >= 2.0 else 'WARN'
        note = '' if level == 'PASS' else \
            ' — the server places them at the junction entrance; it predates the left-hand traffic fix'
        print(f'{level}  trigger boxes: median {median:.1f} m before the junction{note}')

    kerb = 'right' if rule == 'RHT' else 'left'
    sides = {'left': 0, 'right': 0}
    for light in lights:
        location = light.get_transform().location
        for stop in light.get_stop_waypoints():
            offset = location - stop.transform.location
            right = stop.transform.get_right_vector()
            sides['right' if offset.x * right.x + offset.y * right.y > 0 else 'left'] += 1
    total = sides['left'] + sides['right']
    if total:
        print(f'lights on the {kerb} of the lane they stop: {sides[kerb]} of {total}')
    sys.exit(0)


if __name__ == '__main__':
    main()
