#!/usr/bin/env python3
"""Compares the speed limits vehicles carried on each lane in two sets of traffic.py runs of the same town.

    python3 speed_limits.py SOURCE_DIR COPY_DIR [--min-samples 5] [--report report.md]

Each directory holds traffic_seed*.json files written by traffic.py (with speed_limits). Every run's samples are
pooled per "road:lane". A vehicle keeps the limit of the last speed sign box it crossed, so the limit on a lane
also depends on the boxes upstream of it: a box that went missing or moved shows on the lanes after it.

For every lane sampled at least --min-samples times in both, the limit most samples had (the mode) is compared:
  same      the same mode
  differs   another mode: the lane's limit changed
Lanes sampled in only one of the two are counted, not judged (traffic took other routes). Exits 1 when a lane
differs on more than --tolerance of the samples compared.
"""
import argparse
import collections
import glob
import json
import os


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
    args = parser.parse_args()
    src, n_src = pooled(args.source)
    cpy, n_cpy = pooled(args.copy)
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
