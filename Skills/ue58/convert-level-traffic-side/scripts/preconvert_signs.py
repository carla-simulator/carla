#!/usr/bin/env python3
"""Moves a level's stop, yield and speed-limit signs into its OpenDRIVE file, so the server spawns them and builds
their boxes from the file, in either traffic rule.

    python3 preconvert_signs.py --dump DUMP_DIR --xodr MAP.xodr --out DIR

DUMP_DIR is what editor/dump_level.py wrote for the level. Writes DIR/signs.xodr (the OpenDRIVE file with the
signs in it), DIR/deletions.json (the actors to delete from the level, with the sign each one became),
DIR/inventory.json (sign_inventory.py's view of the level) and DIR/report.md. With --target-level, also
DIR/plan.json: an editor/apply_plan.py plan that copies the level to that package and only deletes the actors,
for a copy of the level in the same traffic rule whose signs come from signs.xodr (signs_level.sh).

Each sign actor sign_inventory.py classifies (sign, legacy_trigger, all_way_stop) with a stop, yield or speed-limit
state becomes, unless a <signal> of its type already stands within 5 m of it:
  a <signal>          on the road its box covers, at the actor's s, on the kerb side of the lanes it governs and
                      facing them, valid on no lane.
  <signalReference>s  that make the server build the actor's box again. The server puts a stop box 3 m and a
                      speed box 0.35 lane widths before the reference, against the direction of travel, so the
                      reference stands that far past the box centre. A stop or yield whose box is within
                      JUNCTION_REACH of a junction ahead is referenced on the junction lanes its lanes feed
                      instead, as the CARLA maps do: the server then also builds its check boxes.
  an all-way stop     (a box that spans a junction) one signal per junction, referenced on every junction lane.
                      The turn-based Blueprint logic is lost: vehicles stop, then go.
Speed limits keep the limit vehicles get today. The server gives a vehicle the map's limit where there is one (the
road's <speed>, lowered by the 274 signals passed on the road) and the last speed box crossed elsewhere; a junction
road without <speed> keeps the limit of the road the vehicle came from. So:
  a speed sign tied to a Speed_N object keeps the object (CARLA reads it as a 274 signal in mph, valid on its side
                      of the road, and spawns its sign) and only the actor is deleted;
  any other speed sign gets references only where its box decides the limit today: roads without <speed>, and
                      junction roads entered from them. Elsewhere its signal is written with no reference: the
                      sign shows and, as today, changes no limit.
Each such actor, its overlays (MUTCD BP_Sign) and the plates hanging on it are listed for deletion. A sign tied to
a <signal> already is deleted and the signal kept: the server spawns it from the file. Signs of no signal type
(information signs) and signs whose box covers no driving lane stay in the level and are not listed.
The report gives, for each reference, how far the box the server will build stands from the hand-placed one.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import add_missing_signals as ams  # noqa: E402  pylint: disable=wrong-import-position
import sign_inventory as inv  # noqa: E402  pylint: disable=wrong-import-position

STOP_STEP = 3.0          # m: StopSignComponent's BoxLength + AdditionalDistance
SPEED_STEP = 0.35        # lane widths: SpeedLimitComponent's half box
JUNCTION_REACH = 15.0    # m: a stop box this near the junction ahead is the junction's stop line
KERB_CLEARANCE = 0.5     # m past the carriageway edge, for a sign that stood off its side of the road
END_MARGIN = 0.05        # m: a reference at a road's very end finds no lane
SAME_SPOT = 6.0          # m: same-type signals closer than the server's 5 m share one sign actor
INDENT = ' ' * 12


def lane_centre_t(road, s, lane):
    """The t of a lane's centre line at s."""
    left, right = road.lane_boundaries(s)
    edges = left if lane > 0 else right
    k = min(abs(lane), len(edges) - 1)
    return 0.5 * (edges[k - 1] + edges[k])


def point_at(road, s, t):
    """OpenDRIVE (x, y) of (s, t) on a road."""
    x, y, hdg = road.geometry.evaluate(s)
    return x - t * math.sin(hdg), y + t * math.cos(hdg)


def lane_width(road, s, lane):
    """A lane's width at s, or 3.5 m when the lane is not there."""
    left, right = road.lane_boundaries(s)
    edges = left if lane > 0 else right
    k = abs(lane)
    return abs(edges[k] - edges[k - 1]) if k < len(edges) else 3.5


def outside_box(box, px, py):
    """Metres an OpenDRIVE point lies outside a box entry's footprint (UE centimetres), 0 inside."""
    bx, by = ams.ue_to_od(box['loc'][0], box['loc'][1])
    # UE y points down: the box's yaw turns the other way in OpenDRIVE.
    yaw = -math.radians(box['yaw'])
    dx, dy = px - bx, py - by
    u = dx * math.cos(yaw) + dy * math.sin(yaw)
    v = -dx * math.sin(yaw) + dy * math.cos(yaw)
    ex, ey = box['extent'][0] / 100.0, box['extent'][1] / 100.0
    return math.hypot(max(abs(u) - ex, 0.0), max(abs(v) - ey, 0.0))


def clamp_s(road, s):
    """s strictly inside the road."""
    return min(max(s, END_MARGIN), road.length - END_MARGIN)


def signal_place(road, actor_xy, lanes):
    """(s, t) for a signal governing lanes of a road: at the actor's s, where the actor stands if that is on the
    lanes' side of the road and off their driving lanes, else just past the kerb of that side."""
    s, t, _ = road.geometry.project(*actor_xy)
    s = clamp_s(road, s)
    side = 1 if lanes[0] > 0 else -1
    left, right = road.lane_boundaries(s)
    edges = left if side > 0 else right
    offset = edges[0]
    band = road.driving_band(s, side)
    last = band[1] if band else min(max(abs(lane) for lane in lanes), len(edges) - 1)
    kerb = edges[min(road.carriageway_edge(s, side, last), len(edges) - 1)]
    if (t - offset) * side > abs(edges[min(last, len(edges) - 1)] - offset):
        return s, t
    return s, kerb + side * KERB_CLEARANCE


class Preconverter:  # pylint: disable=too-many-instance-attributes
    """Writes the signs of one level into its OpenDRIVE text."""

    def __init__(self, cx, text):
        self.cx = cx
        self.text = text
        self.odr = ams.Map(cx, text)
        # junction id -> every (connecting road, lane) inside it
        self.junction_lanes = defaultdict(set)
        # junction id -> every (incoming road, lane) entering it
        self.junction_entries = defaultdict(set)
        for junction in self.odr.root.findall('junction'):
            for connection in junction.findall('connection'):
                for link in connection.findall('laneLink'):
                    self.junction_lanes[junction.get('id')].add((connection.get('connectingRoad'),
                                                                 int(link.get('to'))))
                    self.junction_entries[junction.get('id')].add((connection.get('incomingRoad'),
                                                                   int(link.get('from'))))
        self.signal_elems = {}
        for road in self.odr.conv.roads.values():
            for elem in road.elem.iter('signal'):
                self.signal_elems[elem.get('id')] = (road, elem)
        # (type, value, x, y, id) of each stop, yield or speed signal, existing or added
        self.placed = []
        for sid, (road, elem) in self.signal_elems.items():
            if elem.get('type') in ('206', '205', '274'):
                x, y = point_at(road, float(elem.get('s')), float(elem.get('t')))
                value = elem.get('value')
                self.placed.append((elem.get('type'), int(float(value)) if value else -1, x, y, sid))
        for road in self.odr.conv.roads.values():
            for elem in road.elem.iter('object'):
                name = elem.get('name', '')
                if name[:6] in ('Speed_', 'speed_') and name[6:].isdigit():
                    x, y = point_at(road, float(elem.get('s')), float(elem.get('t')))
                    self.placed.append(('274', int(name[6:]), x, y, elem.get('id')))

    def nearest_entry(self, junction_id, xy):
        """(road, lanes, positive) of the approach of a junction nearest an OpenDRIVE point."""
        by_road = defaultdict(list)
        for road_id, lane in self.junction_entries[junction_id]:
            by_road[road_id].append(lane)
        best = (math.inf, None)
        for road_id in by_road:
            road = self.odr.conv.roads[road_id]
            s, _, _ = road.geometry.project(*xy)
            x, y = point_at(road, clamp_s(road, s), 0.0)
            d = math.hypot(x - xy[0], y - xy[1])
            if d < best[0]:
                best = (d, road)
        road = best[1]
        lanes = sorted(by_road[road.id])
        return road, lanes, self.cx.is_positive_direction(lanes[0], road.rule)

    def new_id(self):
        """A free element id."""
        sid = str(self.odr.next_id)
        self.odr.next_id += 1
        return sid

    def add_signal(self, kind, value, road, s, t, positive):  # pylint: disable=too-many-arguments,too-many-positional-arguments
        """Writes a signal valid on no lane; returns its id and whether an existing one was reused.

        The server gives a signal the sign actor of its type standing within 5 m, so a second
        signal of the same type and value next to the first gets no actor and no boxes of its
        own. Such a signal is not written: its references go on the first one.
        """
        x, y = point_at(road, s, t)
        for other_kind, other_value, ox, oy, other in self.placed:
            if other_kind == kind and (kind != '274' or other_value == value) and \
                    math.hypot(x - ox, y - oy) < SAME_SPOT:
                return other, True
        sid = self.new_id()
        self.text = ams.insert_into_road(self.text, road.id, ams.signal_xml(
            sid, kind, value, s, t, '+' if positive else '-', INDENT))
        self.placed.append((kind, value, x, y, sid))
        return sid, False

    def add_reference(self, sid, road, s, lanes, positive):
        """Writes a reference to a signal valid on lanes of a road."""
        self.text = ams.insert_into_road(self.text, road.id, ams.reference_xml(
            sid, s, '+' if positive else '-', lanes, INDENT))

    def junction_feed_refs(self, sid, road, lanes, positive):
        """References on the junction lanes the lanes feed; returns [(road, lane, s)] of each."""
        out = []
        for conn_id, lane in ams.junction_lanes(self.odr, road, lanes, positive):
            conn = self.odr.conv.roads[conn_id]
            pos = self.cx.is_positive_direction(lane, conn.rule)
            ref_s = min(1.0, 0.5 * conn.length)
            ref_s = ref_s if pos else conn.length - ref_s
            self.add_reference(sid, conn, ref_s, [lane], pos)
            out.append((conn, lane, ref_s))
        return out

    def junction_ahead(self, road, s, positive):
        """Metres to the road's downstream end when a junction lies there, else None."""
        link = road.links['end' if positive else 'start']
        if link is None or link[0] != 'junction':
            return None
        return road.length - s if positive else s

    def effect_refs(self, sid, kind, box, groups):  # pylint: disable=too-many-locals
        """References that rebuild one effect box; returns [{road, lanes, s, error}] of each."""
        bx, by = ams.ue_to_od(box['loc'][0], box['loc'][1])
        spans = self.box_spans(box)
        out = []
        for (road_id, positive), lanes in sorted(groups.items()):
            road = self.odr.conv.roads[road_id]
            if kind == '274' and self.map_governs(road):
                out.append({'where': f'road {road.id}', 'road': road.id, 'lanes': lanes, 's': None,
                            'error': None, 'skipped': 'the road speed governs, as today'})
                continue
            s_box, _, _ = road.geometry.project(bx, by)
            span = spans.get((road_id, positive))
            if kind == '274' and span:
                # A speed limit holds from where a vehicle enters the box: its upstream end.
                s_box = span[0] if positive else span[1]
            s_box = clamp_s(road, s_box)
            ahead = self.junction_ahead(road, s_box, positive)
            if kind in ('206', '205') and ahead is not None and ahead <= JUNCTION_REACH:
                feeds = self.junction_feed_refs(sid, road, lanes, positive)
                if feeds:
                    # The server puts the box on the incoming lane's end, stepped back.
                    end_s = road.length if positive else 0.0
                    pred_s = clamp_s(road, end_s - STOP_STEP if positive else end_s + STOP_STEP)
                    out.append(self.describe(road, lanes, pred_s, box, f'{len(feeds)} junction lanes'))
                    continue
            step = STOP_STEP if kind in ('206', '205') else SPEED_STEP * lane_width(road, s_box, lanes[0])
            if kind == '274' and span:
                # Put the server's box just inside the hand-placed one.
                s_box = clamp_s(road, s_box + step if positive else s_box - step)
            ref_s = clamp_s(road, s_box + step if positive else s_box - step)
            present = [lane for lane in lanes if lane in road.lanes_at(ref_s)]
            if len(present) < len(lanes):
                # The lanes end between the box and the reference: put it at the box.
                ref_s, step = s_box, 0.0
                present = [lane for lane in lanes if lane in road.lanes_at(ref_s)]
            if not present:
                continue
            self.add_reference(sid, road, ref_s, present, positive)
            pred_s = clamp_s(road, ref_s - step if positive else ref_s + step)
            out.append(self.describe(road, present, pred_s, box, f'road {road.id}'))
        return out

    def has_own_speed(self, road):
        """Whether a road or one of its lanes carries a <speed>."""
        return any(float(e.get('max', '0') or 0) > 0 for e in road.elem.iter('speed'))

    def map_governs(self, road):
        """Whether the map gives vehicles on a road a limit of its own, so a speed box there does nothing.

        The server prefers the road's <speed> (lowered by the 274 signals passed on it) to the last speed box
        crossed; a junction road without one keeps the limit of the road the vehicle came from.
        """
        if self.has_own_speed(road):
            return True
        if road.elem.get('junction', '-1') == '-1':
            return False
        return any(link is not None and link[0] == 'road' and link[1] in self.odr.conv.roads and
                   self.has_own_speed(self.odr.conv.roads[link[1]]) for link in road.links.values())

    def box_spans(self, box):
        """{(road, positive): (min s, max s)} of a box's footprint over each road's driving lanes."""
        spans = {}
        for px, py in ams.box_footprint({'loc': box['loc'], 'rot': [0.0, 0.0, box['yaw']],
                                         'extent': box['extent']}):
            for road, s, _, lane in self.odr.lanes_under(px, py):
                key = (road.id, self.cx.is_positive_direction(lane, road.rule))
                lo, hi = spans.get(key, (s, s))
                spans[key] = (min(lo, s), max(hi, s))
        return spans

    @staticmethod
    def describe(road, lanes, pred_s, box, where):
        """One reference's record, with how far the box the server builds lands outside the hand-placed box."""
        errors = [outside_box(box, *point_at(road, pred_s, lane_centre_t(road, pred_s, lane))) for lane in lanes]
        return {'where': where, 'road': road.id, 'lanes': lanes, 's': round(pred_s, 2),
                'error': round(min(errors), 2) if errors else None}

    def lane_groups(self, box_entry):
        """{(road, positive): [lanes]} under a box, outside junctions when it covers any lane there."""
        lanes = [ln for ln in box_entry['lanes'] if ln['share'] >= ams.MIN_SHARE / 2]
        outside = [ln for ln in lanes if not ln['junction']]
        groups, shares = defaultdict(list), defaultdict(float)
        for ln in outside or lanes:
            groups[(ln['road'], ln['positive'])].append(ln['lane'])
            shares[(ln['road'], ln['positive'])] += ln['share']
        # A box that spills over the centre line onto the other direction does not govern it
        # (the server would build a stop on a lane leaving the junction); one that truly spans
        # both directions covers them about equally.
        top = max(shares.values(), default=0.0)
        for key, share in shares.items():
            if share < ams.MIN_SHARE and share < 0.5 * top:
                del groups[key]
        # Most covered road first, so the signal stands on it.
        return dict(sorted(((k, sorted(v)) for k, v in groups.items()), key=lambda kv: -len(kv[1])))


def preconvert(level, text, cx, recipes):  # pylint: disable=too-many-locals,too-many-branches,too-many-statements
    """Returns (OpenDRIVE text with the signs in it, deletions, report lines, inventory)."""
    pre = Preconverter(cx, text)
    inventory = inv.build(level, pre.odr, cx, recipes)
    deletions, kept, lines = [], [], []
    all_way = defaultdict(list)

    for entry in inventory['signs']:
        kind = entry['signal_type']
        label = entry['label']
        if kind not in ('206', '205', '274'):
            kept.append(f'{label}: state {entry["state"] or "none"}, no signal type; stays in the level')
            continue
        if not entry['boxes'] or not any(b['lanes'] for b in entry['boxes']):
            kept.append(f'{label}: its box covers no driving lane; stays in the level')
            continue
        doomed = [entry['name']] + entry['overlay_names'] + entry['plate_names']
        tied = entry['tied']
        if tied and tied['key'].startswith('signal:'):
            deletions.append({'actors': doomed, 'label': label, 'signal': tied['key'].split(':')[1],
                              'action': 'kept its signal'})
            continue
        if tied and tied['key'].startswith('object:') and kind == '274':
            # The server reads a Speed_N object as a 274 signal in mph, valid on its side of the road, and
            # spawns its sign: that is the limit vehicles get today, so the object stays as it is.
            deletions.append({'actors': doomed, 'label': label, 'signal': tied['key'].split(':')[1],
                              'action': 'kept its object'})
            continue
        if entry['role'] == 'all_way_stop':
            stop = min(entry['boxes'], key=lambda b: b['distance'])
            junctions = {pre.odr.conv.roads[ln['road']].elem.get('junction') for ln in stop['lanes']
                         if ln['junction']}
            if len(junctions) == 1:
                all_way[junctions.pop()].append((entry, doomed))
                continue
            entry['flags'].append(f'all-way stop over {len(junctions)} junctions, made a plain stop')
        # The box a vehicle stops or slows in is the one at the actor.
        stop = min(entry['boxes'], key=lambda b: b['distance'])
        groups = pre.lane_groups(stop)
        if not groups:
            kept.append(f'{label}: its box covers too little of any lane; stays in the level')
            continue
        (road_id, positive), lanes = next(iter(groups.items()))
        road = pre.odr.conv.roads[road_id]
        actor_xy = ams.ue_to_od(entry['loc'][0], entry['loc'][1])
        s, t = signal_place(road, actor_xy, lanes)
        value = entry['value'] if kind == '274' else -1
        sid, merged = pre.add_signal(kind, value, road, s, t, positive)
        if merged:
            entry['flags'].append(f'shares signal {sid}, which stands within {SAME_SPOT:g} m')
        refs = pre.effect_refs(sid, kind, stop, groups)
        if len({p for _, p in groups}) > 1:
            entry['flags'].append('box over both directions: referenced in each')
        deletions.append({'actors': doomed, 'label': label, 'signal': sid, 'type': kind,
                          'value': entry['value'] if kind == '274' else None,
                          'action': 'merged' if merged else 'added', 'role': entry['role'],
                          'road': road.id, 's': round(s, 2), 't': round(t, 2), 'references': refs,
                          'flags': entry['flags'],
                          'replaced_object': tied['key'] if tied and tied['key'].startswith('object:') else None})

    for junction_id, members in sorted(all_way.items()):
        entry = members[0][0]
        lanes = sorted(pre.junction_lanes.get(junction_id, ()), key=lambda rl: (int(rl[0]), rl[1]))
        stop = min(entry['boxes'], key=lambda b: b['distance'])
        actor_xy = ams.ue_to_od(entry['loc'][0], entry['loc'][1])
        road, glanes, positive = pre.nearest_entry(junction_id, actor_xy)
        s, t = signal_place(road, actor_xy, glanes)
        sid, merged = pre.add_signal('206', -1, road, s, t, positive)
        for conn_id, lane in lanes:
            conn = pre.odr.conv.roads[conn_id]
            pos = cx.is_positive_direction(lane, conn.rule)
            ref_s = min(1.0, 0.5 * conn.length)
            pre.add_reference(sid, conn, ref_s if pos else conn.length - ref_s, [lane], pos)
        deletions.append({'actors': [n for _, doomed in members for n in doomed],
                          'label': ', '.join(e['label'] for e, _ in members), 'signal': sid, 'type': '206',
                          'action': 'merged' if merged else 'added', 'role': 'all_way_stop', 'road': road.id,
                          's': round(s, 2), 't': round(t, 2),
                          'references': [{'where': f'junction {junction_id}', 'lanes': len(lanes)}],
                          'flags': ['turn-based logic lost: a plain stop on every approach'] +
                                   ([f'shares signal {sid}, which stands within {SAME_SPOT:g} m'] if merged else [])})

    lines += report_lines(inventory, deletions, kept)
    return pre.text, deletions, lines, inventory


def report_lines(inventory, deletions, kept):
    """The report as Markdown lines."""
    added = [d for d in deletions if d['action'] in ('added', 'merged')]
    errors = [r['error'] for d in added for r in d['references'] if r.get('error') is not None]
    lines = [f"# Signs moved into the OpenDRIVE file of {inventory['level']}", '',
             f'- signals added: {sum(1 for d in added if d["action"] == "added")}; signs sharing a '
             f'signal on their post: {sum(1 for d in added if d["action"] == "merged")}; signs deleted '
             f'that keep their signal or Speed_N object: {len(deletions) - len(added)}',
             f'- actors to delete: {sum(len(d["actors"]) for d in deletions)}',
             f'- speed signs kept on their Speed_N object: '
             f'{sum(1 for d in deletions if d["action"] == "kept its object")}',
             f'- speed references left out because the road speed governs there (as today): '
             f'{sum(1 for d in added for r in d["references"] if r.get("skipped"))}',
             f'- signs left in the level: {len(kept)}',
             '- box placement error (m the server box centre lies outside the hand-placed box, per reference): '
             + (f'median {sorted(errors)[len(errors) // 2]:.2f}, worst {max(errors):.2f}, '
                f'over 2 m: {sum(1 for e in errors if e > 2.0)} of {len(errors)}' if errors else 'none'),
             '', '## Signals', '', '| Sign | Signal | Type | Road, s, t | References (error m) | Flags |',
             '| --- | --- | --- | --- | --- | --- |']
    for d in deletions:
        kind = d.get('type', '')
        if d.get('value'):
            kind += f" {d['value']}"
        refs = '; '.join(f"{r['where']} lanes {r['lanes']}" + (f" ({r['error']})" if r.get('error') is not None
                                                                else '') for r in d.get('references', []))
        where = f"{d['road']}, {d['s']}, {d['t']}" if 'road' in d else d['action']
        lines.append(f"| {d['label']} | {d['signal']} | {kind} | {where} | {refs or '—'} | "
                     f"{'; '.join(d.get('flags', []))} |")
    lines += ['', '## Left in the level', ''] + ([f'- {k}' for k in kept] or ['None.'])
    return lines


def deletion_plan(level, target_level, names, recipes):
    """An apply_plan.py plan that copies the level and deletes the named actors, and nothing else."""
    actors = {a['name']: a for a in level['actors']}
    persistent = level['level']
    folder = os.path.dirname(persistent) + '/Sublevels/' + os.path.basename(target_level)
    levels = {actors[n].get('level') for n in names if n in actors}
    return {'source_level': persistent, 'target_level': target_level,
            # Same file names in a folder of their own, as plan_level.py does.
            'sublevels': {lv: f'{folder}/{os.path.basename(lv)}' for lv in sorted(levels - {persistent, None})},
            'edits': {}, 'delete': sorted(names), 'meshes': [], 'recipes': {},
            'light_groups': recipes.get('light_groups'), 'generate_routes': False,
            'world_partition': bool(level.get('world_partition')),
            'load': [a['name'] for a in level['actors']] if level.get('world_partition') else []}


def main():
    """Reads the dump and the OpenDRIVE file, writes the four outputs."""
    parser = argparse.ArgumentParser(description=__doc__.split('\n', maxsplit=1)[0])
    parser.add_argument('--dump', required=True, help='directory dump_level.py wrote for the level')
    parser.add_argument('--xodr', required=True, help="the level's OpenDRIVE file")
    parser.add_argument('--out', required=True, help='directory for the outputs')
    parser.add_argument('--target-level', help='package of a same-rule copy to plan, e.g. /Game/Carla/Maps/X')
    parser.add_argument('--recipes', default=inv.RECIPES)
    parser.add_argument('--carla-root', default=os.environ.get('CARLA_UE58_ROOT', ''))
    args = parser.parse_args()
    cx = inv.load_converter(args.carla_root)
    with open(args.recipes, encoding='utf-8') as f:
        recipes = json.load(f)
    with open(os.path.join(args.dump, 'level.json'), encoding='utf-8') as f:
        level = json.load(f)
    with open(args.xodr, encoding='utf-8') as f:
        text = f.read()
    out_text, deletions, lines, inventory = preconvert(level, text, cx, recipes)
    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, 'signs.xodr'), 'w', encoding='utf-8') as f:
        f.write(out_text)
    names = sorted({n for d in deletions for n in d['actors']})
    with open(os.path.join(args.out, 'deletions.json'), 'w', encoding='utf-8') as f:
        json.dump({'level': level['level'], 'xodr': os.path.abspath(args.xodr), 'delete': names,
                   'signs': deletions}, f, indent=1)
    if args.target_level:
        with open(os.path.join(args.out, 'plan.json'), 'w', encoding='utf-8') as f:
            json.dump(deletion_plan(level, args.target_level, names, recipes), f, indent=1)
    with open(os.path.join(args.out, 'inventory.json'), 'w', encoding='utf-8') as f:
        json.dump(inventory, f, indent=1)
    with open(os.path.join(args.out, 'report.md'), 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')
    print('\n'.join(lines[2:7]))


if __name__ == '__main__':
    main()
