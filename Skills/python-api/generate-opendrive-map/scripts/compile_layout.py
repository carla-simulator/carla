#!/usr/bin/env python3
"""Compile a layout_dsl road program into an OpenDRIVE (.xodr) file and check it.

The program is ordinary Python. The layout_dsl names (Layout, Profile, two_way,
line, arc, radial, ...) are already imported, and the program must end with
``net = L.compile()``.

    compile_layout.py PROGRAM.py -o MAP.xodr [--png MAP.png]
                      [--route FROM:LANE TO:LANE] [--no-route FROM:LANE TO:LANE]
                      [--describe NAME]

The file is written only when the map has no errors. When the program fails
or the map has errors, a file that an earlier run left at the output path is
removed, so the path never holds the map of a different program.

The compiler is the layout_dsl package in PythonAPI/util. It is taken from the
checkout this script is in, then from CARLA_UE58_ROOT, CARLA_ROOT and the
working directory; LAYOUT_DSL_DIR names the package folder directly.

Exit code: 0 the map compiled and passed every check asked for, 1 the program
failed or the map has errors, 2 CARLA could not load the result, 3 a route
check failed, 4 the layout_dsl package was not found.
"""

import argparse
import contextlib
import importlib.util
import io
import json
import os
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.dont_write_bytecode = True  # keep __pycache__ out of the checkout

EXIT_OK, EXIT_COMPILE, EXIT_CARLA, EXIT_ROUTE, EXIT_SETUP = 0, 1, 2, 3, 4


def find_layout_dsl():
    """Return the folder of the layout_dsl package, or None when there is none."""
    explicit = os.environ.get("LAYOUT_DSL_DIR")
    if explicit:
        folders = [explicit]
    else:
        roots = [os.path.join(HERE, *[os.pardir] * 4), os.environ.get("CARLA_UE58_ROOT"),
                 os.environ.get("CARLA_ROOT"), os.getcwd()]
        folders = [os.path.join(root, "PythonAPI", "util", "layout_dsl") for root in roots if root]
    for folder in folders:
        if os.path.isfile(os.path.join(folder, "__init__.py")):
            return os.path.abspath(folder)
    return None


def load_layout_dsl(folder):
    """Import the layout_dsl package from its folder, without changing sys.path."""
    spec = importlib.util.spec_from_file_location(
        "layout_dsl", os.path.join(folder, "__init__.py"), submodule_search_locations=[folder])
    module = importlib.util.module_from_spec(spec)
    sys.modules["layout_dsl"] = module
    spec.loader.exec_module(module)
    return module


def discard_stale(*paths):
    """Remove files an earlier run left at output paths this run did not write."""
    for path in paths:
        if not path or not os.path.isfile(path):
            continue
        try:
            os.remove(path)
            print(f"removed {path}: an earlier run wrote it, and it does not match this program")
        except OSError as exc:
            print(f"WARN  could not remove {path}, which an earlier run wrote: {exc}")


def run_program(path, layout_dsl):
    """Run a road program. Returns (net, printed output, error text)."""
    with open(path, encoding="utf-8") as handle:
        code = handle.read()
    namespace = {"__name__": "__layout__"}
    exec("from layout_dsl import *", namespace)  # pylint: disable=exec-used
    printed = io.StringIO()
    try:
        with contextlib.redirect_stdout(printed):
            exec(compile(code, path, "exec"), namespace)  # pylint: disable=exec-used
    except SystemExit:
        return None, printed.getvalue(), "the program called exit(); print() what you need instead"
    except Exception as exc:  # pylint: disable=broad-exception-caught
        frames = [line for line in traceback.format_exc().splitlines()
                  if path in line or not line.startswith("  File")]
        return None, printed.getvalue(), f"{type(exc).__name__}: {exc}\n" + "\n".join(frames[-12:])
    net = namespace.get("net")
    if not isinstance(net, layout_dsl.CompiledLayout):
        layout = next((v for v in namespace.values() if isinstance(v, layout_dsl.Layout)), None)
        if layout is None:
            return None, printed.getvalue(), "the program must build a Layout and end with net = L.compile()"
        net = layout.compile()
    return net, printed.getvalue(), None


def parse_end(text):
    """'road:lane' -> (road, lane). The lane defaults to -1, the first right lane."""
    road, _, lane = text.partition(":")
    return road, int(lane) if lane else -1


def check_routes(net, wanted, forbidden):
    """Check that every wanted route exists in the lane graph and no forbidden one does."""
    passed = True
    for expect, pairs in ((True, wanted), (False, forbidden)):
        for start, end in pairs:
            (road_a, lane_a), (road_b, lane_b) = parse_end(start), parse_end(end)
            unknown = [road for road in (road_a, road_b) if road not in net.layout.roads]
            if unknown:
                print(f"FAIL  route {start} -> {end}: no road named {', '.join(unknown)} "
                      f"(roads: {', '.join(net.layout.roads)})")
                passed = False
                continue
            path = net.route(road_a, lane_a, road_b, lane_b)
            found = path is not None
            verdict = "PASS" if found == expect else "FAIL"
            detail = "via " + " > ".join(path) if found else "no path"
            print(f"{verdict}  route {start} -> {end}: {detail}" + ("" if expect else " (must be impossible)"))
            passed = passed and found == expect
    return passed


def check_in_carla(name, xodr):
    """Load the map with CARLA's own OpenDRIVE parser. Returns True, False, or None without carla."""
    try:
        import carla  # pylint: disable=import-outside-toplevel
    except ImportError:
        print("SKIP  carla module not found: the map was not loaded by CARLA's parser (see install-python-api)")
        return None
    try:
        carla_map = carla.Map(name, xodr)
        waypoints = carla_map.generate_waypoints(2.0)
        topology = carla_map.get_topology()
    except RuntimeError as exc:
        print(f"FAIL  CARLA could not load the map: {exc}")
        return False
    if not waypoints or not topology:
        print("FAIL  CARLA loaded the map but found no driving lanes in it")
        return False
    print(f"PASS  CARLA loads the map: {len(waypoints)} waypoints at 2 m, {len(topology)} topology edges")
    return True


def main():
    """Command line entry point."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n", maxsplit=1)[0])
    parser.add_argument("program", help="road program written with layout_dsl")
    parser.add_argument("-o", "--output", help="OpenDRIVE file to write (default: PROGRAM with .xodr)")
    parser.add_argument("--png", help="also draw the map to this image (needs matplotlib)")
    parser.add_argument("--route", nargs=2, action="append", default=[], metavar=("FROM", "TO"),
                        help="a route that must exist, each end as road:lane (lane defaults to -1)")
    parser.add_argument("--no-route", nargs=2, action="append", default=[], metavar=("FROM", "TO"),
                        help="a route that must be impossible, for example against a one-way road")
    parser.add_argument("--describe", action="append", default=[], metavar="NAME",
                        help="print the ports, lanes and geometry of a road or junction")
    parser.add_argument("--info", action="store_true", help="include informational notes in the report")
    args = parser.parse_args()

    folder = find_layout_dsl()
    if folder is None:
        print("FAIL  the layout_dsl package was not found: run this script from a ue58-dev checkout that has "
              "PythonAPI/util/layout_dsl, or export LAYOUT_DSL_DIR to that folder")
        return EXIT_SETUP
    output = args.output or os.path.splitext(args.program)[0] + ".xodr"

    net, printed, error = run_program(args.program, load_layout_dsl(folder))
    if printed.strip():
        print(printed.rstrip())
    if error:
        print(f"FAIL  {error}")
        discard_stale(output, args.png)
        return EXIT_COMPILE

    print(net.report(include_info=args.info))
    for note in net.diags.of("info"):
        if note["code"] == "overlap_check_skipped":
            print(f"WARN  overlapping roads were not checked: {note['message']}")
    open_ports = [port.label for port in net.layout.open_ports()]
    print(f"open ports (map edges): {', '.join(open_ports) if open_ports else 'none'}")
    for name in args.describe:
        try:
            print(json.dumps(net.describe(name), indent=1))
        except KeyError as exc:
            print(f"cannot describe {name}: {exc}")
    if args.png:
        try:
            print(f"picture: {net.render_to_file(args.png)}")
        except ImportError as exc:
            print(f"SKIP  no picture: {exc}")
            discard_stale(args.png)
    if net.errors:
        print(f"FAIL  {len(net.errors)} error(s): no OpenDRIVE file written. Fix them and run again.")
        discard_stale(output)
        return EXIT_COMPILE

    net.export_xodr(output)
    print(f"wrote {output}")
    with open(output, encoding="utf-8") as handle:
        loaded = check_in_carla(net.name, handle.read())
    routes_ok = check_routes(net, args.route, args.no_route)
    if loaded is False:
        return EXIT_CARLA
    return EXIT_OK if routes_ok else EXIT_ROUTE


if __name__ == "__main__":
    sys.exit(main())
