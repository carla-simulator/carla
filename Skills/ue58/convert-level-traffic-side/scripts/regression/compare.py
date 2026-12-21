#!/usr/bin/env python3
"""Compares a regression run of the level conversion against a baseline run, both written by regression.sh.

    python3 compare.py BASE RUN [--towns "Town04_Opt Town06_Opt"] [--report report.md]

What must not change (a difference fails the comparison):
  converter   raw/target.xodr and raw/ops.json: every road, junction, light and object, element by element
  plan        dry/plan/plan.json: the transform of every actor that is not a sign or a sign plate (1 cm, 0.01 deg),
              the deletions of such actors, the marking meshes, the routes and sublevels
  verify      verify.txt: no FAIL line
  live        live/target/boxes.json: lights on the kerb side and lights tied to a signal no fewer; every light's
              trigger boxes where they were (50 cm)
  traffic     live/*/traffic_seed*.json: wrong-way samples, collisions and stuck vehicles, averaged over the seeds,
              no more than the baseline's worst seed; distance no less than 90% of its least
What may change, and is listed: stop, yield and speed-limit signals, their references and Speed_N objects;
sign actors, their plates and their boxes. A part missing from both runs is skipped; missing from one, it fails.
Exits 1 when anything that must not change did.
"""
import argparse
import glob
import json
import math
import os
import sys
import xml.etree.ElementTree as ET

SIGN_TYPES = {'205', '206', '274'}
LOC_TOL = 1.0      # cm, plan transforms
ROT_TOL = 0.01     # degrees
BOX_TOL = 0.5      # m, live boxes
NUM_TOL = 1e-3


def load_json(path):
    """A JSON file, or None if it is missing."""
    if not os.path.exists(path):
        return None
    with open(path, encoding='utf-8') as f:
        return json.load(f)


# -- OpenDRIVE -----------------------------------------------------------------

def canon(elem):
    """An element and its subtree as a string, attributes sorted and numbers rounded."""
    def attrs(e):
        out = []
        for k, v in sorted(e.attrib.items()):
            try:
                v = f'{float(v):.6g}'
            except ValueError:
                pass
            out.append(f'{k}={v}')
        return ' '.join(out)
    parts = [f'<{elem.tag} {attrs(elem)}>']
    parts += [canon(c) for c in elem]
    return ''.join(parts) + f'</{elem.tag}>'


def xodr_parts(path):
    """{key: canonical string} of an OpenDRIVE file, and the set of keys that belong to signs."""
    root = ET.parse(path).getroot()
    sign_ids = {s.get('id') for s in root.iter('signal') if s.get('type') in SIGN_TYPES}
    parts, signs = {}, set()
    for child in root:
        if child.tag != 'road':
            parts[f"{child.tag}:{child.get('id', '')}"] = canon(child)
            continue
        rid = child.get('id')
        for group in ('signals', 'objects'):
            for holder in child.findall(group):
                for e in holder:
                    key = f"road {rid} {e.tag}:{e.get('id')}"
                    if key in parts:
                        key += f" s={e.get('s')}"
                    parts[key] = canon(e)
                    name = (e.get('name') or '').lower()
                    if (e.tag in ('signal', 'signalReference') and e.get('id') in sign_ids) or \
                            (e.tag == 'object' and name.startswith('speed_')):
                        signs.add(key)
                holder.clear()
        parts[f'road {rid}'] = canon(child)
    return parts, signs


def compare_xodr(base, run, label, out):
    """Lists the differences of two OpenDRIVE files; returns the number that must not change."""
    if not (os.path.exists(base) and os.path.exists(run)):
        return missing(base, run, label, out)
    b, bsigns = xodr_parts(base)
    r, rsigns = xodr_parts(run)
    signs = bsigns | rsigns
    bad, info = [], []
    for key in sorted(set(b) | set(r)):
        if b.get(key) == r.get(key):
            continue
        what = 'only in base' if key not in r else 'only in run' if key not in b else 'changed'
        (info if key in signs else bad).append(f'{key}: {what}')
    report(out, label, bad, info)
    return len(bad)


def ops_is_sign(key, xodr_signs):
    """Whether an --ops element key ("signal:ID", "object:ID") names a sign element."""
    return any(k.endswith(f' {key}') or f' {key} s=' in k for k in xodr_signs)


def compare_ops(base, run, base_xodr, run_xodr, label, out):
    """Compares two --ops files element by element; sign elements are only listed."""
    b, r = load_json(base), load_json(run)
    if b is None or r is None:
        return missing(base, run, label, out)
    signs = set()
    for path in (base_xodr, run_xodr):
        if os.path.exists(path):
            signs |= xodr_parts(path)[1]
    bad, info = [], []
    be, re_ = b.get('elements', {}), r.get('elements', {})
    for key in sorted(set(be) | set(re_)):
        if close(be.get(key), re_.get(key)):
            continue
        (info if ops_is_sign(key, signs) else bad).append(f'{key}: {be.get(key)} -> {re_.get(key)}')
    report(out, label, bad, info)
    return len(bad)


# -- plan ----------------------------------------------------------------------

def close(a, b, tol=NUM_TOL):
    """Whether two JSON values are equal, numbers within tol."""
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        return math.isclose(a, b, abs_tol=tol)
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(close(a[k], b[k], tol) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(close(x, y, tol) for x, y in zip(a, b))
    return a == b


def edit_close(a, b):
    """Whether two planned edits of one actor agree: location 1 cm, rotation 0.01 deg, the rest exactly."""
    if a is None or b is None:
        return a is b
    for k in set(a) | set(b):
        tol = LOC_TOL if k in ('loc', 'world_components') else ROT_TOL if k in ('rot', 'world_yaws') else NUM_TOL
        if not close(a.get(k), b.get(k), tol):
            return False
    return True


def sign_actors(level):
    """Names of the actors a sign change may touch: sign actors and meshes labelled TrafficSigns."""
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, here)
    from semantic import label  # pylint: disable=import-outside-toplevel
    names = set()
    for a in level['actors']:
        if a.get('kind') == 'sign':
            names.add(a['name'])
            continue
        meshes = [c for c in a['components'] if c.get('mesh') and c.get('visible', True) and c.get('box')]
        if a.get('kind') is None and meshes:
            big = max(meshes, key=lambda c: sum(c['box'][i + 3] - c['box'][i] for i in range(3)))
            if label(big['mesh']) == 'TrafficSigns':
                names.add(a['name'])
    return names


def compare_plan(base_dir, run_dir, label, out):
    """Compares two plans; edits and deletions of signs and sign plates are only listed."""
    b, r = load_json(f'{base_dir}/plan/plan.json'), load_json(f'{run_dir}/plan/plan.json')
    if b is None or r is None:
        return missing(f'{base_dir}/plan/plan.json', f'{run_dir}/plan/plan.json', label, out)
    level = load_json(f'{base_dir}/source/level.json')
    signs = sign_actors(level) if level else set()
    labels = {a['name']: a['label'] for a in level['actors']} if level else {}
    bad, info = [], []
    for name in sorted(set(b['edits']) | set(r['edits'])):
        if edit_close(b['edits'].get(name), r['edits'].get(name)):
            continue
        be, re_ = b['edits'].get(name), r['edits'].get(name)
        what = 'only in base' if re_ is None else 'only in run' if be is None else \
            f"{be.get('loc')} {be.get('rot')} -> {re_.get('loc')} {re_.get('rot')}"
        (info if name in signs else bad).append(f'edit {labels.get(name, name)}: {what}')
    for name in sorted(set(b['delete']) ^ set(r['delete'])):
        side = 'base' if name in b['delete'] else 'run'
        (info if name in signs else bad).append(f'delete {labels.get(name, name)}: only in {side}')
    for key in ('meshes', 'generate_routes', 'sublevels', 'recipes', 'light_groups', 'load'):
        if not close(b.get(key), r.get(key)):
            bad.append(f'{key} differ')
    report(out, label, bad, info)
    return len(bad)


# -- verify, live, traffic -----------------------------------------------------

def compare_verify(base, run, label, out):
    """The run's verify step has no FAIL line."""
    if not (os.path.exists(base) or os.path.exists(run)):
        return 0
    if not os.path.exists(run):
        return missing(base, run, label, out)
    with open(run, encoding='utf-8') as f:
        lines = f.read().splitlines()
    bad = [ln for ln in lines if ln.startswith('FAIL')]
    report(out, label, bad, [ln for ln in lines if not ln.startswith('FAIL')])
    return len(bad)


def light_boxes(boxes):
    """[(x, y)] of every light's trigger box centres."""
    return [(t[0], t[1]) for a in boxes['actors'] if a['type'] == 'traffic.traffic_light' for t in a['triggers']]


def compare_live(base, run, label, out):
    """Lights on the kerb side and tied, and light boxes, of two live_boxes.py files."""
    b, r = load_json(base), load_json(run)
    if b is None and r is None:
        return 0
    if b is None or r is None:
        return missing(base, run, label, out)
    bad, info = [], []
    bk, rk = b['summary']['lights_on_kerb_side'], r['summary']['lights_on_kerb_side']
    (bad if rk[0] < bk[0] else info).append(f'lights on the kerb side: {bk[0]}/{bk[1]} -> {rk[0]}/{rk[1]}')
    untied = {}
    for name, d in (('base', b), ('run', r)):
        untied[name] = sum(1 for a in d['actors'] if a['type'] == 'traffic.traffic_light' and not a['signal'])
    (bad if untied['run'] > untied['base'] else info).append(
        f"lights tied to no signal: {untied['base']} -> {untied['run']}")
    rb = light_boxes(r)
    lost = [p for p in light_boxes(b) if not any(math.hypot(p[0] - q[0], p[1] - q[1]) < BOX_TOL for q in rb)]
    if lost:
        bad.append(f'{len(lost)} light trigger boxes moved or gone, e.g. at {lost[:3]}')
    info.append(f"actors {b['summary']['actors']} -> {r['summary']['actors']}")
    sb = sum(len(a['triggers']) + len(a['checks'] or []) for a in b['actors'] if a['type'] != 'traffic.traffic_light')
    sr = sum(len(a['triggers']) + len(a['checks'] or []) for a in r['actors'] if a['type'] != 'traffic.traffic_light')
    info.append(f'sign boxes (trigger + check): {sb} -> {sr}')
    report(out, label, bad, info)
    return len(bad)


def compare_traffic(base_dir, run_dir, label, out):
    """Seeded traffic of the run against the spread of the baseline's seeds."""
    b = [load_json(p) for p in sorted(glob.glob(f'{base_dir}/traffic_seed*.json'))]
    r = [load_json(p) for p in sorted(glob.glob(f'{run_dir}/traffic_seed*.json'))]
    if not b and not r:
        return 0
    if not b or not r:
        return missing(base_dir, run_dir, label, out)
    bad, info = [], []
    for key in ('wrong_way', 'collisions', 'stuck'):
        worst = max(x[key] for x in b)
        mean = sum(x[key] for x in r) / len(r)
        line = f'{key}: base {[x[key] for x in b]}, run {[x[key] for x in r]}'
        (bad if mean > worst else info).append(line)
    least = min(x['distance'] for x in b)
    mean = sum(x['distance'] for x in r) / len(r)
    line = f"distance: base {[x['distance'] for x in b]}, run {[x['distance'] for x in r]}"
    (bad if mean < 0.9 * least else info).append(line)
    report(out, label, bad, info)
    return len(bad)


# -- output --------------------------------------------------------------------

def missing(base, run, label, out):
    """Records a part present in one run only."""
    report(out, label, [f'missing: base {os.path.exists(base)}, run {os.path.exists(run)}'], [])
    return 1


def report(out, label, bad, info):
    """Adds one check's result to the report."""
    out.append(f"### {label}: {'FAIL' if bad else 'PASS'}")
    out.append('')
    out += [f'- **{line}**' for line in bad[:40]]
    if len(bad) > 40:
        out.append(f'- ... {len(bad) - 40} more')
    out += [f'- {line}' for line in info[:40]]
    if len(info) > 40:
        out.append(f'- ... {len(info) - 40} more, allowed to change')
    out.append('')


def main():
    """Compares each town found in both runs and writes the report."""
    parser = argparse.ArgumentParser(description=__doc__.split('\n', maxsplit=1)[0])
    parser.add_argument('base')
    parser.add_argument('run')
    parser.add_argument('--towns', help='space-separated; default: every town of the baseline')
    parser.add_argument('--report', help='Markdown report; default RUN/compare.md')
    args = parser.parse_args()
    towns = args.towns.split() if args.towns else sorted(
        d for d in os.listdir(args.base) if os.path.isdir(os.path.join(args.base, d)))
    out = [f'# Regression: {args.run} against {args.base}', '']
    summary = []
    for town in towns:
        b, r = os.path.join(args.base, town), os.path.join(args.run, town)
        out += [f'## {town}', '']
        n = compare_xodr(f'{b}/raw/target.xodr', f'{r}/raw/target.xodr', 'converter: OpenDRIVE', out)
        n += compare_ops(f'{b}/raw/ops.json', f'{r}/raw/ops.json', f'{b}/raw/target.xodr', f'{r}/raw/target.xodr',
                         'converter: ops', out)
        n += compare_xodr(f'{b}/dry/plan/target.xodr', f'{r}/dry/plan/target.xodr', 'dry run: installed OpenDRIVE',
                          out)
        n += compare_plan(f'{b}/dry', f'{r}/dry', 'dry run: plan', out)
        n += compare_verify(f'{b}/verify.txt', f'{r}/verify.txt', 'apply: verify', out)
        for level in ('source', 'target'):
            n += compare_live(f'{b}/live/{level}/boxes.json', f'{r}/live/{level}/boxes.json',
                              f'live {level}: signal actors', out)
            n += compare_traffic(f'{b}/live/{level}', f'{r}/live/{level}', f'live {level}: traffic', out)
        summary.append(f"{'FAIL' if n else 'PASS'}  {town}" + (f' ({n} differences that must not change)' if n else ''))
    out[2:2] = summary + ['']
    path = args.report or os.path.join(args.run, 'compare.md')
    with open(path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(out) + '\n')
    print('\n'.join(summary))
    print(f'report: {path}')
    return 1 if any(s.startswith('FAIL') for s in summary) else 0


if __name__ == '__main__':
    sys.exit(main())
