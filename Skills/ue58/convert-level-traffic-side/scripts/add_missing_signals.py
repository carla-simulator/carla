#!/usr/bin/env python3
"""Adds to an OpenDRIVE file the stop, yield and speed-limit signals a level's sign actors stand for but the file lacks.

    python3 add_missing_signals.py --dump DUMP_DIR --xodr MAP.xodr --out OUT.xodr [--report report.md]

DUMP_DIR is what editor/dump_level.py wrote for the level. A sign actor is missing its signal when no signal of its
type stands within 5 m, the distance CARLA ties actors to signals at; objects CARLA reads as signals (Speed_N,
Stencil_STOP) count. The new signal stands at the actor, on the road
beside it, and is valid on no lane, so CARLA ties the actor to it. The lanes it governs come from the actor's
hand-placed trigger box, which holds next to junctions too: a reference on the road the box covers, at the box, is
valid on the lanes under it. Only the box a vehicle stops or slows in counts: the check boxes of a stop or yield,
on the crossing lanes, are built again by CARLA from the junction's conflicts. A stop or yield whose lanes run into a junction follows the CARLA maps instead: every
junction lane they feed carries the reference, which also gives the sign its check boxes. Traffic lights are left
out: they need a controller and a phase group. --out may be the input file, to replace it; the file is edited as
text, so the rest of it keeps its formatting.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import math
import os
import re
import sys
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
RECIPES = os.path.join(HERE, '..', 'references', 'recipes.json')
TIE_DISTANCE = 500.0   # cm, as the server ties actors to signals
BOX_SAMPLES = 7        # samples along each side of a box's footprint
MIN_SHARE = 0.15       # share of the box a lane must cover to count
TYPES = {'206': 'Sign_Stop', '205': 'Sign_Yield', '274': 'Sign_SpeedLimit'}


def ue_to_od(x, y):
    """UE centimetres, y down, to OpenDRIVE metres, y up."""
    return x / 100.0, -y / 100.0


class Map:
    """Roads, signals and junction links of one OpenDRIVE file."""

    def __init__(self, cx, text):
        import xml.etree.ElementTree as ET
        self.cx = cx
        self.root = ET.fromstring(text)
        self.conv = cx.Converter(self.root)
        self.bounds = {}
        for road in self.conv.roads.values():
            g = road.geometry
            self.bounds[road.id] = (min(g.x) - 20, max(g.x) + 20, min(g.y) - 20, max(g.y) + 20)
        self.signals = []
        for road in self.conv.roads.values():
            for elem in list(road.elem.iter('signal')) + list(road.elem.iter('object')):
                kind = signal_type(elem)
                if elem.get('s') is None or not kind:
                    continue
                s, t = cx.attr_float(elem, 's'), cx.attr_float(elem, 't')
                x, y, hdg = road.geometry.evaluate(s)
                self.signals.append((kind, x - t * math.sin(hdg), y + t * math.cos(hdg)))
        # (incoming road, lane) -> [(connecting road, lane)] of every junction lane it feeds.
        self.feeds = defaultdict(list)
        for junction in self.root.findall('junction'):
            for connection in junction.findall('connection'):
                for link in connection.findall('laneLink'):
                    self.feeds[(connection.get('incomingRoad'), int(link.get('from')))].append(
                        (connection.get('connectingRoad'), int(link.get('to'))))
        ids = [int(v) for v in re.findall(r'\bid="(\d+)"', text)]
        self.next_id = max(ids, default=0) + 1

    def signal_near(self, kind, px, py):
        """Whether a signal of the type stands within the tie distance of an OpenDRIVE point."""
        return any(t == kind and math.hypot(x - px, y - py) * 100.0 < TIE_DISTANCE for t, x, y in self.signals)

    def road_beside(self, px, py, fallback):
        """(road, s, t) of the road an OpenDRIVE point stands beside, outside junctions when possible."""
        candidates = []
        for road in self.conv.roads.values():
            x0, x1, y0, y1 = self.bounds[road.id]
            if not (x0 <= px <= x1 and y0 <= py <= y1):
                continue
            s, t, interior = road.geometry.project(px, py)
            if interior:
                # Nearest first; a junction road only wins when clearly nearer.
                candidates.append((abs(t) + (3.0 if road.is_junction else 0.0), road, s, t))
        if not candidates:
            s, t, _ = fallback.geometry.project(px, py)
            return fallback, s, t
        _, road, s, t = min(candidates, key=lambda c: c[0])
        return road, s, t

    def lanes_under(self, px, py):
        """Every (road, s, t, lane id) of a driving lane under an OpenDRIVE point."""
        out = []
        for road in self.conv.roads.values():
            x0, x1, y0, y1 = self.bounds[road.id]
            if not (x0 <= px <= x1 and y0 <= py <= y1):
                continue
            s, t, interior = road.geometry.project(px, py)
            if not interior:
                continue
            lane = road.lane_at(s, t)
            if lane is not None and road.is_driving(int(lane.get('id'))):
                out.append((road, s, t, int(lane.get('id'))))
        return out


def signal_type(elem):
    """The signal type of a signal, or of an object CARLA reads as one (Speed_N, Stencil_STOP), else ''."""
    if elem.tag == 'signal':
        return elem.get('type') or ''
    name = (elem.get('name') or '').lower()
    return '274' if name.startswith('speed_') else '206' if 'stencil_stop' in name else ''


def signal_of(state, recipes):
    """(type, value) of the signal a sign state stands for, or None."""
    kinds = next((v for k, v in recipes['signal_types'].items() if fnmatch.fnmatchcase(state, k)), None)
    if not kinds or kinds[0] not in TYPES:
        return None
    if kinds[0] == '274':
        digits = re.findall(r'\d+', state)
        return ('274', int(digits[-1])) if digits else None
    return kinds[0], -1


def box_footprint(box):
    """OpenDRIVE points spread over a box component's footprint."""
    (cx_, cy), yaw = box['loc'][:2], math.radians(box['rot'][2])
    ex, ey = box['extent'][0], box['extent'][1]
    points = []
    for i in range(BOX_SAMPLES):
        for j in range(BOX_SAMPLES):
            u = ex * (2.0 * i / (BOX_SAMPLES - 1) - 1.0)
            v = ey * (2.0 * j / (BOX_SAMPLES - 1) - 1.0)
            points.append(ue_to_od(cx_ + u * math.cos(yaw) - v * math.sin(yaw),
                                   cy + u * math.sin(yaw) + v * math.cos(yaw)))
    return points


def stop_box(actor):
    """The box a vehicle stops or slows in: the one nearest the actor, which stands at it. A stop or yield
    also carries check boxes on the crossing lanes; CARLA builds those again from the junction's conflicts."""
    boxes = [c for c in actor['components'] if c['class'] == 'BoxComponent' and 'extent' in c]
    return min(boxes, key=lambda c: math.hypot(c['loc'][0] - actor['loc'][0], c['loc'][1] - actor['loc'][1]),
               default=None)


def governed_lanes(odr, actor):
    """(road, lanes) the actor's stop box covers, preferring roads outside junctions, or None."""
    hits = Counter()
    total = 0
    box = stop_box(actor)
    if box is not None:
        for px, py in box_footprint(box):
            total += 1
            for road, _, _, lane in odr.lanes_under(px, py):
                hits[(road.id, lane)] += 1
    if not hits:
        return None
    per_road = Counter()
    for (road_id, _), n in hits.items():
        per_road[road_id] += n
    road_id = max(per_road, key=lambda r: (not odr.conv.roads[r].is_junction, per_road[r]))
    lanes = sorted(lane for (r, lane), n in hits.items() if r == road_id and n >= MIN_SHARE * total / 2)
    return odr.conv.roads[road_id], lanes or sorted(lane for (r, lane) in hits if r == road_id)


def junction_lanes(odr, road, lanes, positive):
    """The junction lanes the given lanes feed at their downstream end, or [] when no junction follows."""
    link = road.links['end' if positive else 'start']
    if link is None or link[0] != 'junction':
        return []
    return [jl for lane in lanes for jl in odr.feeds.get((road.id, lane), [])]


def signal_xml(sid, kind, value, s, t, orientation, indent):
    """The XML of one signal, valid on no lane: its references carry the lanes."""
    unit = ' unit="km/h"' if kind == '274' else ''
    subtype = str(value) if kind == '274' else '-1'
    lines = [f'{indent}<signal name="{TYPES[kind]}" id="{sid}" s="{s:.6f}" t="{t:.6f}" zOffset="0.0" hOffset="0.0" '
             f'roll="0.0" pitch="0.0" orientation="{orientation}" dynamic="no" country="OpenDRIVE" type="{kind}" '
             f'subtype="{subtype}" value="{float(value):.1f}"{unit} text="" height="1.0" width="1.0">']
    lines.append(f'{indent}    <validity fromLane="0" toLane="0"/>')
    lines.append(f'{indent}</signal>')
    return '\n'.join(lines)


def reference_xml(sid, s, orientation, lanes, indent):
    """The XML of one signal reference valid on the given lanes."""
    validities = ''.join(f'{indent}    <validity fromLane="{lane}" toLane="{lane}"/>\n' for lane in lanes)
    return f'{indent}<signalReference id="{sid}" s="{s:.6f}" t="0.0" orientation="{orientation}">\n' \
        f'{validities}{indent}</signalReference>'


def insert_into_road(text, road_id, xml):
    """Puts XML in a road's <signals>, creating it where OpenDRIVE expects it, and returns the new text."""
    start = re.search(rf'<road\b[^>]*\bid="{re.escape(road_id)}"', text)
    end = text.index('</road>', start.start())
    body = text[start.start():end]
    close = body.rfind('</signals>')
    if close >= 0:
        at = start.start() + close
        return text[:at] + xml.lstrip() + '\n' + _indent_before(text, at) + text[at:]
    empty = re.search(r'<signals\s*/>', body)
    indent = _indent_before(text, end) + '    '
    block = f'<signals>\n{indent}{xml.lstrip()}\n{indent}</signals>'
    if empty:
        return text[:start.start() + empty.start()] + block + text[start.start() + empty.end():]
    surface = body.find('<surface')
    at = start.start() + surface if surface >= 0 else end
    return text[:at] + block + '\n' + _indent_before(text, at) + text[at:]


def _indent_before(text, at):
    """The whitespace that starts the line holding position at."""
    line = text[text.rfind('\n', 0, at) + 1:at]
    return line[:len(line) - len(line.lstrip())]


def main():
    """Finds the sign actors without a signal and writes the OpenDRIVE file with theirs added."""
    parser = argparse.ArgumentParser(description=__doc__.split('\n', maxsplit=1)[0])
    parser.add_argument('--dump', required=True, help='directory dump_level.py wrote for the level')
    parser.add_argument('--xodr', required=True, help='the level\'s OpenDRIVE file')
    parser.add_argument('--out', required=True, help='file to write; may be --xodr itself to replace it')
    parser.add_argument('--report', help='Markdown list of what was added and flagged')
    parser.add_argument('--manifest', help='JSON list of the signals added, for the converter')
    parser.add_argument('--types', default='stop,yield,speed',
                        help='comma-separated kinds of signal to add: stop, yield, speed (default all)')
    parser.add_argument('--recipes', default=RECIPES)
    parser.add_argument('--carla-root', default=os.environ.get('CARLA_UE58_ROOT', ''))
    args = parser.parse_args()
    # LHT_CONVERTER points at another copy of the OpenDRIVE converter, to test a changed one.
    converter = os.environ.get('LHT_CONVERTER')
    sys.path.insert(0, os.path.dirname(converter) if converter else os.path.join(args.carla_root, 'PythonAPI', 'util'))
    import convert_xodr_traffic_side as cx  # pylint: disable=import-outside-toplevel

    with open(args.recipes, encoding='utf-8') as f:
        recipes = json.load(f)
    with open(os.path.join(args.dump, 'level.json'), encoding='utf-8') as f:
        level = json.load(f)
    with open(args.xodr, encoding='utf-8') as f:
        text = f.read()
    odr = Map(cx, text)
    added, flags, manifest = [], [], []
    wanted = {{'stop': '206', 'yield': '205', 'speed': '274'}[t.strip()] for t in args.types.split(',') if t.strip()}
    for actor in sorted(level['actors'], key=lambda a: a['name']):
        kind_value = signal_of((actor.get('sign_state') or '').split(':')[0], recipes)
        if actor.get('kind') != 'sign' or kind_value is None:
            continue
        kind, value = kind_value
        if kind not in wanted:
            continue
        ax, ay = ue_to_od(actor['loc'][0], actor['loc'][1])
        if odr.signal_near(kind, ax, ay):
            continue
        label = actor['label']
        governed = governed_lanes(odr, actor)
        if governed is None:
            flags.append(f'{label}: its trigger box covers no driving lane; no signal added')
            continue
        road, lanes = governed
        directions = {cx.is_positive_direction(lane, road.rule) for lane in lanes}
        if len(directions) > 1:
            flags.append(f'{label}: its box covers lanes of both directions on road {road.id}; no signal added')
            continue
        positive = directions.pop()
        orientation = '+' if positive else '-'
        home, s, t = odr.road_beside(ax, ay, road)
        sid = str(odr.next_id)
        odr.next_id += 1
        indent = ' ' * 12
        text = insert_into_road(text, home.id, signal_xml(sid, kind, value, s, t, orientation, indent))
        feeds = junction_lanes(odr, road, lanes, positive) if kind != '274' else []
        if feeds:
            for conn_id, lane in feeds:
                conn = odr.conv.roads[conn_id]
                # Near the start of the junction lane, in its direction of travel.
                pos = cx.is_positive_direction(lane, conn.rule)
                ref_s = min(1.0, 0.5 * conn.length)
                text = insert_into_road(text, conn_id, reference_xml(
                    sid, ref_s if pos else conn.length - ref_s, '+' if pos else '-', [lane], indent))
            where = f'road {road.id} lanes {lanes}, referenced on {len(feeds)} junction lanes'
        else:
            box = stop_box(actor)
            box_s, _, _ = road.geometry.project(*ue_to_od(box['loc'][0], box['loc'][1]))
            # Strictly inside the road, where its lanes exist: a reference at an end finds no lane.
            box_s = min(max(box_s, 0.05), road.length - 0.05)
            present = [lane for lane in lanes if lane in road.lanes_at(box_s)]
            if not present:
                flags.append(f'{label}: lanes {lanes} of road {road.id} end before its box; signal {sid} governs '
                             'no lane')
            text = insert_into_road(text, road.id, reference_xml(sid, box_s, orientation, present, indent))
            where = f'road {road.id} lanes {present}'
        odr.signals.append((kind, ax, ay))
        added.append(f'{label}: signal {sid} ({TYPES[kind]}{f" {value}" if kind == "274" else ""}) on {where}')
        manifest.append({'id': sid, 'type': kind, 'value': value, 'actor': actor['name'], 'label': label})
    with open(args.out, 'w', encoding='utf-8') as f:
        f.write(text)
    if args.report:
        with open(args.report, 'w', encoding='utf-8') as f:
            f.write(f'# Signals added to {os.path.basename(args.xodr)}\n\n')
            f.write(''.join(f'- {line}\n' for line in added) or 'None.\n')
            f.write('\n## Flags\n\n' + (''.join(f'- {line}\n' for line in flags) or 'None.\n'))
    if args.manifest:
        with open(args.manifest, 'w', encoding='utf-8') as f:
            json.dump({'added': manifest}, f, indent=1)
    print(f'added {len(added)} signals, {len(flags)} flags; written {args.out}')


if __name__ == '__main__':
    main()
