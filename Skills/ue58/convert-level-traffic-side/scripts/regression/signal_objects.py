#!/usr/bin/env python3
"""Checks that the objects CARLA reads as signals still govern lanes after a traffic-side conversion.

    python3 signal_objects.py SOURCE.xodr TARGET.xodr [--report report.md]

CARLA parses two kinds of OpenDRIVE <object> as signals: Speed_N (a speed limit) and Stencil_STOP (a stop). Such an
object has no <validity>: it governs the driving lanes on the side of its road that its orientation names, at its
s. Junction roads often carry lanes on one side only, so an object whose orientation names the other side governs
nothing: a speed limit that never applies, a stop with no box. traffic.py and speed_limits.py do not see this on
junction roads, which have no <speed> of their own and are left out of the lane comparison.

Each object is matched by id between the two files and judged:
  ok      governs lanes in both
  lost    governed lanes in the source and none in the target: a regression
  none    governs no lane in either (the source's own gap, kept)
  gained  governed no lane in the source and some in the target
Exits 1 when any object is lost or missing from the target.
"""
import argparse
import sys
import xml.etree.ElementTree as ET

DRIVING_TYPES = {'driving', 'bidirectional', 'entry', 'exit', 'onramp', 'offramp', 'connectingramp'}


def parsed_as_signal(name):
    """Whether CARLA reads an object of this name as a signal (ObjectParser)."""
    return name[:6] in ('Speed_', 'speed_') or 'Stencil_STOP' in name


def driving_sides(road, s):
    """The sides (1 left, -1 right) of a road with a driving lane in the lane section at s."""
    section = None
    for candidate in road.iter('laneSection'):
        if float(candidate.get('s', 0.0)) <= s + 1e-9:
            section = candidate
    sides = set()
    if section is None:
        return sides
    for side, sign in (('left', 1), ('right', -1)):
        for lane in section.findall(f'{side}/lane'):
            if (lane.get('type') or '').lower() in DRIVING_TYPES:
                sides.add(sign)
    return sides


def signal_objects(path):
    """Every object read as a signal, by id: (name, road id, is on a junction road, governs lanes)."""
    found = {}
    for road in ET.parse(path).getroot().iter('road'):
        objects = road.find('objects')
        if objects is None:
            continue
        for elem in objects.findall('object'):
            name = elem.get('name') or ''
            if not parsed_as_signal(name):
                continue
            named = {'+': {1}, '-': {-1}}.get(elem.get('orientation'), {1, -1})
            governs = bool(named & driving_sides(road, float(elem.get('s', 0.0))))
            found[elem.get('id')] = (name, road.get('id'), road.get('junction', '-1') != '-1', governs)
    return found


def main():  # pylint: disable=too-many-locals
    """Compares, writes the report, exits 1 on a lost or missing object."""
    parser = argparse.ArgumentParser(description=__doc__.split('\n', maxsplit=1)[0])
    parser.add_argument('source')
    parser.add_argument('target')
    parser.add_argument('--report')
    args = parser.parse_args()

    source, target = signal_objects(args.source), signal_objects(args.target)
    rows, counts = [], {'ok': 0, 'lost': 0, 'none': 0, 'gained': 0, 'missing': 0}
    for object_id, (name, road_id, _, governs) in sorted(source.items(), key=lambda item: item[0]):
        if object_id not in target:
            verdict = 'missing'
        else:
            now = target[object_id][3]
            verdict = {(True, True): 'ok', (True, False): 'lost',
                       (False, False): 'none', (False, True): 'gained'}[(governs, now)]
        counts[verdict] += 1
        if verdict != 'ok':
            where = target.get(object_id, (None, '-', False))
            rows.append(f"| {object_id} | {name} | {road_id} | {where[1]}{' (junction)' if where[2] else ''} "
                        f'| {verdict} |')
    result = 'FAIL' if counts['lost'] or counts['missing'] else 'PASS'
    lines = ['# Objects read as signals', '', f'- source: {args.source}', f'- target: {args.target}',
             f'- objects: {len(source)}'] + [f'- {key}: {value}' for key, value in counts.items()] + \
        [f'- result: {result}', '']
    if rows:
        lines += ['| id | name | source road | target road | verdict |', '| --- | --- | --- | --- | --- |'] + rows
    text = '\n'.join(lines) + '\n'
    if args.report:
        with open(args.report, 'w', encoding='utf-8') as report:
            report.write(text)
    print(text, end='')
    return 1 if result == 'FAIL' else 0


if __name__ == '__main__':
    sys.exit(main())
