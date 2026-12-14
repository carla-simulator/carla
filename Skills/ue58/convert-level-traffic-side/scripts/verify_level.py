#!/usr/bin/env python3
"""Checks a converted level, dumped by dump_level.py, against its plan and, optionally, a reference level.

Usage: verify_level.py --plan plan.json --source-dump DIR --dump DIR [--reference-dump DIR]
Exits non-zero when an actor or a light's insides did not end up where the plan put them.
"""
# One pass of checks over the plan; splitting it would only scatter them.
# pylint: disable=too-many-locals,too-many-branches,too-many-statements
import argparse
import fnmatch
import json
import math
import os
import sys


def load(path):
    """Reads a dump's actors by name."""
    with open(os.path.join(path, 'level.json'), encoding='utf-8') as dump:
        return {a['name']: a for a in json.load(dump)['actors']}


def main():
    """Compares the converted level's dump with the plan."""
    parser = argparse.ArgumentParser(description=__doc__.split('\n', maxsplit=1)[0])
    parser.add_argument('--plan', required=True)
    parser.add_argument('--source-dump', required=True)
    parser.add_argument('--dump', required=True, help='dump of the converted level')
    parser.add_argument('--reference-dump', help='dump of a hand-made conversion to compare signal actors with')
    args = parser.parse_args()
    with open(args.plan, encoding='utf-8') as plan_file:
        plan = json.load(plan_file)
    src, new = load(args.source_dump), load(args.dump)
    failures = 0

    def fail(message):
        nonlocal failures
        failures += 1
        print(f'FAIL  {message}')

    # Actors the apply step had to spawn again (spawn points the route regeneration destroyed) keep only their label.
    labels = {(a['label'], a['class']): a for a in new.values() if a['name'] not in src}
    worst = 0.0
    for name, edit in plan['edits'].items():
        actor = new.get(name) or labels.get((src[name]['label'], src[name]['class']))
        if actor is None:
            fail(f'{name}: missing from the converted level')
            continue
        d = math.dist(actor['loc'][:2], edit['loc'][:2])
        dyaw = abs((actor['rot'][2] - edit['rot'][2] + 180) % 360 - 180)
        worst = max(worst, d)
        if d > 2.0 or dyaw > 0.5:
            fail(f"{actor['label']}: at {actor['loc'][:2]} yaw {actor['rot'][2]}, planned {edit['loc'][:2]} "
                 f"yaw {edit['rot'][2]}")
        if edit.get('scale') and math.dist(actor['scale'], edit['scale']) > 0.01:
            fail(f"{actor['label']}: scale {actor['scale']}, planned {edit['scale']}")
        if edit.get('mesh') and actor['components'][0].get('mesh') != edit['mesh']:
            fail(f"{actor['label']}: mesh {actor['components'][0].get('mesh')}, planned {edit['mesh']}")
        missing = set(edit.get('tags', [])) - set(actor.get('tags') or [])
        if missing:
            fail(f"{actor['label']}: tags {sorted(missing)} missing")
        comps = {c['name']: c for c in actor['components']}
        for comp, world in edit.get('world_components', {}).items():
            if comp not in comps or math.dist(comps[comp]['loc'], world) > 2.0:
                fail(f"{actor['label']}: {comp} at {comps.get(comp, {}).get('loc')}, planned {world}")
            want = edit.get('world_yaws', {}).get(comp)
            if comp in comps and want is not None and \
                    abs((comps[comp]['rot'][2] - want + 180.0) % 360.0 - 180.0) > 0.5:
                fail(f"{actor['label']}: {comp} yaw {comps[comp]['rot'][2]:.1f}, planned {want:.1f}")
        if edit.get('recipe') and src[name].get('heads'):
            want = [[-h[0], h[1], h[2]] for h in src[name]['heads']]
            if any(math.dist(a, b) > 0.5 for a, b in zip(actor['heads'] or [], want)):
                fail(f"{actor['label']}: heads at {actor['heads']}, want {want}")
            scaled = plan['recipes'][edit['recipe']].get('negate_scale_x', [])
            arms = [c for c in actor['components'] if any(fnmatch.fnmatchcase(c['name'], p) for p in scaled)]
            if arms and not all(c['rel_scale'][0] < 0 for c in arms):
                fail(f"{actor['label']}: arm not mirrored ({[c['rel_scale'] for c in arms]})")
    print(f"PASS  {len(plan['edits'])} actors where planned (worst {worst:.1f} cm)" if not failures else '')
    # Regenerated route planners can reuse the names of the deleted ones.
    left = [n for n in plan['delete'] if n in new
            and not (plan.get('generate_routes') and new[n]['class'].endswith('.RoutePlanner'))]
    planners = sum(1 for a in new.values() if a['class'].endswith('.RoutePlanner'))
    if left:
        fail(f'{len(left)} actors planned for deletion are still there')
    elif plan.get('generate_routes'):
        print(f"PASS  {len(plan['delete'])} planned deletions done; {planners} route planners regenerated")
    else:
        print(f"PASS  {len(plan['delete'])} planned deletions done; {planners} route planners kept (no OpenDriveActor)")
    for entry in plan['meshes']:
        users = [a for a in new.values() if any((c.get('mesh') or '').split('.')[0] == entry['target']
                                                for c in a['components'])]
        if not users:
            fail(f"{entry['target']}: no actor uses it")
    if not failures:
        print(f"PASS  {len(plan['meshes'])} marking meshes in place")
    if args.reference_dump:
        ref = load(args.reference_dump)
        print('\nSignal actors against the reference level (m):')
        for name, edit in plan['edits'].items():
            if not edit.get('signal') or name not in ref:
                continue
            d = math.dist(new[name]['loc'][:2], ref[name]['loc'][:2]) / 100.0
            dyaw = abs((new[name]['rot'][2] - ref[name]['rot'][2] + 180) % 360 - 180)
            print(f"  {new[name]['label']:46s} {d:6.2f}  yaw {dyaw:5.1f}")
    sys.exit(1 if failures else 0)


if __name__ == '__main__':
    main()
