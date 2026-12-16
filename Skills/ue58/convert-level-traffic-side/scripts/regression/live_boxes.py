#!/usr/bin/env python3
"""Writes, as JSON, every traffic light and sign of the world loaded on a running server, with its boxes.

    python3 live_boxes.py --out boxes.json

For each actor: id, type, OpenDRIVE signal, transform, trigger boxes (get_trigger_volumes) and check boxes
(get_check_volumes), all in world coordinates, metres and degrees. A summary gives what check_live.py of
convert-map-traffic-side reports: the traffic rule, how many actors are tied to a signal, and how many lights stand
on the kerb side of the lanes they stop. The regression compares two of these files with compare.py.
"""
import argparse
import json
import os
from collections import Counter

import carla


def box(b):
    """A world-space carla.BoundingBox as [x, y, z, ex, ey, ez, yaw]."""
    return [round(v, 3) for v in (b.location.x, b.location.y, b.location.z,
                                  b.extent.x, b.extent.y, b.extent.z, b.rotation.yaw)]


def main():
    """Connects, reads every signal actor, writes the file."""
    parser = argparse.ArgumentParser(description=__doc__.split('\n', maxsplit=1)[0])
    parser.add_argument('--out', required=True)
    parser.add_argument('--host', default=os.environ.get('CARLA_HOST', '127.0.0.1'))
    parser.add_argument('--port', type=int, default=int(os.environ.get('CARLA_PORT', '2000')))
    args = parser.parse_args()
    client = carla.Client(args.host, args.port)
    client.set_timeout(60.0)
    world = client.get_world()
    carla_map = world.get_map()
    rules = {w.is_rht for w in carla_map.generate_waypoints(20.0)}
    rule = 'mixed' if len(rules) > 1 else ('RHT' if rules.pop() else 'LHT')
    landmarks = Counter(lm.type for lm in carla_map.get_all_landmarks())

    actors = []
    kerb_side = total_sides = 0
    for actor in sorted(world.get_actors().filter('traffic.*'), key=lambda a: a.id):
        if not hasattr(actor, 'get_trigger_volumes'):
            continue
        tf = actor.get_transform()
        entry = {'id': actor.id, 'type': actor.type_id, 'signal': actor.get_opendrive_id(),
                 'loc': [round(tf.location.x, 3), round(tf.location.y, 3), round(tf.location.z, 3)],
                 'yaw': round(tf.rotation.yaw, 2),
                 'triggers': [box(b) for b in actor.get_trigger_volumes()]}
        try:
            entry['checks'] = [box(b) for b in actor.get_check_volumes()]
        except (AttributeError, RuntimeError):
            entry['checks'] = None
        if actor.type_id == 'traffic.traffic_light':
            for stop in actor.get_stop_waypoints():
                offset = tf.location - stop.transform.location
                right = stop.transform.get_right_vector()
                on_right = offset.x * right.x + offset.y * right.y > 0
                kerb_side += on_right == (rule == 'RHT')
                total_sides += 1
        actors.append(entry)

    kinds = Counter(a['type'] for a in actors)
    summary = {'map': carla_map.name, 'rule': rule, 'actors': dict(sorted(kinds.items())),
               'untied': sum(1 for a in actors if not a['signal']),
               'lights_on_kerb_side': [kerb_side, total_sides],
               'landmarks': dict(sorted(landmarks.items()))}
    with open(args.out, 'w', encoding='utf-8') as f:
        json.dump({'summary': summary, 'actors': actors}, f, indent=1)
    print(json.dumps(summary))


if __name__ == '__main__':
    main()
