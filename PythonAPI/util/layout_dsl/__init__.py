"""
layout_dsl — compose road maps from primitives and explicit connections
=======================================================================

This compiler is the road layout DSL from the paper:

    Keshav Gupta, Seemandhar Jain, Manmohan Chandraker.
    "CARLAGen4D: A Multi-Agent Framework for Text-Driven 4D Scene Generation
    in CARLA". ICLR 2027. https://openreview.net/forum?id=HkRmyOsHE3

Please cite the paper if you use it in your research.

A map is a graph:

  * Profile   — a road cross-section: lanes left and right of the centre line,
                listed inner -> outer, each with a type and width (RHT: right lanes
                run along the road, left lanes against it).
  * Road      — a reference line (line / arc / spiral pieces, or a smooth fit
                between two poses) carrying a profile that may change along it
                (lanes appear, disappear, widen or narrow over a taper).
  * Port      — one end of a road: ``road.start`` / ``road.end``. It carries a
                pose and the lanes that cross it.
  * Joint     — two ports that continue into each other (1:1). Lanes are paired by
                where they physically are; mismatched positions, widths or types
                are reported, never silently patched.
  * Junction  — any number of ports that meet (1:many). The compiler builds the
                connecting roads (a two-way through road per opposite port pair, one
                connecting road per remaining movement) and the lane links.

``Layout.compile()`` turns the graph into OpenDRIVE (its own writer: the lane links
are exactly the ones the graph implies) and returns a report of problems addressed
by name ("joint west.end~east.start: right shoulder 2.5 m meets nothing").

Building and exporting a map needs only the standard library. The overlap and
clearance checks use shapely, and ``render_to_file`` uses matplotlib.

Coordinates: x east, y north, headings in degrees counter-clockwise from +x.

Modules:

  * profiles     lane definitions and road cross-sections
  * geometry     line, arc and spiral pieces, and fits between two poses
  * roads        the compiled road model, elevation and ports
  * diagnostics  the errors, warnings and notes of a layout
  * layout       ``Layout`` and the pose helpers
  * compiler     ``CompiledLayout``: joints, junctions, lane graph and checks
  * xodr         the OpenDRIVE writer
  * render       the top-down picture
"""
from .compiler import CompiledLayout  # what Layout.compile() returns
from .geometry import arc, line, spiral, turn
from .layout import Layout, offset_pose, pose, radial
from .profiles import LaneDef, Profile, at, one_way, two_way
from .roads import Port, RoadSpec

# The names a road program gets from ``from layout_dsl import *``.
__all__ = [
    "Layout", "Profile", "LaneDef", "Port", "RoadSpec",
    "line", "arc", "turn", "spiral", "at", "pose", "offset_pose", "radial",
    "two_way", "one_way",
]
