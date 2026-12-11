#!/usr/bin/env python3
"""Checks every sign and light box of the world loaded on a running server against the lanes under it.

    python3 diagnose.py --out diagnose.json [--md diagnose.md]

For each trigger box of each traffic.* actor, the driving lane under the box centre, and:
  no_lane        the box covers no driving lane
  far_side       the actor stands on the far side of the lane, not the kerb side (right in RHT, left in LHT)
  exit_lane      a stop/yield/light box whose lane leaves a junction near it instead of entering one
  no_junction    a stop/yield/light box with no junction within 30 m ahead or behind
For lights, also every stop waypoint not on the kerb side (lights_far_side), and per junction with lights
the lanes entering it that no light stops (uncovered). Nothing is changed in the world.
Run it on the source level and on the converted one: a flag found only on the converted level is a conversion
error, one found on both is how the town was built.
"""
import argparse
import json
import os

import carla

AHEAD = 30.0
STEP = 2.0


def junction_distance(wp, forward):
    """Metres to the first junction waypoint going forward (or backward), None if none within AHEAD."""
    travelled = 0.0
    current = wp
    while travelled < AHEAD:
        nxt = current.next(STEP) if forward else current.previous(STEP)
        if not nxt:
            return None
        current = nxt[0]
        travelled += STEP
        if current.is_junction:
            return travelled
    return None


def lateral(actor_loc, wp):
    """Signed distance of actor_loc from the lane centre, positive on the lane's right."""
    right = wp.transform.get_right_vector()
    d = actor_loc - wp.transform.location
    return d.x * right.x + d.y * right.y


def check_box(actor, tf, b, carla_map, rht):
    """Flags for one trigger box."""
    loc = carla.Location(b.location.x, b.location.y, b.location.z)
    wp = carla_map.get_waypoint(loc, project_to_road=False, lane_type=carla.LaneType.Driving)
    entry = {'box': [round(v, 2) for v in (b.location.x, b.location.y, b.extent.x, b.extent.y, b.rotation.yaw)]}
    if wp is None:
        entry['flags'] = ['no_lane']
        return entry
    entry.update(road=wp.road_id, lane=wp.lane_id, section=wp.section_id, junction=wp.is_junction)
    flags = []
    side = lateral(tf.location, wp)
    entry['lateral'] = round(side, 2)
    if (side > 0) != rht and abs(side) > 1.0:
        flags.append('far_side')
    if actor.type_id.split('.')[1] in ('stop', 'yield', 'traffic_light') and not wp.is_junction:
        ahead, behind = junction_distance(wp, True), junction_distance(wp, False)
        entry['junction_ahead'], entry['junction_behind'] = ahead, behind
        if ahead is None and behind is None:
            flags.append('no_junction')
        elif ahead is None or (behind is not None and behind + 4.0 < ahead):
            flags.append('exit_lane')
    entry['flags'] = flags
    return entry


def diagnose(world):
    """Every traffic.* actor with its boxes checked."""
    carla_map = world.get_map()
    rules = {w.is_rht for w in carla_map.generate_waypoints(20.0)}
    rht = rules == {True}
    out = []
    for actor in sorted(world.get_actors().filter('traffic.*'), key=lambda a: a.id):
        if not hasattr(actor, 'get_trigger_volumes'):
            continue
        tf = actor.get_transform()
        entry = {'id': actor.id, 'type': actor.type_id, 'signal': actor.get_opendrive_id(),
                 'loc': [round(tf.location.x, 2), round(tf.location.y, 2)], 'yaw': round(tf.rotation.yaw, 1),
                 'boxes': [check_box(actor, tf, b, carla_map, rht) for b in actor.get_trigger_volumes()]}
        flags = sorted({f for b in entry['boxes'] for f in b['flags']})
        if actor.type_id == 'traffic.traffic_light':
            far = []
            for stop in actor.get_stop_waypoints():
                side = lateral(tf.location, stop)
                if (side > 0) != rht:
                    far.append([stop.road_id, stop.lane_id])
            if far:
                entry['lights_far_side'] = far
                flags.append('light_far_side')
        if not entry['boxes'] and not actor.type_id.endswith('unknown'):
            flags.append('no_box')
        entry['flags'] = flags
        out.append(entry)
    return {'map': carla_map.name, 'rule': 'RHT' if rht else 'LHT', 'actors': out,
            'uncovered': uncovered_entries(world)}


def uncovered_entries(world):
    """Lanes entering a junction that has traffic lights, with no light stopping them: traffic there runs free."""
    stopped, junctions = set(), {}
    for light in world.get_actors().filter('traffic.traffic_light'):
        for stop in light.get_stop_waypoints():
            stopped.add((stop.road_id, stop.lane_id))
        for wp in light.get_affected_lane_waypoints():
            for nxt in wp.next(8.0):
                if nxt.is_junction:
                    junction = nxt.get_junction()
                    junctions[junction.id] = junction
    out = []
    for jid, junction in sorted(junctions.items()):
        entries = set()
        for entry, _ in junction.get_waypoints(carla.LaneType.Driving):
            for prev in entry.previous(1.0):
                if not prev.is_junction:
                    entries.add((prev.road_id, prev.lane_id))
        missing = sorted(entries - stopped)
        if missing:
            out.append({'junction': jid, 'entries': len(entries), 'uncovered': missing})
    return out


def markdown(result):
    """A table of the flagged actors."""
    lines = [f"# Box diagnosis of {result['map']} ({result['rule']})", '']
    counts = {}
    for a in result['actors']:
        for f in a['flags']:
            counts[f] = counts.get(f, 0) + 1
    lines.append(f"- actors: {len(result['actors'])}; flagged: {sum(1 for a in result['actors'] if a['flags'])}")
    lines.append(f"- flags: {dict(sorted(counts.items()))}")
    for u in result.get('uncovered', []):
        lines.append(f"- junction {u['junction']}: {len(u['uncovered'])} of {u['entries']} entering lanes stopped "
                     f"by no light: {u['uncovered']}")
    lines += ['', '| id | type | signal | loc | yaw | flags | boxes (road/lane, lateral, junction ahead/behind) |',
              '|---|---|---|---|---|---|---|']
    for a in result['actors']:
        if not a['flags']:
            continue
        boxes = '; '.join(
            f"{b.get('road')}/{b.get('lane')} {b.get('lateral')} {b.get('junction_ahead')}/{b.get('junction_behind')}"
            f"{' ' + ','.join(b['flags']) if b['flags'] else ''}" for b in a['boxes'])
        if a.get('lights_far_side'):
            boxes += f" stops far side: {a['lights_far_side']}"
        lines.append(f"| {a['id']} | {a['type']} | {a['signal']} | {a['loc']} | {a['yaw']} | "
                     f"{', '.join(a['flags'])} | {boxes} |")
    return '\n'.join(lines) + '\n'


def main():
    """Connects, diagnoses, writes JSON and optionally markdown."""
    parser = argparse.ArgumentParser(description=__doc__.split('\n', maxsplit=1)[0])
    parser.add_argument('--out', required=True)
    parser.add_argument('--md')
    parser.add_argument('--host', default=os.environ.get('CARLA_HOST', '127.0.0.1'))
    parser.add_argument('--port', type=int, default=int(os.environ.get('CARLA_PORT', '2000')))
    args = parser.parse_args()
    client = carla.Client(args.host, args.port)
    client.set_timeout(60.0)
    result = diagnose(client.get_world())
    with open(args.out, 'w', encoding='utf-8') as f:
        json.dump(result, f, indent=1)
    if args.md:
        with open(args.md, 'w', encoding='utf-8') as f:
            f.write(markdown(result))
    flagged = [a for a in result['actors'] if a['flags']]
    print(json.dumps({'map': result['map'], 'rule': result['rule'], 'actors': len(result['actors']),
                      'flagged': len(flagged)}))


if __name__ == '__main__':
    main()
