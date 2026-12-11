#!/usr/bin/env python3
"""Lists a level's traffic signs and what of them the OpenDRIVE file already knows: the first step of moving signs
from the level into the OpenDRIVE file.

    python3 sign_inventory.py --dump DUMP_DIR --xodr MAP.xodr --out DIR [--boxes boxes.json]

DUMP_DIR is what editor/dump_level.py wrote for the level. --boxes is what regression/live_boxes.py read from a
server running the same level: the boxes the server actually uses, which for a hand-placed sign is only its first
blueprint box. Writes DIR/inventory.json and DIR/inventory.md.

Every actor deriving from TrafficSignBase is one of:
  sign            a sign with a visible mesh (stop, yield, speed limit, or another state)
  legacy_trigger  no mesh at all, only boxes the server checks (BP_Stop, BP_StopInvisible); speed signs whose
                  meshes are only hidden are signs
An actor tagged <anything>:<a sign's name or label> (the MUTCD overlay BP_Sign of the classic towns) is that
sign's overlay and is listed with it, not as a sign of its own.
  all_way_stop    a box wider than recipes stop_boxes.junction_box both ways: it spans the junction
and for each: the OpenDRIVE signal it is tied to (a signal, or a Speed_N / Stencil_STOP object CARLA reads as
one, within 5 m), its boxes with the driving lanes under each and their direction, the light it stands on, and the
plates (meshes labelled TrafficSigns) that hang on it. Plates near no sign or light, signals and objects near no
actor (the server spawns a sign of its own for those), and signs a mapping cannot express (a box over both
directions, a box over no driving lane) are listed apart.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import add_missing_signals as ams  # noqa: E402  pylint: disable=wrong-import-position
from semantic import label as semantic_label  # noqa: E402  pylint: disable=wrong-import-position

RECIPES = os.path.join(HERE, '..', 'references', 'recipes.json')
LIGHT_REACH = 250.0    # cm: a sign whose pole stands this near a light's mesh hangs on the light


def visible_meshes(actor):
    """The visible mesh components of an actor."""
    return [c for c in actor['components'] if c.get('mesh') and c.get('visible', True)]


def biggest_label(actor):
    """The semantic label of an actor's biggest visible mesh, or None."""
    meshes = [c for c in visible_meshes(actor) if c.get('box')]
    if not meshes:
        return None
    big = max(meshes, key=lambda c: sum(c['box'][i + 3] - c['box'][i] for i in range(3)))
    return semantic_label(big['mesh'])


def boxes_of(actor):
    """The box components of an actor that carry an extent, with the extent scaled to the world: the dump holds
    the unscaled one, and a turn-based stop's 32 cm box is scaled 35 times to span its junction."""
    out = []
    for c in actor['components']:
        if c['class'] != 'BoxComponent' or 'extent' not in c:
            continue
        scale = [abs(r * a) for r, a in zip(c.get('rel_scale') or [1.0, 1.0, 1.0], actor['scale'])]
        out.append(dict(c, extent=[e * k for e, k in zip(c['extent'], scale)]))
    return out


def lanes_of_box(odr, cx, box):
    """[{road, junction, lane, positive, share}] of the driving lanes under a box, most covered first."""
    hits = Counter()
    points = ams.box_footprint(box)
    for px, py in points:
        for road, _, _, lane in odr.lanes_under(px, py):
            hits[(road.id, lane)] += 1
    out = []
    for (road_id, lane), n in hits.most_common():
        road = odr.conv.roads[road_id]
        out.append({'road': road_id, 'junction': bool(road.is_junction), 'lane': lane,
                    'positive': cx.is_positive_direction(lane, road.rule), 'share': round(n / len(points), 2)})
    return out


def signal_near(odr_elements, kind, x, y, reach=ams.TIE_DISTANCE):
    """The nearest OpenDRIVE element of the type within reach of a UE point, as (distance cm, element), or None."""
    best = (reach, None)
    for e in odr_elements:
        if kind is not None and e['type'] != kind:
            continue
        d = math.hypot(e['x'] - x, e['y'] - y)
        if d < best[0]:
            best = (d, e)
    return best if best[1] is not None else None


def xodr_elements(odr, cx):
    """Every signal, and every object CARLA reads as a signal, in UE coordinates."""
    out = []
    for road in odr.conv.roads.values():
        for elem in list(road.elem.iter('signal')) + list(road.elem.iter('object')):
            kind = ams.signal_type(elem)
            if elem.get('s') is None or not kind:
                continue
            s, t = cx.attr_float(elem, 's'), cx.attr_float(elem, 't')
            x, y, hdg = road.geometry.evaluate(s)
            ox, oy = x - t * math.sin(hdg), y + t * math.cos(hdg)
            out.append({'key': f"{elem.tag}:{elem.get('id')}", 'tag': elem.tag, 'id': elem.get('id'),
                        'name': elem.get('name') or '', 'type': kind, 'road': road.id,
                        'junction': bool(road.is_junction), 'x': ox * 100.0, 'y': -oy * 100.0})
    return out


def live_index(path):
    """The actors of a live_boxes.py file, or [] without one."""
    if not path:
        return []
    with open(path, encoding='utf-8') as f:
        return json.load(f)['actors']


def live_match(live, x, y):
    """The live actor nearest a UE point, within 1 m, or None (the live file is in metres)."""
    best = (100.0, None)
    for a in live:
        d = math.hypot(a['loc'][0] * 100.0 - x, a['loc'][1] * 100.0 - y)
        if d < best[0]:
            best = (d, a)
    return best[1]


def build(level, odr, cx, recipes, live=()):  # pylint: disable=too-many-locals,too-many-branches,too-many-statements
    """Classifies every sign actor of a dumped level against an OpenDRIVE Map; returns the inventory."""
    elements = xodr_elements(odr, cx)
    junction_box = recipes['stop_boxes']['junction_box']

    actors = level['actors']
    lights = [a for a in actors if a.get('kind') == 'light']
    signs = [a for a in actors if a.get('kind') == 'sign']
    plates = [a for a in actors if a.get('kind') is None and biggest_label(a) == 'TrafficSigns']

    # An actor tagged <anything>:<name or label of a sign>, as the MUTCD overlays of the classic towns
    # (MUTCDOverlayOf:SpeedLimiter30_97), is drawn for that sign: it goes where the sign goes.
    by_id = {}
    for a in signs:
        by_id[a['name']] = by_id[a['label']] = a['name']
    overlay_of = {}
    for a in signs + plates:
        host = next((by_id[t.split(':', 1)[1]] for t in a.get('tags', [])
                     if ':' in t and by_id.get(t.split(':', 1)[1], a['name']) != a['name']), None)
        if host is not None:
            overlay_of[a['name']] = host
    overlays, overlay_names = {}, {}
    for a in signs + plates:
        if a['name'] in overlay_of:
            overlays.setdefault(overlay_of[a['name']], []).append(a['label'])
            overlay_names.setdefault(overlay_of[a['name']], []).append(a['name'])
    signs = [a for a in signs if a['name'] not in overlay_of]
    plates = [a for a in plates if a['name'] not in overlay_of]

    entries = []
    for a in sorted(signs, key=lambda a: a['label']):
        x, y = a['loc'][0], a['loc'][1]
        state = (a.get('sign_state') or '').split(':')[0]
        boxes = boxes_of(a)
        # A sign with no mesh at all is a legacy stop trigger; speed signs hide theirs in the editor.
        has_mesh = any(c.get('mesh') for c in a['components'])
        # BP_Stop and BP_TurnBasedStop stop vehicles from their Blueprint graph and report no state.
        if not has_mesh and state in ('', 'NULL') and boxes:
            state = 'STOP_SIGN'
        kind_value = ams.signal_of(state, recipes)
        kind = kind_value[0] if kind_value else None
        # A stop whose stop box (the one at the actor; a second one can watch a roundabout) is wider than a
        # junction both ways, in world bounds as the planner measures it, spans the junction: an all-way stop.
        stop = ams.stop_box(a)
        wide = kind in ('206', '205') and stop is not None and stop.get('box') and \
            min(stop['box'][3] - stop['box'][0], stop['box'][4] - stop['box'][1]) > junction_box
        cls = 'all_way_stop' if wide else 'sign' if has_mesh else 'legacy_trigger'
        tied = signal_near(elements, kind, x, y) if kind else None
        light = (LIGHT_REACH, None)
        for lt in lights:
            d = min((math.hypot(c['loc'][0] - x, c['loc'][1] - y) for c in visible_meshes(lt) if 'loc' in c),
                    default=math.inf)
            if d < light[0]:
                light = (d, lt['label'])
        box_entries = []
        for b in boxes:
            lanes = lanes_of_box(odr, cx, b)
            box_entries.append({
                'name': b['name'], 'loc': [round(v, 1) for v in b['loc']], 'yaw': round(b['rot'][2], 1),
                'extent': [round(v, 1) for v in b['extent']],
                'distance': round(math.hypot(b['loc'][0] - x, b['loc'][1] - y) / 100.0, 2),
                'lanes': lanes})
        flags = []
        if not boxes:
            flags.append('no box')
        elif not any(be['lanes'] for be in box_entries):
            flags.append('no box over a driving lane')
        if stop is not None:
            first = next(be for be in box_entries if be['name'] == stop['name'])
            dirs = {(ln['road'], ln['positive']) for ln in first['lanes'] if ln['share'] >= ams.MIN_SHARE}
            if len({p for _, p in dirs}) > 1 and len({r for r, _ in dirs}) == 1:
                flags.append('stop box over both directions of one road')
        if kind is None:
            flags.append(f'state {state or "none"} maps to no signal type')
        match = live_match(live, x, y)
        entries.append({
            'name': a['name'], 'label': a['label'], 'class': a['class'].rsplit('/', 1)[-1].split('.')[0],
            'level': a['level'].rsplit('/', 1)[-1], 'role': cls, 'state': state,
            'signal_type': kind, 'value': kind_value[1] if kind_value else None,
            'loc': [round(v, 1) for v in a['loc']], 'yaw': round(a['rot'][2], 1),
            'tied': None if tied is None else {'key': tied[1]['key'], 'name': tied[1]['name'],
                                               'distance': round(tied[0] / 100.0, 2)},
            'on_light': None if light[1] is None else {'label': light[1],
                                                       'distance': round(light[0] / 100.0, 2)},
            'hidden': has_mesh and not visible_meshes(a), 'overlays': overlays.get(a['name'], []),
            'overlay_names': overlay_names.get(a['name'], []),
            'boxes': box_entries, 'plates': [], 'plate_names': [], 'flags': flags,
            'live': None if match is None else {'signal': match['signal'], 'type': match['type'],
                                                'triggers': len(match['triggers']),
                                                'checks': len(match['checks'] or [])}})

    # Plates hang on the nearest sign or light whose mesh stands within plates.host_distance.
    reach = recipes['plates']['host_distance']
    hosts = list(zip(entries, sorted(signs, key=lambda a: a['label']))) + [(None, lt) for lt in lights]
    loose = []
    for p in sorted(plates, key=lambda a: a['label']):
        best = (reach, None, None)
        for e, h in hosts:
            for c in h['components']:
                if not c.get('mesh') or 'loc' not in c:
                    continue
                d = math.hypot(c['loc'][0] - p['loc'][0], c['loc'][1] - p['loc'][1])
                if d < best[0]:
                    best = (d, e, h)
        if best[2] is None:
            loose.append({'name': p['name'], 'label': p['label'], 'loc': [round(v, 1) for v in p['loc']]})
        elif best[1] is not None:
            best[1]['plates'].append(p['label'])
            best[1]['plate_names'].append(p['name'])

    tied_keys = {e['tied']['key'] for e in entries if e['tied']}
    orphans = [{k: el[k] for k in ('key', 'name', 'type', 'road', 'junction')}
               for el in elements if el['type'] in ('206', '205', '274') and el['key'] not in tied_keys
               and not el['name'].startswith('Stencil')]
    xodr_counts = Counter(f"{el['tag']} {el['type']}" + (' Speed_N' if el['name'].lower().startswith('speed_')
                                                         else ' Stencil_STOP' if 'stencil_stop' in el['name'].lower()
                                                         else '') for el in elements)

    return {'level': level['level'],
              'counts': {'signs': dict(Counter(f"{e['role']} {e['signal_type'] or e['state']}" for e in entries)),
                         'tied': sum(1 for e in entries if e['tied']),
                         'on_light': sum(1 for e in entries if e['on_light']),
                         'flagged': sum(1 for e in entries if e['flags']),
                         'overlays': sum(len(e['overlays']) for e in entries),
                         'plates_on_signs': sum(len(e['plates']) for e in entries),
                         'loose_plates': len(loose), 'orphan_signals': len(orphans),
                         'xodr': dict(sorted(xodr_counts.items()))},
              'signs': entries, 'loose_plates': loose, 'orphan_signals': orphans}


def load_converter(carla_root):
    """Imports convert_xodr_traffic_side from a CARLA checkout."""
    sys.path.insert(0, os.path.join(carla_root, 'PythonAPI', 'util'))
    import convert_xodr_traffic_side as cx  # pylint: disable=import-outside-toplevel
    return cx


def main():
    """Classifies every sign actor and writes the inventory."""
    parser = argparse.ArgumentParser(description=__doc__.split('\n', maxsplit=1)[0])
    parser.add_argument('--dump', required=True)
    parser.add_argument('--xodr', required=True)
    parser.add_argument('--out', required=True)
    parser.add_argument('--boxes', help='live_boxes.py output for the same level')
    parser.add_argument('--recipes', default=RECIPES)
    parser.add_argument('--carla-root', default=os.environ.get('CARLA_UE58_ROOT', ''))
    args = parser.parse_args()
    cx = load_converter(args.carla_root)
    with open(args.recipes, encoding='utf-8') as f:
        recipes = json.load(f)
    with open(os.path.join(args.dump, 'level.json'), encoding='utf-8') as f:
        level = json.load(f)
    with open(args.xodr, encoding='utf-8') as f:
        odr = ams.Map(cx, f.read())
    result = build(level, odr, cx, recipes, live_index(args.boxes))
    result['xodr'] = os.path.abspath(args.xodr)
    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, 'inventory.json'), 'w', encoding='utf-8') as f:
        json.dump(result, f, indent=1)
    write_markdown(os.path.join(args.out, 'inventory.md'), result)
    print(json.dumps(result['counts']))


def write_markdown(path, r):
    """The inventory as tables for a person."""
    lines = [f"# Sign inventory of {r['level']}", '', f"OpenDRIVE: `{r.get('xodr', '?')}`", '', '## Counts', '']
    for k, v in r['counts'].items():
        lines.append(f'- {k}: {v}')
    lines += ['', '## Sign actors', '',
              '| Label | Class | Role | Signal | Tied to | On light | Boxes (lanes) | Overlays, plates | Live '
              '| Flags |',
              '| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |']
    for e in r['signs']:
        sig = f"{e['signal_type']}{' ' + str(e['value']) if e['signal_type'] == '274' else ''}" \
            if e['signal_type'] else e['state']
        tied = f"{e['tied']['key']} {e['tied']['name']} ({e['tied']['distance']} m)" if e['tied'] else '—'
        light = f"{e['on_light']['label']} ({e['on_light']['distance']} m)" if e['on_light'] else '—'
        boxes = '; '.join(
            f"{b['distance']} m: " + (', '.join(f"r{ln['road']}{'j' if ln['junction'] else ''}/{ln['lane']}"
                                                for ln in b['lanes'] if ln['share'] >= 0.15) or 'no lane')
            for b in e['boxes']) or '—'
        live = f"sig {e['live']['signal'] or '—'}, {e['live']['triggers']}+{e['live']['checks']}" \
            if e['live'] else '—'
        role = e['role'] + (' (hidden mesh)' if e['hidden'] else '')
        dressing = ', '.join(e['overlays'] + e['plates']) or '—'
        lines.append(f"| {e['label']} | {e['class']} | {role} | {sig} | {tied} | {light} | {boxes} | "
                     f"{dressing} | {live} | {'; '.join(e['flags'])} |")
    lines += ['', '## OpenDRIVE signals with no sign actor', '',
              'The server spawns a sign of its own for each of these.', '']
    lines += [f"- {o['key']} {o['name']} type {o['type']} on road {o['road']}{' (junction)' if o['junction'] else ''}"
              for o in r['orphan_signals']] or ['None.']
    lines += ['', '## Plates near no sign or light', '']
    lines += [f"- {p['label']} at {p['loc'][:2]}" for p in r['loose_plates']] or ['None.']
    with open(path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')


if __name__ == '__main__':
    main()
