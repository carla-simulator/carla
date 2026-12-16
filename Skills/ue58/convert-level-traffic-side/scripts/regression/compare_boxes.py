#!/usr/bin/env python3
"""Compares the sign boxes of two live_boxes.py files of the same town: the source level, with its hand-placed signs,
and a copy whose signs the server built from the OpenDRIVE file (signs_level.sh).

    python3 compare_boxes.py SOURCE_BOXES.json COPY_BOXES.json [--xodr COPY.xodr] [--deletions deletions.json]
                             [--report report.md] [--near 2.0]

For every trigger box of a source sign (stop, yield, speed limit, and the legacy stop triggers the server calls
traffic.unknown), the copy's nearest trigger box of the same kind (speed limits of the same value; stop, yield
and unknown as one kind):
  matched   its centre lies inside the source box, or within --near metres of it
  lane      (stops, with --xodr) farther, but it stops the same approach lane: the lane under the box, or for a
            box inside a junction the lane entering it. The server puts a stop box 3 m before the stop line;
            hand-placed ones often sit on the line or inside the junction
  moved     within 3 * --near
  replaced  (with --deletions) a sign the server spawned from a Speed_N object that the preconverter replaced
            with the hand-placed sign's signal: a duplicate the source had, that the copy drops
  inert     (speed limits, with --xodr) on a road whose map limit overrides speed boxes, so the box sets no limit
            in the source either (speed_limits.py checks the limits vehicles get)
  missing   nothing that near
and the copy's boxes no source box accounts for (extra). Stops and yields that had check boxes must still have
some. Lights must be unchanged: every light trigger box within 0.1 m. Exits 1 when a source box is missing, a
stop lost its check boxes, or a light changed.
"""
import argparse
import json
import math
import xml.etree.ElementTree as ET

try:
    import carla
except ImportError:  # only --xodr needs it
    carla = None

STOPS = ('traffic.stop', 'traffic.yield', 'traffic.unknown')


def map_governed_roads(xodr_text):
    """Ids of the roads where the map, not a speed box, gives vehicles their limit.

    The server prefers a road's <speed> to the last speed box crossed, and a junction road without one keeps the
    limit of the road the vehicle came from (WheeledVehicleAIController::UpdateMapSpeedLimit).
    """
    root = ET.fromstring(xodr_text)
    own = {r.get('id') for r in root.iter('road')
           if any(float(e.get('max', '0') or 0) > 0 for e in r.iter('speed'))}
    out = set(own)
    for road in root.iter('road'):
        if road.get('junction', '-1') == '-1':
            continue
        link = road.find('link')
        ends = [] if link is None else [e for e in link if e.get('elementType') == 'road']
        if any(e.get('elementId') in own for e in ends):
            out.add(road.get('id'))
    return out


def kind(actor_type):
    """The kind a box is matched within."""
    return 'stop' if actor_type in STOPS else actor_type


def outside(src, x, y):
    """Metres a point lies outside a [x, y, z, ex, ey, ez, yaw] box, 0 inside."""
    yaw = math.radians(src[6])
    dx, dy = x - src[0], y - src[1]
    u = dx * math.cos(yaw) + dy * math.sin(yaw)
    v = -dx * math.sin(yaw) + dy * math.cos(yaw)
    return math.hypot(max(abs(u) - src[3], 0.0), max(abs(v) - src[4], 0.0))


def approach(carla_map, box):
    """(road, lane) of the driving lane a box stops: the one under it, or the one entering the junction it is in."""
    if carla_map is None:
        return None
    where = carla.Location(box[0], box[1], box[2])
    wp = carla_map.get_waypoint(where, project_to_road=False, lane_type=carla.LaneType.Driving)
    if wp is None:
        # A hand-placed box can stand half on the shoulder: take the driving lane nearest its centre.
        wp = carla_map.get_waypoint(where, project_to_road=True, lane_type=carla.LaneType.Driving)
        if wp is None or wp.transform.location.distance(where) > 4.0:
            return None
    # Junction paths chain several connecting roads; walk up to 200 m back.
    for _ in range(100):
        if wp is None or not wp.is_junction:
            break
        previous = wp.previous(2.0)
        wp = previous[0] if previous else None
    return None if wp is None else (wp.road_id, wp.lane_id)


def on_governed(carla_map, box, governed):
    """Whether a box stands on a road whose map limit overrides speed boxes."""
    if carla_map is None:
        return False
    wp = carla_map.get_waypoint(carla.Location(box[0], box[1], box[2]), project_to_road=True,
                                lane_type=carla.LaneType.Driving)
    return wp is not None and str(wp.road_id) in governed


def boxes(data, signs=True):
    """[(kind, actor, box)] of every trigger box of signs (or of lights)."""
    out = []
    for a in data['actors']:
        is_light = a['type'] == 'traffic.traffic_light'
        if is_light == signs:
            continue
        for b in a['triggers']:
            out.append((kind(a['type']), a, b))
    return out


def main():  # pylint: disable=too-many-locals,too-many-statements
    """Matches the boxes and reports."""
    parser = argparse.ArgumentParser(description=__doc__.split('\n', maxsplit=1)[0])
    parser.add_argument('source')
    parser.add_argument('copy')
    parser.add_argument('--xodr', help="the copy's OpenDRIVE file; matches stops by the lane they stop")
    parser.add_argument('--report')
    parser.add_argument('--near', type=float, default=2.0)
    parser.add_argument('--deletions', help="preconvert_signs.py's deletions.json: a source sign spawned from a "
                        'Speed_N object it replaced is reported as replaced, not missing')
    args = parser.parse_args()
    with open(args.source, encoding='utf-8') as f:
        src = json.load(f)
    with open(args.copy, encoding='utf-8') as f:
        cpy = json.load(f)

    replaced = set()
    if args.deletions:
        with open(args.deletions, encoding='utf-8') as f:
            replaced = {r['replaced_object'].split(':')[1] for r in json.load(f)['signs']
                        if r.get('replaced_object')}
    carla_map, governed = None, set()
    if args.xodr:
        with open(args.xodr, encoding='utf-8') as f:
            xodr_text = f.read()
        carla_map = carla.Map('copy', xodr_text)
        governed = map_governed_roads(xodr_text)
    copy_boxes = boxes(cpy)
    copy_lanes = [approach(carla_map, b) if k == 'stop' else None for k, _, b in copy_boxes]
    used = set()
    rows, counts = [], {'matched': 0, 'lane': 0, 'moved': 0, 'replaced': 0, 'inert': 0, 'missing': 0}
    for k, actor, box in boxes(src):
        lane = approach(carla_map, box) if k == 'stop' else None
        same = [i for i, cl in enumerate(copy_lanes) if lane is not None and cl == lane]
        best = (math.inf, None)
        for i, (k2, _, b2) in enumerate(copy_boxes):
            if k2 != k:
                continue
            d = outside(box, b2[0], b2[1])
            if d < best[0]:
                best = (d, i)
        d, i = best
        status = 'matched' if d <= args.near else 'lane' if same else \
            'moved' if d <= 3 * args.near else 'replaced' if actor['signal'] in replaced else \
            'inert' if k.startswith('traffic.speed_limit') and on_governed(carla_map, box, governed) else 'missing'
        counts[status] += 1
        if status == 'lane':
            used.update(same)
        elif i is not None and status != 'missing':
            used.add(i)
        rows.append((status, k, actor['id'], actor['signal'], box[:2], round(d, 2)))
    extra = [(k, a['signal'], b[:2]) for i, (k, a, b) in enumerate(copy_boxes) if i not in used]

    lost_checks = []
    for a in src['actors']:
        if kind(a['type']) != 'stop' or not a.get('checks'):
            continue
        near = [c for c in cpy['actors'] if kind(c['type']) == 'stop' and c.get('checks') and
                any(outside(t, *a['loc'][:2]) < 30.0 for t in c['checks'] + c['triggers'])]
        if not near:
            lost_checks.append((a['id'], a['type'], a['loc'][:2]))

    lights_src = boxes(src, signs=False)
    lights_cpy = [b for _, _, b in boxes(cpy, signs=False)]
    lights_changed = sum(1 for _, _, b in lights_src
                         if not any(math.dist(b[:2], c[:2]) < 0.1 for c in lights_cpy))

    ok = counts['missing'] == 0 and not lost_checks and lights_changed == 0
    summary = {'source': src['summary']['map'], 'copy': cpy['summary']['map'], **counts, 'extra': len(extra),
               'stops_without_checks': len(lost_checks), 'light_boxes_changed': lights_changed,
               'result': 'PASS' if ok else 'FAIL'}
    print(json.dumps(summary))
    if args.report:
        lines = [f"# Sign boxes: {summary['source']} vs {summary['copy']}", '']
        lines += [f'- {k}: {v}' for k, v in summary.items() if k not in ('source', 'copy')]
        lines += ['', '## Source boxes not matched', '', '| status | kind | actor | signal | box (x, y) | m |',
                  '| --- | --- | --- | --- | --- | --- |']
        lines += [f'| {s} | {k} | {aid} | {sig} | {xy} | {d} |' for s, k, aid, sig, xy, d in rows if s != 'matched']
        lines += ['', '## Copy boxes with no source box', '']
        lines += [f'- {k} signal {sig} at {xy}' for k, sig, xy in extra] or ['None.']
        lines += ['', '## Stops that lost their check boxes', '']
        lines += [f'- actor {aid} {t} at {xy}' for aid, t, xy in lost_checks] or ['None.']
        with open(args.report, 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines) + '\n')
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
