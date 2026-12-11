#!/usr/bin/env python3
"""Carries hand edits of a converted map's signals and objects over to a fresh conversion."""
# pylint: disable=too-many-locals

import re
import sys

ELEMENT = re.compile(r'<(signal|object) [^>]*\bid="([^"]+)"')


def elements(path):
    """Maps (tag, id) to the line that opens that signal or object."""
    result = {}
    with open(path, encoding='utf-8') as xodr:
        for line in xodr.read().split('\n'):
            match = ELEMENT.search(line)
            if match:
                result[(match.group(1), match.group(2))] = line
    return result


def main():
    """Usage: reapply_edits.py OLD_CONVERTED.xodr EDITED.xodr NEW_CONVERTED.xodr OUTPUT.xodr"""
    if len(sys.argv) != 5:
        sys.exit(main.__doc__)
    old_path, edited_path, new_path, output_path = sys.argv[1:]
    old, edited = elements(old_path), elements(edited_path)
    edits = {key: line for key, line in edited.items() if old.get(key) != line}
    with open(new_path, encoding='utf-8') as xodr:
        lines = xodr.read().split('\n')
    applied, skipped = [], []
    for index, line in enumerate(lines):
        match = ELEMENT.search(line)
        key = (match.group(1), match.group(2)) if match else None
        if key not in edits:
            continue
        # Reapply only where the converter still writes the element as before, or the edit would undo a fix.
        if line == old.get(key):
            lines[index] = edits[key]
            applied.append(key)
        else:
            skipped.append(key)
    with open(output_path, 'w', encoding='utf-8') as xodr:
        xodr.write('\n'.join(lines))
    print(f'hand edits found: {len(edits)}; reapplied {len(applied)}: '
          f'{", ".join(f"{t} {i}" for t, i in applied) or "none"}')
    for tag, element_id in skipped:
        print(f'WARN  {tag} {element_id}: the new conversion places it differently; redo that edit by hand')
    missing = set(edits) - set(applied) - set(skipped)
    for tag, element_id in sorted(missing):
        print(f'WARN  {tag} {element_id}: edited, but not in the new conversion')
    print(f'written {output_path}')


if __name__ == '__main__':
    main()
