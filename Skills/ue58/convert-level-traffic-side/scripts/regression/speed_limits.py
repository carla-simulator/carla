#!/usr/bin/env python3
"""Compares the speed limits vehicles carried on each lane in two sets of traffic.py runs of the same town.

    python3 speed_limits.py SOURCE_DIR COPY_DIR [--min-samples 5] [--report report.md] [--mirror SOURCE.xodr]

Each directory holds traffic_seed*.json files written by traffic.py (with speed_limits). Every run's samples are
pooled per "road:lane". A vehicle keeps the limit of the last speed sign box it crossed, so the limit on a lane
also depends on the boxes upstream of it: a box that went missing or moved shows on the lanes after it.

For every lane sampled at least --min-samples times in both, the limit most samples had (the mode) is compared:
  same      the same mode
  differs   another mode: the lane's limit changed
Lanes sampled in only one of the two are counted, not judged (traffic took other routes). Exits 1 when a lane
differs on more than --tolerance of the samples compared.

With --mirror, COPY_DIR holds runs of the other traffic rule's level converted from SOURCE_DIR's, and SOURCE.xodr
is the source level's OpenDRIVE file. The conversion mirrors each two-way road across its centre line, so copy
lane -k carries the traffic of source lane k, in the same direction along the road, and the two are compared. A
one-way road keeps its lane ids, its traffic turned around. Junction roads are left out: the conversion rebuilds
their connections, so a junction lane joins other roads than in the source.
"""
import argparse
import collections
import glob
import json
import os
import xml.etree.ElementTree as ET


def pooled(directory):
    """{road:lane: Counter(limit -> samples)} over every traffic_seed*.json of a directory."""
    out = collections.defaultdict(collections.Counter)
    files = sorted(glob.glob(os.path.join(directory, 'traffic_seed*.json')))
    used = 0
    for path in files:
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
        if 'speed_limits' not in data:
            continue
        used += 1
        for lane, counts in data['speed_limits'].items():
            out[lane].update({int(k): v for k, v in counts.items()})
    return out, used


def mirrored(samples, xodr, flip=True):
    """Samples without junction roads and, with flip, keyed by the source lane each copy lane mirrors."""
    two_way, junction = set(), set()
    for road in ET.parse(xodr).getroot().iter('road'):
        if road.get('junction', '-1') != '-1':
            junction.add(road.get('id'))
            continue
        for section in road.iter('laneSection'):
            sides = [side for side in ('left', 'right')
                     if any(lane.get('type') == 'driving' for lane in section.findall(f'{side}/lane'))]
            if len(sides) == 2:
                two_way.add(road.get('id'))
    out = collections.defaultdict(collections.Counter)
    for key, counts in samples.items():
        road, lane = key.split(':')
        if road in junction:
            continue
        out[f'{road}:{-int(lane) if flip and road in two_way else int(lane)}'].update(counts)
    return out


def mode(counter):
    """The most sampled limit, its share of the lane's samples."""
    limit, n = counter.most_common(1)[0]
    return limit, n / sum(counter.values())


def main():  # pylint: disable=too-many-locals
    """Compares and reports."""
    parser = argparse.ArgumentParser(description=__doc__.split('\n', maxsplit=1)[0])
    parser.add_argument('source')
    parser.add_argument('copy')
    parser.add_argument('--min-samples', type=int, default=5)
    parser.add_argument('--tolerance', type=float, default=0.02,
                        help='share of compared samples allowed on lanes whose limit differs')
    parser.add_argument('--report')
    parser.add_argument('--mirror', metavar='SOURCE_XODR',
                        help="the copy is the other traffic rule's conversion; the source level's OpenDRIVE file")
    args = parser.parse_args()
    src, n_src = pooled(args.source)
    cpy, n_cpy = pooled(args.copy)
    if args.mirror:
        cpy = mirrored(cpy, args.mirror)
        src = mirrored(src, args.mirror, flip=False)
    if not n_src or not n_cpy:
        print(json.dumps({'error': 'no speed_limits in one of the directories', 'source_runs': n_src,
                          'copy_runs': n_cpy}))
        return 2

    rows, same, differs, weight_all, weight_diff = [], 0, 0, 0, 0
    for lane in sorted(set(src) & set(cpy), key=lambda k: tuple(int(x) for x in k.split(':'))):
        a, b = src[lane], cpy[lane]
        if sum(a.values()) < args.min_samples or sum(b.values()) < args.min_samples:
            continue
        (la, sa), (lb, sb) = mode(a), mode(b)
        weight = min(sum(a.values()), sum(b.values()))
        weight_all += weight
        if la == lb:
            same += 1
            continue
        differs += 1
        weight_diff += weight
        rows.append((lane, la, round(sa, 2), dict(a), lb, round(sb, 2), dict(b)))
    share = weight_diff / weight_all if weight_all else 0.0
    summary = {'source_runs': n_src, 'copy_runs': n_cpy, 'lanes_compared': same + differs, 'same': same,
               'differs': differs, 'differing_sample_share': round(share, 3),
               'only_source': len(set(src) - set(cpy)), 'only_copy': len(set(cpy) - set(src)),
               'result': 'PASS' if share <= args.tolerance else 'FAIL'}
    print(json.dumps(summary))
    if args.report:
        lines = ['# Speed limits per lane', '', f'- source: {args.source}', f'- copy: {args.copy}']
        lines += [f'- {k}: {v}' for k, v in summary.items()]
        lines += ['', '## Lanes whose limit differs', '',
                  '| road:lane | source limit (share) | source samples | copy limit (share) | copy samples |',
                  '| --- | --- | --- | --- | --- |']
        lines += [f'| {lane} | {la} ({sa}) | {a} | {lb} ({sb}) | {b} |' for lane, la, sa, a, lb, sb, b in rows]
        if not rows:
            lines.append('| none | | | | |')
        with open(args.report, 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines) + '\n')
    return 0 if summary['result'] == 'PASS' else 1


if __name__ == '__main__':
    raise SystemExit(main())
