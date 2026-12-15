#!/usr/bin/env python3
"""Verifies a traffic-side conversion: the rule, the road count, and how signals sit on their lanes."""
# pylint: disable=too-many-locals

import os
import sys
import xml.etree.ElementTree as ET
from collections import Counter

try:
    import carla
except ImportError:
    carla = None

CONTROL_TYPES = {'1000001': 'traffic light', '206': 'stop', '205': 'yield'}


def rules(path):
    """Returns the road elements of a file and a count of their traffic rules."""
    root = ET.parse(path).getroot()
    roads = root.findall('road')
    return roads, Counter((road.get('rule') or 'RHT').upper() for road in roads)


def approach(waypoint):
    """Walks back from a junction lane to the lane that feeds it."""
    for _ in range(200):
        previous = waypoint.previous(1.0)
        if not previous:
            return None
        waypoint = previous[0]
        if not waypoint.is_junction:
            return waypoint
    return None


def signal_sides(path):
    """Per signal type: lanes controlled, and how many signals stand left or right of them."""
    with open(path, encoding='utf-8') as xodr:
        carla_map = carla.Map('verify', xodr.read())
    sides = Counter()
    for landmark in carla_map.get_all_landmarks():
        name = CONTROL_TYPES.get(landmark.type)
        if name is None:
            continue
        for from_lane, to_lane in landmark.get_lane_validities():
            for lane in range(min(from_lane, to_lane), max(from_lane, to_lane) + 1):
                if lane == 0:
                    continue
                waypoint = carla_map.get_waypoint_xodr(landmark.road_id, lane, landmark.s)
                if waypoint is None or waypoint.lane_type != carla.LaneType.Driving:
                    continue
                feeder = approach(waypoint) if waypoint.is_junction else waypoint
                if feeder is None:
                    continue
                offset = landmark.transform.location - feeder.transform.location
                right = feeder.transform.get_right_vector()
                side = 'right' if offset.x * right.x + offset.y * right.y > 0 else 'left'
                sides[(name, side)] += 1
    return sides


def main():
    """Checks the output of a conversion against its input."""
    source, output = sys.argv[1], sys.argv[2]
    failed = False
    if not os.path.isfile(output) or os.path.getsize(output) < 0.5 * os.path.getsize(source):
        print(f'FAIL  {output} is missing or much smaller than the input')
        sys.exit(1)
    source_roads, source_rules = rules(source)
    output_roads, output_rules = rules(output)
    target = 'LHT' if 'RHT' in source_rules else 'RHT'
    print(f'VERIFY {output} ({os.path.getsize(output) / 1e6:.1f} MB)')
    if set(output_rules) == {target}:
        print(f'PASS  all {len(output_roads)} roads are {target}')
    else:
        print(f'FAIL  road rules in the output: {dict(output_rules)}')
        failed = True
    if len(output_roads) == len(source_roads):
        print(f'PASS  same road count as the input ({len(source_roads)})')
    else:
        print(f'FAIL  road count changed: {len(source_roads)} -> {len(output_roads)}')
        failed = True

    if carla is None:
        print('WARN  carla is not importable: skipped the LibCarla parse and the signal check')
        sys.exit(1 if failed else 0)
    try:
        before = signal_sides(source)
        after = signal_sides(output)
    except Exception as error:  # pylint: disable=broad-except
        print(f'FAIL  LibCarla could not load the output: {error}')
        sys.exit(1)
    print('PASS  LibCarla parses the output')
    kerb = 'left' if target == 'LHT' else 'right'
    for name in CONTROL_TYPES.values():
        b_total = before[(name, 'left')] + before[(name, 'right')]
        a_total = after[(name, 'left')] + after[(name, 'right')]
        if b_total == 0 and a_total == 0:
            continue
        share = after[(name, kerb)] / a_total if a_total else 0.0
        level = 'PASS' if a_total >= 0.8 * b_total and share >= 0.75 else 'WARN'
        print(f'{level}  {name}: controls {a_total} lanes (was {b_total}); {share:.0%} stand on the {kerb} '
              'of their lane')
    print('\nOverhead and far-side lights can legitimately stand on the other side; a WARN is worth a look, '
          'not a failure.')
    sys.exit(1 if failed else 0)


if __name__ == '__main__':
    main()
