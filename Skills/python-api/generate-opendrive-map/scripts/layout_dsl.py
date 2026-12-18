"""
layout_dsl.py — compose road maps from primitives and explicit connections
==========================================================================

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
"""
# The classes below are one compiler split by role, so they read each other's
# private state; `type` and `id` are the OpenDRIVE attribute names of a lane.
# pylint: disable=protected-access,redefined-builtin,too-many-lines
from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union
from xml.dom import minidom

__all__ = [
    "Layout", "Profile", "LaneDef", "Port", "RoadSpec",
    "line", "arc", "turn", "spiral", "at", "pose", "offset_pose", "radial",
    "two_way", "one_way",
]

LANE_TYPES = ("driving", "shoulder", "sidewalk", "biking", "parking", "median", "border",
              "restricted", "bidirectional", "none")
_TYPE_ALIASES = {"drive": "driving", "lane": "driving", "car": "driving", "walk": "sidewalk",
                 "footpath": "sidewalk", "bike": "biking", "cycle": "biking", "park": "parking",
                 "kerb": "border", "curb": "border", "twltl": "bidirectional"}
_TRAFFIC = ("driving", "bidirectional")
_SPEED = {"motorway": 120, "trunk": 100, "rural": 90, "town": 50, "lowSpeed": 30}

TAU = 2.0 * math.pi


def _wrap(a: float) -> float:
    return (a + math.pi) % TAU - math.pi


def _deg(a: float) -> float:
    return math.degrees(a)


# ─────────────────────────────────────────────────────────────── profiles ──
class LaneDef:
    """One lane of a profile: type, width (m) and an optional tag used to pair
    lanes explicitly across a profile change ("driving 3.5 @exit")."""

    __slots__ = ("type", "width", "tag")

    def __init__(self, type: str = "driving", width: float = 3.5, tag: Optional[str] = None):
        t = _TYPE_ALIASES.get(type, type)
        if t not in LANE_TYPES:
            raise ValueError(f"unknown lane type {type!r}; use one of {', '.join(LANE_TYPES)}")
        if width < 0:
            raise ValueError(f"lane width must be >= 0 (got {width})")
        self.type, self.width, self.tag = t, float(width), tag

    def __repr__(self):
        return f"{self.type} {self.width:g}" + (f" @{self.tag}" if self.tag else "")


def _parse_lanes(spec) -> List[LaneDef]:
    if spec is None or spec == "":
        return []
    if isinstance(spec, LaneDef):
        return [spec]
    if isinstance(spec, str):
        out = []
        for part in [p.strip() for p in spec.split(",") if p.strip()]:
            m = re.fullmatch(r"([A-Za-z_]+)(?:\s+([0-9.]+))?(?:\s*[x×*]\s*(\d+))?(?:\s*@(\w+))?", part)
            if not m:
                raise ValueError(
                    f"cannot read lane {part!r}; write e.g. 'driving 3.5', 'driving 3.5 x2', 'shoulder 2 @hard'")
            typ, w, n, tag = m.group(1), m.group(2), m.group(3), m.group(4)
            if w is None:
                w = {"sidewalk": 2.0, "shoulder": 2.0, "biking": 1.8, "parking": 2.5, "median": 2.0, "border": 0.5}.get(
                    _TYPE_ALIASES.get(typ, typ), 3.5)
            for _ in range(int(n or 1)):
                out.append(LaneDef(typ, float(w), tag))
        return out
    out = []
    for item in spec:
        if isinstance(item, LaneDef):
            out.append(item)
        elif isinstance(item, str):
            out.extend(_parse_lanes(item))
        else:
            out.append(LaneDef(*item))
    return out


class Profile:
    """A cross-section. ``left`` / ``right`` list lanes from the centre line outward,
    as 'type width [xN] [@tag]' strings or LaneDef objects. Right lanes carry traffic
    along the road, left lanes against it. ``offset`` shifts the whole cross-section
    to the left of the reference line (m)."""

    def __init__(self, left: Any = "", right: Any = "", offset: float = 0.0):
        self.left = _parse_lanes(left)
        self.right = _parse_lanes(right)
        self.offset = float(offset)
        if not (self.left or self.right):
            raise ValueError("a profile needs at least one lane")

    def flipped(self) -> "Profile":
        """The same cross-section seen from the other end of the road."""
        p = Profile.__new__(Profile)
        p.left, p.right, p.offset = list(self.right), list(self.left), -self.offset
        return p

    def width(self) -> float:
        return sum(l.width for l in self.left + self.right)

    def __repr__(self):
        return f"Profile(left={self.left}, right={self.right}" + (
            f", offset={self.offset:g}" if self.offset else "") + ")"


def two_way(lanes: int = 1, width: float = 3.5, *, lanes_left: Optional[int] = None,
            shoulder: float = 0.0, sidewalk: float = 0.0, median: float = 0.0) -> Profile:
    """Two-way street: ``lanes`` each way (``lanes_left`` for the opposing side),
    optional shoulder / sidewalk width on both edges and a central median."""
    nl = lanes if lanes_left is None else lanes_left

    def side(n):
        s = ([LaneDef("median", median / 2.0)] if median else []) + [LaneDef("driving", width) for _ in range(n)]
        s += [LaneDef("shoulder", shoulder)] if shoulder else []
        s += [LaneDef("sidewalk", sidewalk)] if sidewalk else []
        return s
    return Profile(left=side(nl), right=side(lanes))


def one_way(lanes: int = 1, width: float = 3.5, *, shoulder_right: float = 0.0, shoulder_left: float = 0.0,
            sidewalk_right: float = 0.0, sidewalk_left: float = 0.0) -> Profile:
    """One-way carriageway along the road; the reference line is its left edge."""
    right = [LaneDef("driving", width) for _ in range(lanes)]
    right += [LaneDef("shoulder", shoulder_right)] if shoulder_right else []
    right += [LaneDef("sidewalk", sidewalk_right)] if sidewalk_right else []
    left = [LaneDef("shoulder", shoulder_left)] if shoulder_left else []
    left += [LaneDef("sidewalk", sidewalk_left)] if sidewalk_left else []
    return Profile(left=left, right=right)


def at(s: Union[float, str], profile: Profile, taper: float = 0.0) -> Tuple:
    """Profile change: the road has ``profile`` from ``s`` on, reached by a smooth
    width change over the ``taper`` metres BEFORE ``s``. Negative ``s`` counts from
    the road end (at(-40, p, 30): p holds for the last 40 m, tapered over 30 m)."""
    return ("at", s, profile, float(taper))


# ─────────────────────────────────────────────────────────────── geometry ──
class Seg:
    __slots__ = ("kind", "length", "k0", "k1")

    def __init__(self, kind: str, length: float, k0: float = 0.0, k1: float = 0.0):
        if length <= 0:
            raise ValueError(f"{kind} length must be > 0 (got {length})")
        self.kind, self.length, self.k0, self.k1 = kind, float(length), float(k0), float(k1)

    def __repr__(self):
        if self.kind == "line":
            return f"line({self.length:.1f})"
        if self.kind == "arc":
            return f"arc({self.length:.1f}, radius={1.0 / self.k0:.1f})"
        return f"spiral({self.length:.1f}, k {self.k0:.4f}->{self.k1:.4f})"


def _k(radius: Optional[float]) -> float:
    return 0.0 if radius in (None, 0) or math.isinf(radius) else 1.0 / float(radius)


def line(length: float) -> Seg:
    """Straight piece."""
    return Seg("line", length)


def arc(length: float, radius: float) -> Seg:
    """Constant-curvature piece; radius > 0 bends left, < 0 bends right."""
    return Seg("arc", length, _k(radius), _k(radius))


def turn(radius: float, angle_deg: float) -> Seg:
    """Arc turning ``angle_deg`` (positive = left) at ``abs(radius)``."""
    r = abs(float(radius))
    return Seg("arc", r * abs(math.radians(angle_deg)),
               math.copysign(1.0 / r, angle_deg), math.copysign(1.0 / r, angle_deg))


def spiral(length: float, start_radius: Optional[float] = None, end_radius: Optional[float] = None) -> Seg:
    """Clothoid: curvature changes linearly from 1/start_radius to 1/end_radius
    (None = straight). Use between a line and an arc for a smooth curve entry."""
    return Seg("spiral", length, _k(start_radius), _k(end_radius))


def _advance(x, y, h, seg: Seg, s: float):
    if seg.kind == "line" or (seg.kind == "arc" and abs(seg.k0) < 1e-12):
        return x + math.cos(h) * s, y + math.sin(h) * s, h
    if seg.kind == "arc":
        k = seg.k0
        h1 = h + k * s
        return x + (math.sin(h1) - math.sin(h)) / k, y - (math.cos(h1) - math.cos(h)) / k, h1
    dk = (seg.k1 - seg.k0) / seg.length
    n = max(8, int(s / 0.25) * 2 + 2)
    du = s / n
    sx = sy = 0.0
    for i in range(n + 1):
        u = i * du
        hu = h + seg.k0 * u + 0.5 * dk * u * u
        wgt = 1 if i in (0, n) else (4 if i % 2 else 2)
        sx += wgt * math.cos(hu)
        sy += wgt * math.sin(hu)
    return x + sx * du / 3.0, y + sy * du / 3.0, h + seg.k0 * s + 0.5 * dk * s * s


class RefLine:
    def __init__(self, x: float, y: float, hdg: float, segs: List[Seg]):
        self.segs = list(segs)
        self.starts = []
        s = 0.0
        for sg in self.segs:
            self.starts.append((s, x, y, hdg))
            x, y, hdg = _advance(x, y, hdg, sg, sg.length)
            s += sg.length
        self.length = s
        self.end = (x, y, hdg)

    def pose(self, s: float):
        s = min(max(s, 0.0), self.length)
        for (s0, x, y, h), sg in zip(reversed(self.starts), reversed(self.segs)):
            if s >= s0 - 1e-9:
                return _advance(x, y, h, sg, s - s0)
        s0, x, y, h = self.starts[0]
        return x, y, h

    def point(self, s: float, t: float):
        x, y, h = self.pose(s)
        return x - math.sin(h) * t, y + math.cos(h) * t

    def samples(self, step: float = 1.0) -> List[float]:
        n = max(2, int(math.ceil(self.length / step)) + 1)
        return [self.length * i / (n - 1) for i in range(n)]

    def max_curvature(self) -> float:
        return max([max(abs(s.k0), abs(s.k1)) for s in self.segs] + [0.0])


def _fit_arc(ax, ay, ah, bx, by):
    """Arc leaving (ax, ay) with heading ah that passes through (bx, by):
    (curvature, length, end heading). Curvature 0 means a straight line."""
    chord = math.hypot(bx - ax, by - ay)
    if chord < 1e-6:
        return 0.0, 0.0, ah
    tx, ty = math.cos(ah), math.sin(ah)
    nx, ny = -ty, tx
    mx, my = (ax + bx) / 2.0, (ay + by) / 2.0
    bbx, bby = -(by - ay), bx - ax
    det = nx * bby - ny * bbx
    if abs(det) < 1e-9:
        return 0.0, chord, math.atan2(by - ay, bx - ax)
    t = ((mx - ax) * bby - bbx * (my - ay)) / det
    cx, cy = ax + t * nx, ay + t * ny
    radius = math.hypot(cx - ax, cy - ay)
    if radius < 1e-6:
        return 0.0, chord, math.atan2(by - ay, bx - ax)
    cross = tx * (cy - ay) - ty * (cx - ax)
    signed = radius if cross > 0 else -radius
    a0, a1 = math.atan2(ay - cy, ax - cx), math.atan2(by - cy, bx - cx)
    sweep = (a1 - a0) % (2 * math.pi) if signed > 0 else -((a0 - a1) % (2 * math.pi))
    return 1.0 / signed, abs(signed * sweep), ah + sweep


def _biarc(px, py, h0, qx, qy, h1) -> List[Tuple[float, float]]:
    """Tangent-continuous reference line from (px, py) heading h0 to (qx, qy)
    heading h1, as (curvature, length) pieces: two circular arcs, or a line
    when the poses are already aligned."""
    t0x, t0y, t1x, t1y = math.cos(h0), math.sin(h0), math.cos(h1), math.sin(h1)
    vx, vy = qx - px, qy - py
    chord = math.hypot(vx, vy)
    spread = 2.0 * (1.0 - (t0x * t1x + t0y * t1y))
    jx = jy = None
    if spread < 1e-6:
        if abs(vx * (-t0y) + vy * t0x) < 0.05:
            return [(0.0, chord)]
        jx, jy = (px + qx) / 2.0, (py + qy) / 2.0
    else:
        vt = vx * (t0x + t1x) + vy * (t0y + t1y)
        disc = vt * vt + spread * (vx * vx + vy * vy)
        if disc >= 0:
            d = (-vt + math.sqrt(disc)) / spread
            if d > 1e-3:
                jx = ((px + d * t0x) + (qx - d * t1x)) / 2.0
                jy = ((py + d * t0y) + (qy - d * t1y)) / 2.0
    if jx is None:
        c, length, _ = _fit_arc(px, py, h0, qx, qy)
        return [(c, length)] if abs(c) > 1e-9 else [(0.0, chord)]
    c1, l1, hj = _fit_arc(px, py, h0, jx, jy)
    c2, l2, _ = _fit_arc(jx, jy, hj, qx, qy)
    return [(c1, l1), (c2, l2)]


def _fit(p0, p1) -> List[Seg]:
    """Tangent-continuous fit between poses (x, y, hdg_rad) with a biarc."""
    out = []
    for curvature, length in _biarc(p0[0], p0[1], p0[2], p1[0], p1[1], p1[2]):
        if length <= 1e-6:
            continue
        if abs(curvature) > 1e-9:
            out.append(Seg("arc", length, curvature, curvature))
        else:
            out.append(Seg("line", length))
    if not out:
        out = [Seg("line", max(0.1, math.hypot(p1[0] - p0[0], p1[1] - p0[1])))]
    return out


def pose(x: float, y: float, heading_deg: float) -> Tuple[float, float, float]:
    """A pose (x, y, heading in degrees)."""
    return (float(x), float(y), float(heading_deg))


def offset_pose(p, ahead: float = 0.0, left: float = 0.0, turn_deg: float = 0.0) -> Tuple[float, float, float]:
    """Move a pose (or a Port's outward pose) ``ahead`` along its heading and
    ``left`` sideways, then rotate it by ``turn_deg``."""
    x, y, h = p.pose if isinstance(p, Port) else p
    r = math.radians(h)
    return (x + math.cos(r) * ahead - math.sin(r) * left, y + math.sin(r) * ahead + math.cos(r) * left, h + turn_deg)


def radial(cx: float, cy: float, bearing_deg: float, distance: float,
           facing: str = "out") -> Tuple[float, float, float]:
    """Pose ``distance`` from (cx, cy) along ``bearing_deg``, heading away from the
    centre (facing='out': a road STARTING at a junction) or toward it ('in': a road
    ENDING at a junction)."""
    b = math.radians(bearing_deg)
    h = bearing_deg if facing == "out" else bearing_deg + 180.0
    return (cx + math.cos(b) * distance, cy + math.sin(b) * distance, h)


# ─────────────────────────────────────────────────────── compiled model ────
MIN_CLEARANCE = 4.5      # m between the surfaces of two roads that cross at different heights
GRADE_WARN, GRADE_ERROR = 0.08, 0.15


def _z_knots(z, length):
    """Elevation spec -> sorted [(s, z)] knots from 0 to length. Between knots the height
    eases with zero slope at every knot (flat top / flat bottom), so chained roads meet
    level. Accepts None, a number, (z_start, z_end) or [(s, z), ...] (negative s from the end)."""
    if z is None:
        z = 0.0
    if isinstance(z, (int, float)):
        return [(0.0, float(z)), (length, float(z))]
    z = list(z)
    if len(z) == 2 and all(isinstance(v, (int, float)) for v in z):
        return [(0.0, float(z[0])), (length, float(z[1]))]
    knots = []
    for item in z:
        sk, zk = item
        sk = length if sk == "end" else float(sk)
        if sk < 0:
            sk = length + sk
        knots.append((min(max(sk, 0.0), length), float(zk)))
    knots.sort()
    if knots[0][0] > 1e-6:
        knots.insert(0, (0.0, knots[0][1]))
    if knots[-1][0] < length - 1e-6:
        knots.append((length, knots[-1][1]))
    else:
        knots[-1] = (length, knots[-1][1])
    return knots


def _z_eval(knots, s):
    for (s0, z0), (s1, z1) in zip(knots, knots[1:]):
        if s <= s1 + 1e-9 or (s1, z1) == knots[-1]:
            L = s1 - s0
            if L < 1e-9:
                return z1, 0.0
            t = min(max((s - s0) / L, 0.0), 1.0)
            return z0 + (z1 - z0) * (3 * t * t - 2 * t ** 3), (z1 - z0) * (6 * t - 6 * t * t) / L
    return knots[-1][1], 0.0


def _cubic(w0: float, w1: float, L: float) -> Tuple[float, float, float, float]:
    if L < 1e-6:
        return (w1, 0.0, 0.0, 0.0)
    dw = w1 - w0
    return (w0, 0.0, 3.0 * dw / L ** 2, -2.0 * dw / L ** 3)


def _ev(p, ds):
    return p[0] + p[1] * ds + p[2] * ds * ds + p[3] * ds ** 3


class CLane:
    __slots__ = ("type", "poly", "tag", "pred", "succ", "id")

    def __init__(self, type, poly, tag=None):
        self.type, self.poly, self.tag = type, poly, tag
        self.pred = self.succ = None       # intra-road neighbour lane id
        self.id = 0


class CSection:
    def __init__(self, s0, left, right, offset):
        self.s0, self.left, self.right, self.offset = s0, left, right, offset
        self._entries: Dict[str, Any] = {}
        for i, l in enumerate(right):
            l.id = -(i + 1)
        for i, l in enumerate(left):
            l.id = i + 1

    def lane(self, lid):
        side = self.right if lid < 0 else self.left
        k = abs(lid) - 1
        return side[k] if 0 <= k < len(side) else None

    def lanes(self):
        return self.left + self.right


class CRoad:
    def __init__(self, name, ref: RefLine, sections: List[CSection], *, road_type="town", speed=None,
                 junction=None, z=(0.0, 0.0), kind="road"):
        self.name, self.ref, self.sections = name, ref, sections
        self.length = ref.length
        self.road_type, self.speed = road_type, speed or _SPEED.get(road_type, 50)
        self.junction, self.kind = junction, kind
        self.z = _z_knots(z, ref.length)
        self.xid = 0
        # road-level links: {"start"/"end": ("road"|"junction", name, contact)}
        self.link: Dict[str, Tuple[str, str, Optional[str]]] = {}
        # cross-road lane links: {"start"/"end": {lane_id: other_lane_id}}
        self.lane_link: Dict[str, Dict[int, int]] = {"start": {}, "end": {}}

    def sec_at(self, s):
        k = 0
        for i, sec in enumerate(self.sections):
            if s >= sec.s0 - 1e-9:
                k = i
        return k

    def lane_edges(self, s, sec_idx=None):
        """[(section, lane, t_inner, t_outer)] at s (t: left of the reference line)."""
        k = self.sec_at(s) if sec_idx is None else sec_idx
        sec = self.sections[k]
        ds = s - sec.s0
        o = _ev(sec.offset, ds)
        out = []
        t = o
        for l in sec.right:
            w = max(0.0, _ev(l.poly, ds))
            out.append((k, l, t, t - w))
            t -= w
        t = o
        for l in sec.left:
            w = max(0.0, _ev(l.poly, ds))
            out.append((k, l, t, t + w))
            t += w
        return out

    def z_at(self, s):
        return _z_eval(self.z, s)[0]

    def grade_at(self, s):
        return _z_eval(self.z, s)[1]

    def max_grade(self):
        return max([1.5 * abs(z1 - z0) / (s1 - s0)
                    for (s0, z0), (s1, z1) in zip(self.z, self.z[1:]) if s1 > s0] + [0.0])


# ──────────────────────────────────────────────────────────────── ports ────
class PortLane:
    __slots__ = ("id", "type", "lo", "hi", "width", "flow", "index", "tag")

    def __init__(self, id, type, lo, hi, flow, index, tag):
        self.id, self.type, self.lo, self.hi = id, type, lo, hi
        self.width = hi - lo
        self.flow, self.index, self.tag = flow, index, tag

    def __repr__(self):
        return f"lane {self.id:+d} {self.type} {self.width:.2f}m [{self.lo:+.2f},{self.hi:+.2f}] {self.flow}"


class Port:
    """One end of a road. ``pose`` is (x, y, heading_deg) pointing OUT of the road."""

    def __init__(self, road: "RoadSpec", which: str):
        self.road, self.which = road, which

    @property
    def label(self):
        return f"{self.road.name}.{self.which}"

    @property
    def pose(self):
        r = self.road.ref
        if self.which == "end":
            x, y, h = r.end
            return (x, y, _deg(h))
        x, y, h = r.pose(0.0)
        return (x, y, _deg(h) + 180.0)

    @property
    def profile(self) -> Profile:
        """Cross-section at this end, oriented as seen when LEAVING the road here
        (right lanes = lanes flowing out through the port)."""
        return self.road._end_profile(self.which)

    def lanes(self) -> List[PortLane]:
        """Lanes crossing the port, with lateral intervals in the outward frame
        (positive = left of the outward heading) and flow 'out' / 'in'."""
        return self.road._port_lanes(self.which)

    def __repr__(self):
        x, y, h = self.pose
        return f"<Port {self.label} at ({x:.1f}, {y:.1f}) facing {h % 360:.0f}°>"


# ─────────────────────────────────────────────────────────────── roads ─────
def _match(A: List, B: List) -> List[Tuple[int, int]]:
    """Monotone pairing of two lane lists (inner -> outer): tags pair with equal tags,
    otherwise equal types; the innermost candidates are preferred."""
    n, m = len(A), len(B)

    def eq(a, b):
        if a.type != b.type:
            return False
        if a.tag or b.tag:
            return a.tag == b.tag
        return True
    dp = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            dp[i][j] = dp[i + 1][j + 1] + 1 if eq(A[i], B[j]) else max(dp[i + 1][j], dp[i][j + 1])
    i = j = 0
    out = []
    while i < n and j < m:
        if eq(A[i], B[j]) and dp[i][j] == dp[i + 1][j + 1] + 1:
            out.append((i, j))
            i += 1
            j += 1
        elif dp[i + 1][j] >= dp[i][j + 1]:
            i += 1
        else:
            j += 1
    return out


def _union(A: List, B: List, pairs) -> List[Tuple[Optional[int], Optional[int]]]:
    out, pi, pj = [], 0, 0
    for (i, j) in list(pairs) + [(len(A), len(B))]:
        while pi < i:
            out.append((pi, None))
            pi += 1
        while pj < j:
            out.append((None, pj))
            pj += 1
        if i < len(A):
            out.append((i, j))
            pi, pj = i + 1, j + 1
    return out


def _fallback_neighbour(entries, k, other_idx, types):
    """Index (in the other list) a traffic lane without a partner merges into /
    diverges from: its nearest inner partnered traffic lane, else the nearest outer."""
    order = list(range(k - 1, -1, -1)) + list(range(k + 1, len(entries)))
    for q in order:
        idx = other_idx(entries[q])
        if idx is not None and types[q] in _TRAFFIC:
            return idx
    return None


class RoadSpec:
    """A road in a Layout (created with Layout.road)."""

    def __init__(self, layout, name, ref: RefLine, schedule, road_type, speed, z):
        self.layout, self.name, self.ref = layout, name, ref
        self.schedule, self.road_type, self.speed, self.z = schedule, road_type, speed, z
        self.start, self.end = Port(self, "start"), Port(self, "end")
        self._compiled: Optional[CRoad] = None
        self._compiled = self._build()

    # schedule -> sections
    def _build(self) -> CRoad:
        L = self.ref.length
        diags = self.layout._diags
        sched = []
        for item in self.schedule:
            _, s, prof, tp = item
            s = L if s == "end" else float(s)
            if s < 0:
                s = L + s
            sched.append((s, prof, tp))
        sched.sort(key=lambda e: e[0])
        if not sched or sched[0][0] > 1e-6:
            raise ValueError(f"road {self.name}: the profile schedule must start at s=0")
        p0 = sched[0][1]
        secs = [self._const(0.0, p0)]
        prev_s, prev_p = 0.0, p0
        def off_end(x):
            # CARLA steps a lane from its section start to the road end; if that distance is a
            # multiple of the step, next_until_lane_end asserts (see Layout.road). at(-30, ...)
            # makes exactly that, so keep section starts off 0.25 m multiples from the end.
            return x - 0.0071 if abs((L - x) * 4.0 - round((L - x) * 4.0)) < 1e-6 else x

        for s, prof, tp in sched[1:]:
            s = off_end(s)
            a = off_end(s - tp)
            where = f"road {self.name}"
            if a < prev_s + 0.5 - 1e-6:
                diags.error(where, "profile_schedule",
                            f"profile change at s={s:.1f} with taper {tp:.1f} starts before the previous change ends "
                            f"(s={prev_s:.1f}); space them out or shorten the taper")
                a = min(prev_s + 0.5, s)
            if s > L - 1.0 + 1e-6:
                diags.error(where, "profile_schedule",
                            f"profile change must finish at least 1 m before the road end (s={s:.1f}, length "
                            f"{L:.1f}); give the next road the new profile instead, or end the change earlier")
                continue
            if tp > 1e-6:
                un = self._taper(a, s - a, prev_p, prof)
                self._link(secs[-1], un, "prev")
                secs.append(un)
                nxt = self._const(s, prof)
                self._link(un, nxt, "next")
                secs.append(nxt)
            else:
                nxt = self._const(s, prof)
                self._link_direct(secs[-1], nxt, prev_p, prof, where, s)
                secs.append(nxt)
            prev_s, prev_p = s, prof
        cr = CRoad(self.name, self.ref, secs, road_type=self.road_type, speed=self.speed, z=self.z)
        g = cr.max_grade()
        if g > GRADE_ERROR:
            diags.error(f"road {self.name}", "grade",
                        f"grade reaches {g * 100:.0f}% (limit {GRADE_ERROR * 100:.0f}%); lengthen the climb — rise ÷ "
                        f"run × 1.5 is the peak grade of an eased climb")
        elif g > GRADE_WARN:
            diags.warn(f"road {self.name}", "grade",
                       f"grade reaches {g * 100:.0f}% (comfortable ≤ {GRADE_WARN * 100:.0f}%)")
        for (s0, z0), (s1, z1) in zip(cr.z, cr.z[1:]):
            if s1 - s0 < 1.0 and abs(z1 - z0) > 0.05:
                diags.error(f"road {self.name}", "elevation_knots",
                            f"height changes {z0:g}→{z1:g} m within {s1 - s0:.2f} m (s={s0:.1f}); space elevation "
                            f"points out")
        return cr

    @staticmethod
    def _const(s0, p: Profile) -> CSection:
        return CSection(s0, [CLane(l.type, (l.width, 0, 0, 0), l.tag) for l in p.left],
                        [CLane(l.type, (l.width, 0, 0, 0), l.tag) for l in p.right], (p.offset, 0, 0, 0))

    @staticmethod
    def _taper(s0, length, P: Profile, Q: Profile) -> CSection:
        sides = {}
        for side in ("left", "right"):
            A, B = getattr(P, side), getattr(Q, side)
            ent = _union(A, B, _match(A, B))
            lanes = []
            for i, j in ent:
                src = A[i] if i is not None else B[j]
                w0 = A[i].width if i is not None else 0.0
                w1 = B[j].width if j is not None else 0.0
                cl = CLane(src.type, _cubic(w0, w1, length), src.tag)
                cl.pred, cl.succ = i, j            # list indices for now
                lanes.append(cl)
            sides[side] = (lanes, ent)
        sec = CSection(s0, sides["left"][0], sides["right"][0], _cubic(P.offset, Q.offset, length))
        sec._entries = {"left": sides["left"][1], "right": sides["right"][1]}
        return sec

    @staticmethod
    def _link(a: CSection, b: CSection, mode):
        """Wire lane links between a constant section and a taper section (mode
        'prev': a is constant, b the taper) or taper -> constant ('next')."""
        tap = b if mode == "prev" else a
        for side in ("left", "right"):
            ent = tap._entries[side]
            lanes = getattr(tap, side)
            types = [l.type for l in lanes]
            const = getattr(a if mode == "prev" else b, side)
            sgn = -1 if side == "right" else 1
            for k, (i, j) in enumerate(ent):
                idx = i if mode == "prev" else j
                # a lane that narrows to nothing in its travel direction merges into its
                # neighbour; a lane that only begins needs no feeder
                exit_side = (mode == "prev") == (side == "left")
                if idx is None and types[k] in _TRAFFIC and exit_side:
                    idx = _fallback_neighbour(ent, k, (lambda e: e[0]) if mode == "prev" else (lambda e: e[1]), types)
                if mode == "prev":
                    lanes[k].pred = sgn * (idx + 1) if idx is not None else None
                else:
                    lanes[k].succ = sgn * (idx + 1) if idx is not None else None
            # constant side points back at the taper entries
            for k, (i, j) in enumerate(ent):
                idx = i if mode == "prev" else j
                if idx is not None:
                    if mode == "prev":
                        const[idx].succ = sgn * (k + 1)
                    else:
                        const[idx].pred = sgn * (k + 1)

    def _link_direct(self, a: CSection, b: CSection, P, Q, where, s):
        diags = self.layout._diags
        for side in ("left", "right"):
            A, B = getattr(P, side), getattr(Q, side)
            pairs = _match(A, B)
            sgn = -1 if side == "right" else 1
            got_a = {i for i, _ in pairs}
            got_b = {j for _, j in pairs}
            for i, j in pairs:
                getattr(a, side)[i].succ = sgn * (j + 1)
                getattr(b, side)[j].pred = sgn * (i + 1)
                if abs(A[i].width - B[j].width) > 0.1:
                    diags.warn(
                        where, "width_step",
                            f"{side} {A[i].type} lane changes width {A[i].width:g}→{B[j].width:g} m abruptly at "
                            f"s={s:.1f}; add a taper")
            for i, l in enumerate(A):
                if i not in got_a:
                    diags.warn(where, "lane_ends_abruptly",
                               f"{side} {l.type} lane {i + 1} ends abruptly at s={s:.1f}; add a taper so it narrows "
                               f"to 0")
            for j, l in enumerate(B):
                if j not in got_b:
                    diags.warn(where, "lane_starts_abruptly",
                               f"{side} {l.type} lane {j + 1} starts abruptly at s={s:.1f}; add a taper so it widens "
                               f"from 0")
            if abs(P.offset - Q.offset) > 0.1:
                diags.warn(where, "offset_step",
                           f"lateral offset jumps {P.offset:g}→{Q.offset:g} m at s={s:.1f}; add a taper")

    # ports
    def _end_section(self, which):
        c = self._compiled
        return (len(c.sections) - 1) if which == "end" else 0

    def _port_lanes(self, which) -> List[PortLane]:
        c = self._compiled
        s = c.length if which == "end" else 0.0
        out = []
        for _k, l, ti, to in c.lane_edges(s, self._end_section(which)):
            lo, hi = min(ti, to), max(ti, to)
            if which == "start":
                lo, hi = -hi, -lo
            if hi - lo < 0.05:
                continue
            exiting = (l.id < 0) == (which == "end")
            out.append(PortLane(l.id, l.type, lo, hi, "out" if exiting else "in", abs(l.id) - 1, l.tag))
        return out

    def _end_profile(self, which) -> Profile:
        c = self._compiled
        s = c.length if which == "end" else 0.0
        sec = c.sections[self._end_section(which)]
        ds = s - sec.s0
        left = [LaneDef(l.type, max(0.0, _ev(l.poly, ds)), l.tag) for l in sec.left]
        right = [LaneDef(l.type, max(0.0, _ev(l.poly, ds)), l.tag) for l in sec.right]
        left = [l for l in left if l.width > 0.05]
        right = [l for l in right if l.width > 0.05]
        p = Profile.__new__(Profile)
        p.left, p.right, p.offset = left, right, _ev(sec.offset, ds)
        return p if which == "end" else p.flipped()

    def __repr__(self):
        return f"<Road {self.name} length {self.ref.length:.1f} m>"


# ─────────────────────────────────────────────────────────── diagnostics ───
class Diagnostics:
    def __init__(self):
        self.items: List[Dict[str, str]] = []

    def _add(self, sev, where, code, msg):
        self.items.append({"severity": sev, "where": where, "code": code, "message": msg})

    def error(self, where, code, msg):
        self._add("error", where, code, msg)

    def warn(self, where, code, msg):
        self._add("warning", where, code, msg)

    def info(self, where, code, msg):
        self._add("info", where, code, msg)

    def of(self, sev):
        return [d for d in self.items if d["severity"] == sev]


# ─────────────────────────────────────────────────────────────── layout ────
class Layout:
    """A road map as primitives plus explicit connections. See module docstring."""

    def __init__(self, name: str = "layout"):
        self.name = name
        self.roads: Dict[str, RoadSpec] = {}
        self.joints: List[Dict[str, Any]] = []
        self.junctions: List[Dict[str, Any]] = []
        self._diags = Diagnostics()
        self._port_use: Dict[str, str] = {}

    # ── primitives ───────────────────────────────────────────────────────
    def road(self, name: str, start, geometry: Optional[Sequence[Seg]] = None, end=None, *,
             profile: Any = None, road_type: str = "town", speed: Optional[float] = None,
             z: Optional[Tuple[float, float]] = None, join: bool = True) -> RoadSpec:
        """Add a road.

        start    : pose (x, y, heading_deg) or a Port — starting at a port continues
                   out of it (and joins it unless join=False).
        geometry : list of line()/arc()/turn()/spiral() pieces. Omit it and give
                   ``end`` to fit a smooth curve.
        end      : pose (x, y, ARRIVING heading_deg) or a Port to run into (joined
                   unless join=False). With geometry, only used as a check.
        profile  : a Profile, or [at(0, P0), at(s1, P1, taper), ...]. When starting
                   at a port it defaults to that port's cross-section.
        z        : elevation: a number, (z_start, z_end), or [(s, z), ...] knots (negative s
                   counts from the end). Height eases between knots with a level tangent at
                   each, so [(0, 0), (60, 6), (-60, 6), ("end", 0)] is a flat-topped bridge.
                   Default: the height of the port the road starts at / runs into.
        """
        if not re.fullmatch(r"[A-Za-z0-9_\-]+", name or ""):
            raise ValueError(f"road name {name!r}: use letters, digits, _ or -")
        if name in self.roads:
            raise ValueError(f"road {name!r} already exists")
        start_port = start if isinstance(start, Port) else None
        end_port = end if isinstance(end, Port) else None
        if start_port is not None:
            sx, sy, sh = start_port.pose
        else:
            sx, sy, sh = start
        h0 = math.radians(sh)
        target = None
        if end is not None:
            ex, ey, eh = end_port.pose if end_port else end
            if end_port:
                eh = eh + 180.0
            target = (ex, ey, math.radians(eh))
        if geometry:
            segs = list(geometry)
        elif target is not None:
            segs = _fit((sx, sy, h0), target)
        else:
            raise ValueError(f"road {name}: give geometry pieces or an end pose/port to fit to")
        ref = RefLine(sx, sy, h0, segs)
        if abs(ref.length * 4.0 - round(ref.length * 4.0)) < 1e-6:
            # CARLA 0.9.15 waypoint stepping lands exactly on the end of a road whose
            # length is a multiple of the step: next_until_lane_end then asserts
            # (distance > 0.0) on multi-section roads and reports open ends as dead
            # ends (140 m fails, 140.37 m does not). 1.4 cm longer avoids both.
            last = segs[-1]
            segs = segs[:-1] + [Seg(last.kind, last.length + 0.0137, last.k0,
                                    last.k1 if last.kind != "spiral" else
                                    last.k0 + (last.k1 - last.k0) * (last.length + 0.0137) / last.length)]
            ref = RefLine(sx, sy, h0, segs)
        if profile is None:
            if start_port is not None:
                profile = start_port.profile
            elif end_port is not None:
                profile = end_port.profile.flipped()
            else:
                raise ValueError(f"road {name}: needs a profile")
        sched = [("at", 0.0, profile, 0.0)] if isinstance(profile, Profile) else list(profile)
        if z is None and (start_port is not None or end_port is not None):
            zs = CompiledLayout._zport(start_port) if start_port is not None else None
            ze = CompiledLayout._zport(end_port) if end_port is not None else None
            z = (zs if zs is not None else ze, ze if ze is not None else zs)
        rs = RoadSpec(self, name, ref, sched, road_type, speed, z)
        self.roads[name] = rs
        if geometry and target is not None:
            gx, gy, gh = ref.end
            if math.hypot(gx - target[0], gy - target[1]) > 0.05 or abs(_wrap(gh - target[2])) > math.radians(0.5):
                self._diags.error(
                    f"road {name}", "geometry_end",
                        f"geometry ends at ({gx:.2f}, {gy:.2f}) heading {_deg(gh):.1f}°, but end asks for "
                        f"({target[0]:.2f}, {target[1]:.2f}) heading {_deg(target[2]):.1f}°; drop geometry to fit a "
                        f"curve, or fix the pieces")
        chord = math.hypot(ref.end[0] - sx, ref.end[1] - sy)
        if not geometry and ref.length > 2.5 * chord + 5:
            self._diags.warn(
                f"road {name}", "loopy_fit",
                    f"fitted curve is {ref.length:.0f} m for a {chord:.0f} m chord — the end pose probably faces the "
                    f"wrong way")
        if ref.max_curvature() > 1 / 6.0:
            self._diags.warn(f"road {name}", "tight_radius",
                             f"radius {1 / ref.max_curvature():.1f} m is very tight for a road")
        if join and start_port is not None:
            self.join(start_port, rs.start)
        if join and end_port is not None:
            self.join(rs.end, end_port)
        return rs

    def join(self, a: Port, b: Port, lanes: Optional[Dict[int, int]] = None, tol: float = 0.05) -> None:
        """Continue port ``a`` into port ``b`` (1:1). Lanes are paired by position
        and type; ``lanes={a_lane_id: b_lane_id}`` overrides the pairing."""
        for p in (a, b):
            self._claim(p, f"joint {a.label}~{b.label}")
        self.joints.append({"a": a, "b": b, "lanes": dict(lanes or {}), "tol": tol})

    def junction(self, name: str, ports: Sequence[Port], *, through: Any = "auto", movements: Any = "auto",
                 forbid: Sequence[Tuple[Port, Port]] = (), turn_lanes: int = 1, carry_edges: Any = "auto",
                 allow_uturns: bool = False) -> None:
        """Ports that meet at one junction.

        through     : "auto" (mutually best-aligned opposite ports) or a list of
                      (port, port) pairs that get a two-way through road.
        movements   : "auto" (every pair except U-turns and ``forbid``) or a list of
                      (from_port, to_port) or (from_port, to_port, n_lanes).
        turn_lanes  : lanes per turning movement.
        carry_edges : carry shoulders/sidewalks through the junction. "auto" = only
                      when no movement turns more than 35° (merges and diverges).
        """
        if len(ports) < 2:
            raise ValueError(f"junction {name}: needs at least 2 ports")
        for p in ports:
            self._claim(p, f"junction {name}")
        self.junctions.append({"name": name, "ports": list(ports), "through": through, "movements": movements,
                               "forbid": list(forbid), "turn_lanes": int(turn_lanes), "carry_edges": carry_edges,
                               "allow_uturns": allow_uturns})

    def _claim(self, p: Port, what: str):
        if not isinstance(p, Port):
            raise TypeError(f"{what}: expected a Port (road.start / road.end), got {p!r}")
        if p.label in self._port_use:
            self._diags.error(
                p.label, "port_reused",
                    f"port {p.label} is used by both {self._port_use[p.label]} and {what}; a port can meet only one "
                    f"joint or junction")
        else:
            self._port_use[p.label] = what

    def open_ports(self) -> List[Port]:
        return [p for r in self.roads.values() for p in (r.start, r.end) if p.label not in self._port_use]

    # ── compile ──────────────────────────────────────────────────────────
    def compile(self) -> "CompiledLayout":
        return CompiledLayout(self)


# ─────────────────────────────────────────────────────── compiled layout ───
class CompiledLayout:
    def __init__(self, layout: Layout):
        self.layout = layout
        self.name = layout.name
        self.diags = Diagnostics()
        self.diags.items = list(layout._diags.items)
        self.croads: Dict[str, CRoad] = {}
        for rs in layout.roads.values():
            rs._compiled.link, rs._compiled.lane_link = {}, {"start": {}, "end": {}}
            self.croads[rs.name] = rs._compiled
        self.jconn: Dict[str, List[Tuple[str, str, str, List[Tuple[int, int]]]]] = {}
        self.jroads: Dict[str, List[str]] = {}
        self.edges: Dict[Tuple[str, int, int], set] = {}
        self._joints()
        for j in layout.junctions:
            self._junction(j)
        self._lane_graph()
        self._open_ports()
        self._overlaps()

    # ── joints ───────────────────────────────────────────────────────────
    def _joints(self):
        D = self.diags
        for jt in self.layout.joints:
            a, b = jt["a"], jt["b"]
            where = f"joint {a.label}~{b.label}"
            ax, ay, ah = a.pose
            bx, by, bh = b.pose
            gap = math.hypot(ax - bx, ay - by)
            herr = abs(_deg(_wrap(math.radians(bh - ah - 180.0))))
            if gap > 0.5:
                D.error(where, "gap",
                        f"ports are {gap:.2f} m apart; start one road at the other's port or fit it to it")
            elif gap > jt["tol"]:
                D.warn(where, "gap", f"ports are {gap:.2f} m apart")
            if herr > 5:
                D.error(
                    where, "heading",
                        f"headings differ by {herr:.1f}° (a joint must continue straight on); use a junction or fit "
                        f"a curve")
            elif herr > 0.5:
                D.warn(where, "heading", f"headings differ by {herr:.1f}° — a visible kink")
            za = a.road._compiled.z_at(a.road.ref.length if a.which == "end" else 0.0)
            zb = b.road._compiled.z_at(b.road.ref.length if b.which == "end" else 0.0)
            if abs(za - zb) > 0.05:
                D.error(where, "elevation", f"elevation jumps {za:.2f}→{zb:.2f} m")
            la, lb = a.lanes(), b.lanes()
            # b's lanes in a's outward frame
            mapped = [(l, -l.hi, -l.lo) for l in lb]
            pairs, used_b = [], set()
            forced = {int(k): int(v) for k, v in jt["lanes"].items()}
            for l in la:
                if l.id in forced:
                    m = next((x for x in mapped if x[0].id == forced[l.id]), None)
                    if m is None:
                        D.error(where, "bad_lane_override", f"{b.label} has no lane {forced[l.id]}")
                        continue
                else:
                    best, bov = None, 0.0
                    for m in mapped:
                        if m[0].id in used_b:
                            continue
                        ov = min(l.hi, m[2]) - max(l.lo, m[1])
                        if ov > bov:
                            best, bov = m, ov
                    m = best if best is not None and bov > 0.3 * min(l.width, best[0].width) else None
                if m is None:
                    mirror = next((x for x in lb if x.type == l.type and x.flow == l.flow
                                   and min(l.hi, x.hi) - max(l.lo, x.lo) > 0.3 * min(l.width, x.width)), None)
                    if mirror is not None and l.type in _TRAFFIC:
                        D.error(
                            where, "direction",
                                f"{a.label} lane {l.id:+d} and {b.label} lane {mirror.id:+d} both flow {l.flow} — "
                                f"the roads run head-on; a lane flowing out of one port must flow into the other "
                                f"(reverse one road, or use a junction)")
                        used_b.add(mirror.id)
                        continue
                    lvl = D.error if l.type in _TRAFFIC else D.warn
                    lvl(where, "unmatched_lane",
                        f"{a.label} {l.type} lane {l.id:+d} ({l.width:.2f} m at [{l.lo:+.2f},{l.hi:+.2f}]) meets "
                        f"nothing on {b.label}")
                    continue
                bl = m[0]
                used_b.add(bl.id)
                if bl.type != l.type:
                    D.error(where, "type_change",
                            f"{a.label} {l.type} lane {l.id:+d} meets {bl.type} lane {bl.id:+d} of {b.label}")
                    continue
                if l.flow == bl.flow:
                    D.error(
                        where, "direction",
                            f"{a.label} lane {l.id:+d} and {b.label} lane {bl.id:+d} both flow {l.flow} — the roads "
                            f"run head-on; a lane flowing out of one port must flow into the other")
                    continue
                dev = max(abs(l.lo - m[1]), abs(l.hi - m[2]))
                if dev > 0.5:
                    D.error(
                        where, "lane_offset",
                            f"{l.type} lane {l.id:+d}→{bl.id:+d} edges are {dev:.2f} m apart (widths "
                            f"{l.width:.2f}/{bl.width:.2f} m); align the profiles (offset / widths) or taper first")
                elif dev > 0.05:
                    D.warn(
                        where, "lane_offset",
                            f"{l.type} lane {l.id:+d}→{bl.id:+d} edges differ by {dev:.2f} m (widths "
                            f"{l.width:.2f}/{bl.width:.2f} m)")
                pairs.append((l.id, bl.id))
            for l in lb:
                if l.id not in used_b:
                    lvl = D.error if l.type in _TRAFFIC else D.warn
                    lvl(where, "unmatched_lane",
                        f"{b.label} {l.type} lane {l.id:+d} ({l.width:.2f} m) meets nothing on {a.label}")
            ra, rb = a.road._compiled, b.road._compiled
            ra.link[a.which] = ("road", rb.name, b.which)
            rb.link[b.which] = ("road", ra.name, a.which)
            for ia, ib in pairs:
                ra.lane_link[a.which][ia] = ib
                rb.lane_link[b.which][ib] = ia

    # ── junctions ────────────────────────────────────────────────────────
    def _junction(self, j):
        D = self.diags
        name, ports = j["name"], j["ports"]
        where = f"junction {name}"
        self.jconn[name], self.jroads[name] = [], []
        info = {}
        for p in ports:
            lanes = p.lanes()
            x, y, h = p.pose
            info[p.label] = {"port": p, "x": x, "y": y, "h": math.radians(h),
                             "out": sorted([l for l in lanes if l.flow == "out"], key=lambda l: l.index),
                             "in": sorted([l for l in lanes if l.flow == "in"], key=lambda l: l.index)}
            p.road._compiled.link[p.which] = ("junction", name, None)
        zs = [self._zport(p) for p in ports]
        if max(zs) - min(zs) > 1.0:
            D.warn(where, "junction_not_level",
                   f"ports range from z={min(zs):.1f} to z={max(zs):.1f} m; an at-grade junction should be level — "
                   f"ease the approaches to the same height before they meet")
        cx = sum(v["x"] for v in info.values()) / len(info)
        cy = sum(v["y"] for v in info.values()) / len(info)
        for v in info.values():
            toward = math.atan2(cy - v["y"], cx - v["x"])
            if math.hypot(cy - v["y"], cx - v["x"]) > 2.0 and abs(_wrap(toward - v["h"])) > math.radians(100):
                D.warn(where, "port_faces_away",
                       f"{v['port'].label} points away from the junction (heading {_deg(v['h']) % 360:.0f}°)")

        def turn_of(p, q):
            return _wrap((info[q]["h"] + math.pi) - info[p]["h"])

        labels = [p.label for p in ports]
        forbid = {(a.label, b.label) for a, b in j["forbid"]}
        if j["movements"] == "auto":
            moves = [(p, q, None) for p in labels for q in labels if p != q
                     and (j["allow_uturns"] or abs(turn_of(p, q)) < math.radians(150)) and (p, q) not in forbid]
        else:
            moves = []
            for mv in j["movements"]:
                n = mv[2] if len(mv) > 2 else None
                moves.append((mv[0].label, mv[1].label, n))
        moves = [(p, q, n) for p, q, n in moves
                 if any(l.type in _TRAFFIC for l in info[p]["out"]) and any(l.type in _TRAFFIC for l in info[q]["in"])]
        if j["carry_edges"] == "auto":
            carry = all(abs(turn_of(p, q)) <= math.radians(35) for p, q, _ in moves)
        else:
            carry = bool(j["carry_edges"])

        # through pairs
        if j["through"] == "auto":
            best = {}
            for p in labels:
                cand = [(abs(_wrap(info[q]["h"] - info[p]["h"] - math.pi)), q) for q in labels if q != p]
                cand = [c for c in cand if c[0] < math.radians(25)]
                if cand:
                    best[p] = min(cand)[1]
            through = []
            for p, q in best.items():
                if best.get(q) == p and p < q:
                    through.append((p, q))
        else:
            through = [(a.label, b.label) for a, b in j["through"]]
        covered = set()
        for p, q in through:
            covered |= self._through_road(name, info[p], info[q], carry)
        for p, q, n in moves:
            if (p, q) in covered:
                continue
            self._movement_road(name, info[p], info[q], turn_of(p, q), n or j["turn_lanes"], carry)
        # every inbound traffic lane should lead somewhere
        reach_out = {(c[0], ll[0]) for c in self.jconn[name] for ll in c[3]}
        for v in info.values():
            p = v["port"]
            for l in v["out"]:
                if l.type in _TRAFFIC and (p.road.name, l.id) not in reach_out:
                    D.warn(where, "lane_no_movement",
                           f"{p.label} lane {l.id:+d} enters the junction but no movement uses it (dead end)")

    def _profile_from(self, lanes: List[PortLane], keep_edges: bool) -> List[LaneDef]:
        if not keep_edges:
            last = max([i for i, l in enumerate(lanes) if l.type in _TRAFFIC], default=-1)
            lanes = lanes[:last + 1]
        return [LaneDef(l.type, l.width, l.tag) for l in lanes]

    def _new_jroad(self, jname, rname, start, end, sections, z0, z1):
        if rname in self.croads:
            k = 2
            while f"{rname}#{k}" in self.croads:
                k += 1
            rname = f"{rname}#{k}"
        ref = RefLine(start[0], start[1], start[2], _fit(start, end))
        # scale taper polynomials to the fitted length
        L = ref.length
        for sec in sections:
            for l in sec.lanes():
                l.poly = _cubic(l.poly[0], l.poly[1], L)
            sec.offset = _cubic(sec.offset[0], sec.offset[1], L)
        cr = CRoad(rname, ref, sections, road_type="town", junction=jname, z=(z0, z1), kind="connecting")
        sweep = sum(abs(sg.k0 + sg.k1) / 2.0 * sg.length for sg in ref.segs)
        net_turn = abs(_wrap(end[2] - start[2]))
        if sweep > net_turn + math.radians(100):
            self.diags.error(f"junction {jname}", "connector_loop",
                f"connecting road {rname} has to swing {_deg(sweep):.0f}° to make a {_deg(net_turn):.0f}° movement "
                             f"({ref.length:.0f} m) — the ports are placed beside or behind each other; move the "
                             f"port the movement leaves toward "
                             f"downstream of the one it comes from")
        elif ref.length > 2.5 * math.hypot(end[0] - start[0], end[1] - start[1]) + 5:
            self.diags.warn(f"junction {jname}", "loopy_connector",
                            f"connecting road {rname} loops ({ref.length:.0f} m) — check the port headings")
        g = cr.max_grade()
        if g > GRADE_ERROR:
            self.diags.error(
                f"junction {jname}", "grade",
                    f"connecting road {rname} climbs at {g * 100:.0f}% between ports at different heights; level the "
                    f"junction's ports")
        if ref.length < 2.0:
            self.diags.error(f"junction {jname}", "ports_too_close",
                f"connecting road {rname} is only {ref.length:.2f} m long — its ports almost touch; "
                             f"a junction needs room for its connecting roads (if the roads simply continue, use a "
                             f"joint)")
        if ref.max_curvature() > 1 / 3.5:
            self.diags.warn(f"junction {jname}", "tight_connector",
                            f"connecting road {rname} has radius {1 / ref.max_curvature():.1f} m; move the ports "
                            f"further from each other")
        self.croads[rname] = cr
        self.jroads[jname].append(rname)
        return cr

    @staticmethod
    def _zport(p: Port):
        return p.road._compiled.z_at(p.road.ref.length if p.which == "end" else 0.0)

    def _through_road(self, jname, P, Q, carry) -> set:
        """Two-way road from port P to port Q carrying P's profile into Q's."""
        pp, qp = P["port"], Q["port"]
        A_r, A_l = self._profile_from(P["out"], carry), self._profile_from(P["in"], carry)
        B_r, B_l = self._profile_from(Q["in"], carry), self._profile_from(Q["out"], carry)
        if not (A_r or A_l) or not (B_r or B_l):
            return set()
        # in P's outward frame out-lanes lie right (negative); the out/in boundary is the centre
        cP = (max(l.hi for l in P["out"]) if P["out"] else min(l.lo for l in P["in"]))
        # in Q's outward frame in-lanes lie left of the outward heading, i.e. right of travel
        cQ_out = (min(l.lo for l in Q["in"]) if Q["in"] else max(l.hi for l in Q["out"]))
        px, py, ph = P["x"], P["y"], P["h"]
        qx, qy, qh = Q["x"], Q["y"], Q["h"] + math.pi
        start = (px - math.sin(ph) * cP, py + math.cos(ph) * cP, ph)
        # travel-left at Q is -left(outward): point = Q + cQ_out * left(outward)
        oq = Q["h"]
        end = (qx - math.sin(oq) * cQ_out, qy + math.cos(oq) * cQ_out, qh)
        sides = {}
        for side, A, B in (("right", A_r, B_r), ("left", A_l, B_l)):
            ent = _union(A, B, _match(A, B))
            lanes = []
            for i, jj in ent:
                src = A[i] if i is not None else B[jj]
                cl = CLane(src.type, (A[i].width if i is not None else 0.0,
                           B[jj].width if jj is not None else 0.0, 0, 0), src.tag)
                lanes.append(cl)
            sides[side] = (lanes, ent)
        sec = CSection(0.0, sides["left"][0], sides["right"][0], (0.0, 0.0, 0, 0))
        rname = f"{jname}_{pp.road.name}-{qp.road.name}"
        cr = self._new_jroad(jname, rname, start, end, [sec], self._zport(pp), self._zport(qp))
        cr.link["start"] = ("road", pp.road.name, pp.which)
        cr.link["end"] = ("road", qp.road.name, qp.which)
        covered = set()
        for side, (lanes, ent) in sides.items():
            types = [l.type for l in lanes]
            first = P["out"] if side == "right" else P["in"]
            last = Q["in"] if side == "right" else Q["out"]
            first = first[:len(A_r if side == "right" else A_l)]
            last = last[:len(B_r if side == "right" else B_l)]
            sgn = -1 if side == "right" else 1
            for k, (i, jj) in enumerate(ent):
                lid = sgn * (k + 1)
                ii = i if i is not None else (_fallback_neighbour(
                    ent, k, lambda e: e[0], types) if types[k] in _TRAFFIC and side == "left" else None)
                kk = jj if jj is not None else (_fallback_neighbour(
                    ent, k, lambda e: e[1], types) if types[k] in _TRAFFIC and side == "right" else None)
                if ii is not None:
                    cr.lane_link["start"][lid] = first[ii].id
                if kk is not None:
                    cr.lane_link["end"][lid] = last[kk].id
        # junction connections: P's outflow enters at the start, Q's outflow at the end
        links_p = [(pl, cl) for cl, pl in cr.lane_link["start"].items() if cl < 0]
        links_q = [(pl, cl) for cl, pl in cr.lane_link["end"].items() if cl > 0]
        if links_p:
            self.jconn[jname].append((pp.road.name, cr.name, "start", sorted(links_p), pp.which))
            covered.add((pp.label, qp.label))
        if links_q:
            self.jconn[jname].append((qp.road.name, cr.name, "end", sorted(links_q), qp.which))
            covered.add((qp.label, pp.label))
        return covered

    def _movement_road(self, jname, P, Q, turn_angle, n_lanes, carry):
        pp, qp = P["port"], Q["port"]
        Din = [l for l in P["out"] if l.type in _TRAFFIC]
        Dout = [l for l in Q["in"] if l.type in _TRAFFIC]
        deg = _deg(turn_angle)
        if deg > 35:
            k = min(n_lanes, len(Din), len(Dout))
            sin, sout, edges = Din[:k], Dout[:k], False
        elif deg < -35:
            k = min(n_lanes, len(Din), len(Dout))
            sin, sout, edges = Din[-k:], Dout[-k:], False
        else:
            k = min(len(Din), len(Dout))
            # which side of the wider road the other one sits on
            def centroid(v, lanes):
                t = sum((l.lo + l.hi) / 2 for l in lanes) / len(lanes)
                return v["x"] - math.sin(v["h"]) * t, v["y"] + math.cos(v["h"]) * t
            if len(Din) >= len(Dout):
                ox, oy = centroid(Q, Dout)
                bx, by = centroid(P, Din)
                h = P["h"]
            else:
                ox, oy = centroid(P, Din)
                bx, by = centroid(Q, Dout)
                h = Q["h"] + math.pi
            lat = -math.sin(h) * (ox - bx) + math.cos(h) * (oy - by)
            right = lat < 0
            sin, sout = (Din[-k:], Dout[-k:]) if right else (Din[:k], Dout[:k])
            edges = carry and right
        if not sin:
            return
        ein = [l for l in P["out"] if l.index > sin[-1].index] if edges else []
        eout = [l for l in Q["in"] if l.index > sout[-1].index] if edges else []
        IN, OUT = list(sin) + ein, list(sout) + eout
        pairs = [(i, i) for i in range(len(sin))] + [(len(sin) + a, len(sout) + b) for a, b in _match(ein, eout)]
        ent = _union(IN, OUT, pairs)
        lanes = []
        for i, jj in ent:
            src = IN[i] if i is not None else OUT[jj]
            lanes.append(CLane(src.type, (IN[i].width if i is not None else 0.0,
                         OUT[jj].width if jj is not None else 0.0, 0, 0)))
        # reference line: the slice's travel-left edge at both ends
        tP = max(l.hi for l in IN)
        tQ = min(l.lo for l in OUT)
        ph, oq = P["h"], Q["h"]
        start = (P["x"] - math.sin(ph) * tP, P["y"] + math.cos(ph) * tP, ph)
        end = (Q["x"] - math.sin(oq) * tQ, Q["y"] + math.cos(oq) * tQ, oq + math.pi)
        sec = CSection(0.0, [], lanes, (0.0, 0.0, 0, 0))
        kind = "L" if deg > 35 else ("R" if deg < -35 else "S")
        cr = self._new_jroad(jname, f"{jname}_{pp.road.name}-{qp.road.name}_{kind}", start, end, [sec],
                             self._zport(pp), self._zport(qp))
        cr.link["start"] = ("road", pp.road.name, pp.which)
        cr.link["end"] = ("road", qp.road.name, qp.which)
        types = [l.type for l in lanes]
        for k2, (i, jj) in enumerate(ent):
            lid = -(k2 + 1)
            ii = i
            kk = jj if jj is not None else (_fallback_neighbour(
                ent, k2, lambda e: e[1], types) if types[k2] in _TRAFFIC else None)
            if ii is not None:
                cr.lane_link["start"][lid] = IN[ii].id
            if kk is not None:
                cr.lane_link["end"][lid] = OUT[kk].id
        self.jconn[jname].append((pp.road.name, cr.name, "start", sorted((pl, cl)
                                 for cl, pl in cr.lane_link["start"].items()), pp.which))

    # ── lane graph (travel direction) ────────────────────────────────────
    def _node_at(self, rname, contact, lane_id):
        r = self.croads[rname]
        return (rname, (len(r.sections) - 1) if contact == "end" else 0, lane_id)

    def _lane_graph(self):
        E = self.edges
        for r in self.croads.values():
            nsec = len(r.sections)
            for k, sec in enumerate(r.sections):
                for l in sec.lanes():
                    if l.type not in _TRAFFIC:
                        continue
                    node = (r.name, k, l.id)
                    E.setdefault(node, set())
                    fwd = l.id < 0
                    if fwd:
                        if k < nsec - 1 and l.succ is not None:
                            E[node].add((r.name, k + 1, l.succ))
                        if k == nsec - 1:
                            self._cross(r, "end", l.id, node)
                    else:
                        if k > 0 and l.pred is not None:
                            E[node].add((r.name, k - 1, l.pred))
                        if k == 0:
                            self._cross(r, "start", l.id, node)
        for conns in self.jconn.values():
            for inc, con, contact, links, port_which in conns:
                cr_in = self.croads[inc]
                cr_con = self.croads[con]
                sec_con = cr_con.sections[(len(cr_con.sections) - 1) if contact == "end" else 0]
                for fl, tl in links:
                    ls, lt = cr_in.sections[(len(cr_in.sections) - 1) if port_which ==
                                             "end" else 0].lane(fl), sec_con.lane(tl)
                    if ls is None or lt is None or ls.type not in _TRAFFIC or lt.type not in _TRAFFIC:
                        continue
                    src = (inc, (len(cr_in.sections) - 1) if port_which == "end" else 0, fl)
                    E.setdefault(src, set()).add(self._node_at(con, contact, tl))

    def _cross(self, r: CRoad, which, lid, node):
        ln = r.link.get(which)
        if not ln or ln[0] != "road":
            return
        other = r.lane_link[which].get(lid)
        if other is None:
            return
        self.edges[node].add(self._node_at(ln[1], ln[2], other))

    def _open_ports(self):
        used = set(self.layout._port_use)
        for rs in self.layout.roads.values():
            if rs.start.label not in used and rs.end.label not in used:
                self.diags.warn(f"road {rs.name}", "isolated_road",
                                f"{rs.name} connects to nothing at either end; CARLA's route planner leaves such a "
                                f"road out "
                                f"of its topology, so vehicles cannot plan routes along it. Join or connect at least "
                                f"one end")
        for rs in self.layout.roads.values():
            for p in (rs.start, rs.end):
                if p.label in used:
                    continue
                n = sum(1 for l in p.lanes() if l.type in _TRAFFIC)
                if n:
                    self.diags.info(p.label, "open_port",
                                    f"{p.label} is a map edge: {n} traffic lane(s) end/begin here")
        # dead ends inside the map
        for node, nxt in self.edges.items():
            if nxt:
                continue
            r = self.croads[node[0]]
            k, lid = node[1], node[2]
            at_end = (lid < 0 and k == len(r.sections) - 1) or (lid > 0 and k == 0)
            which = ("end" if lid < 0 else "start")
            if at_end and which not in r.link:
                continue                               # map edge (reported above)
            sec = r.sections[k]
            lane = sec.lane(lid)
            w_end = _ev(lane.poly, (r.length if lid < 0 else sec.s0) - sec.s0) if lane is not None else 0
            label = f"road {r.name}" if r.junction is None else f"junction {r.junction} road {r.name}"
            self.diags.error(label, "dead_end", f"lane {lid:+d} (section {k}) has no successor in its travel direction"
                             + (" — it narrows to 0 with no neighbour to merge into" if w_end < 0.05 else ""))

    # ── overlaps ─────────────────────────────────────────────────────────
    def polygons(self, step=2.0, trim=0.0, erode=0.0):
        from shapely.geometry import Polygon
        out = {}
        for r in self.croads.values():
            ss = [s for s in r.ref.samples(step) if trim <= s <= r.length - trim]
            if len(ss) < 2:
                continue
            left, right = [], []
            for s in ss:
                ed = r.lane_edges(s)
                ts = [e[2] for e in ed] + [e[3] for e in ed]
                left.append(r.ref.point(s, max(ts)))
                right.append(r.ref.point(s, min(ts)))
            poly = Polygon(left + right[::-1]).buffer(0)
            if erode:
                poly = poly.buffer(-erode)
            out[r.name] = poly
        return out

    def _overlaps(self):
        try:
            polys = self.polygons(step=2.0, trim=1.0, erode=0.25)
        except Exception as exc:  # pylint: disable=broad-exception-caught  # shapely missing
            self.diags.info("map", "overlap_check_skipped", str(exc))
            return
        normal = [n for n in polys if self.croads[n].junction is None]
        near = set()
        for jt in self.layout.joints:
            near.add(frozenset((jt["a"].road.name, jt["b"].road.name)))
        for n1_i, n1 in enumerate(normal):
            for n2 in normal[n1_i + 1:]:
                if frozenset((n1, n2)) in near:
                    continue
                inter = polys[n1].intersection(polys[n2])
                a = inter.area
                if a > 1.0:
                    c = inter.centroid
                    clear = self._clearance(n1, n2, inter)
                    where = f"roads {n1} & {n2}"
                    if clear >= MIN_CLEARANCE:
                        self.diags.info(
                            where, "grade_separated",
                                f"{n1} and {n2} cross at different heights around ({c.x:.0f}, {c.y:.0f}), clearance "
                                f"{clear:.1f} m")
                    elif clear >= 0.3:
                        self.diags.error(
                            where, "clearance",
                                f"{n1} and {n2} cross around ({c.x:.0f}, {c.y:.0f}) only {clear:.1f} m apart "
                                f"vertically (need ≥ {MIN_CLEARANCE:g} m); raise the upper road or lower the other")
                    else:
                        self.diags.error(
                            where, "overlap",
                                f"roads {n1} and {n2} overlap ({a:.0f} m² around ({c.x:.0f}, {c.y:.0f})) at the same "
                                f"height without a joint or junction; connect them with a junction, move one, or "
                                f"separate them vertically (≥ {MIN_CLEARANCE:g} m)")

    def _clearance(self, n1, n2, region) -> float:
        """Smallest height difference between two roads over the area where they overlap."""
        from shapely.geometry import Point
        r1, r2 = self.croads[n1], self.croads[n2]

        def samples(r):
            return [(s, r.ref.point(s, 0.0)) for s in r.ref.samples(1.0)]
        s1, s2 = samples(r1), samples(r2)
        grown = region.buffer(2.0)
        best = None
        pts = [(r1, s, p) for s, p in s1 if grown.contains(Point(p))] + [(r2, s, p)
                for s, p in s2 if grown.contains(Point(p))]
        if not pts:
            c = region.centroid
            pts = [(r1, min(s1, key=lambda q: (q[1][0] - c.x) ** 2 + (q[1][1] - c.y) ** 2)[0], (c.x, c.y))]
        for r, s, p in pts:
            other, osamp = (r2, s2) if r is r1 else (r1, s1)
            so = min(osamp,  # pylint: disable-next=cell-var-from-loop
                     key=lambda q: (q[1][0] - p[0]) ** 2 + (q[1][1] - p[1]) ** 2)[0]
            d = abs(r.z_at(s) - other.z_at(so))
            best = d if best is None else min(best, d)
        return best if best is not None else 0.0

    def lane_z(self, road: str, s_frac: float = 0.5) -> float:
        r = self.croads[road]
        return r.z_at(max(0.0, min(r.length, s_frac * r.length)))

    # ── queries ──────────────────────────────────────────────────────────
    @property
    def errors(self):
        return self.diags.of("error")

    @property
    def warnings(self):
        return self.diags.of("warning")

    def _lane_changes(self, node) -> List[Tuple[str, int, int]]:
        """Adjacent same-direction traffic lanes (lane change) outside junctions."""
        r = self.croads[node[0]]
        if r.junction is not None:
            return []
        sec = r.sections[node[1]]
        out = []
        for d in (-1, 1):
            lid = node[2] + d
            if lid == 0 or (lid < 0) != (node[2] < 0):
                continue
            l = sec.lane(lid)
            if l is not None and l.type in _TRAFFIC:
                out.append((node[0], node[1], lid))
        return out

    def route(self, from_road: str, from_lane: int, to_road: str, to_lane: Optional[int] = None) -> Optional[List[str]]:
        """Lane-graph route (travel direction) as the list of roads passed, or None."""
        from collections import deque
        starts = [n for n in self.edges if n[0] == from_road and n[2] == from_lane]
        prev = {n: None for n in starts}
        dq = deque(starts)
        goal = None
        while dq:
            n = dq.popleft()
            if n[0] == to_road and (to_lane is None or n[2] == to_lane) and n not in starts:
                goal = n
                break
            for m in list(self.edges.get(n, ())) + self._lane_changes(n):
                if m not in prev:
                    prev[m] = n
                    dq.append(m)
        if goal is None:
            return None
        path = []
        while goal is not None:
            if not path or path[-1] != goal[0]:
                path.append(goal[0])
            goal = prev[goal]
        return path[::-1]

    def components(self) -> List[List[str]]:
        """Weakly connected pieces of the traffic-lane graph (as road-name sets)."""
        parent = {}

        def find(a):
            while parent.setdefault(a, a) != a:
                parent[a] = parent[parent[a]]
                a = parent[a]
            return a
        for n, ms in self.edges.items():
            find(n)
            for m in list(ms) + self._lane_changes(n):
                parent[find(n)] = find(m)
        groups: Dict[Any, set] = {}
        for n in parent:
            groups.setdefault(find(n), set()).add(n[0])
        return sorted([sorted(g) for g in groups.values()], key=len, reverse=True)

    def connectivity_report(self, max_islands: int = 12) -> Dict[str, Any]:
        comps = self.components()
        total = sum(len(c) for c in comps) or 1
        return {"n_components": len(comps), "largest_frac": (len(comps[0]) / total) if comps else 0.0,
                "islands": [{"size": len(c), "road_names": c} for c in comps[1:max_islands + 1]]}

    def report(self, include_info: bool = False) -> str:
        lines = [f"layout {self.name}: {len([r for r in self.croads.values() if r.junction is None])} roads, "
                 f"{len(self.layout.joints)} joints, {len(self.layout.junctions)} junctions "
                 f"({sum(len(v) for v in self.jroads.values())} connecting roads); "
                 f"{len(self.errors)} error(s), {len(self.warnings)} warning(s); "
                 f"{len(self.components())} piece(s) of traffic lanes"]
        for d in self.diags.items:
            if d["severity"] == "info" and not include_info:
                continue
            lines.append(f"  [{d['severity']}] {d['where']}: {d['message']}")
        return "\n".join(lines)

    def describe(self, name: str) -> Dict[str, Any]:
        """Ports, lanes and links of a road, or the ports/connecting roads of a junction."""
        if name in self.layout.roads:
            rs = self.layout.roads[name]
            r = self.croads[name]

            def port(p):
                x, y, h = p.pose
                return {"pose": [round(x, 2), round(y, 2), round(h % 360, 1)],
                        "used_by": self.layout._port_use.get(p.label, "open"),
                        "lanes": [str(l) for l in p.lanes()]}
            return {"road": name, "length": round(r.length, 2), "geometry": [repr(s) for s in r.ref.segs],
                    "sections": [{"s0": round(s.s0, 1), "left": [f"{l.type} {l.poly[0]:.2f}" for l in s.left],
                                  "right": [f"{l.type} {l.poly[0]:.2f}" for l in s.right]} for s in r.sections],
                    "start": port(rs.start), "end": port(rs.end)}
        for j in self.layout.junctions:
            if j["name"] == name:
                return {"junction": name, "ports": [p.label for p in j["ports"]],
                        "connecting_roads": [{"road": c, "length": round(self.croads[c].length, 1),
                                              "from": self.croads[c].link.get(
                                                  "start"), "to": self.croads[c].link.get("end"),
                                              "lanes": [
                                                  f"{l.id:+d} {l.type}" for l in self.croads[c].sections[0].lanes()]}
                                             for c in self.jroads.get(name, [])]}
        raise KeyError(f"no road or junction named {name!r}")

    def lane_point(self, road: str, s_frac: float = 0.5, lane: int = -1) -> Tuple[float, float, float]:
        """(x, y, heading_deg of travel) at the middle of a lane, s as a fraction of the road."""
        r = self.croads[road]
        s = max(0.0, min(r.length, s_frac * r.length))
        for _k, l, ti, to in r.lane_edges(s):
            if l.id == lane:
                x, y = r.ref.point(s, (ti + to) / 2.0)
                h = _deg(r.ref.pose(s)[2]) + (0 if lane < 0 else 180)
                return x, y, h
        raise KeyError(f"road {road} has no lane {lane} at s={s:.1f}")

    # ── OpenDRIVE ───────────────────────────────────────────────────────
    def to_xodr(self) -> str:
        roads = list(self.croads.values())
        for i, r in enumerate(roads):
            r.xid = i + 1
        jids = {j["name"]: 1000 + i for i, j in enumerate(self.layout.junctions)}
        xs, ys = [], []
        for r in roads:
            for s in r.ref.samples(10.0):
                x, y = r.ref.point(s, 0)
                xs.append(x)
                ys.append(y)
        root = ET.Element("OpenDRIVE")
        hdr = ET.SubElement(root, "header", revMajor="1", revMinor="6", name=self.name, version="1.00",
                            date=datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%S"),
                            north=f"{max(ys):.4f}", south=f"{min(ys):.4f}",
                            east=f"{max(xs):.4f}", west=f"{min(xs):.4f}",
                            vendor="layout_dsl")
        ET.SubElement(hdr, "geoReference").text = (
            "+proj=tmerc +lat_0=0 +lon_0=0 +k=1 +x_0=0 +y_0=0 +datum=WGS84 +units=m +no_defs")
        for r in roads:
            root.append(self._road_xml(r, jids))
        for j in self.layout.junctions:
            je = ET.SubElement(root, "junction", id=str(jids[j["name"]]), name=j["name"], type="default")
            for ci, (inc, con, contact, links, _w) in enumerate(self.jconn[j["name"]]):
                ce = ET.SubElement(je, "connection", id=str(ci), incomingRoad=str(self.croads[inc].xid),
                                   connectingRoad=str(self.croads[con].xid), contactPoint=contact)
                for fl, tl in links:
                    ET.SubElement(ce, "laneLink", **{"from": str(fl), "to": str(tl)})
        raw = ET.tostring(root, encoding="unicode")
        text = minidom.parseString(raw).toprettyxml(indent="  ")
        return '<?xml version="1.0" encoding="UTF-8"?>\n' + "\n".join(text.splitlines()[1:])

    def export_xodr(self, path: str) -> str:
        text = self.to_xodr()
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return text

    def _road_xml(self, r: CRoad, jids) -> ET.Element:
        re_ = ET.Element("road", name=r.name, length=f"{r.length:.6f}", id=str(r.xid),
                         junction=str(jids[r.junction]) if r.junction else "-1", rule="RHT")
        lk = ET.SubElement(re_, "link")
        for which, tag in (("start", "predecessor"), ("end", "successor")):
            ln = r.link.get(which)
            if not ln:
                continue
            if ln[0] == "junction":
                ET.SubElement(lk, tag, elementType="junction", elementId=str(jids[ln[1]]))
            else:
                ET.SubElement(lk, tag, elementType="road", elementId=str(self.croads[ln[1]].xid), contactPoint=ln[2])
        te = ET.SubElement(re_, "type", s="0", type=r.road_type)
        ET.SubElement(te, "speed", max=str(int(r.speed)), unit="km/h")
        pv = ET.SubElement(re_, "planView")
        for (s0, x, y, h), sg in zip(r.ref.starts, r.ref.segs):
            g = ET.SubElement(pv, "geometry", s=f"{s0:.6f}", x=f"{x:.6f}",
                              y=f"{y:.6f}", hdg=f"{h:.8f}", length=f"{sg.length:.6f}")
            if sg.kind == "line" or (sg.kind == "arc" and abs(sg.k0) < 1e-12):
                ET.SubElement(g, "line")
            elif sg.kind == "arc":
                ET.SubElement(g, "arc", curvature=f"{sg.k0:.10f}")
            else:
                ET.SubElement(g, "spiral", curvStart=f"{sg.k0:.10f}", curvEnd=f"{sg.k1:.10f}")
        ep = ET.SubElement(re_, "elevationProfile")
        for (s0, z0), (s1, z1) in zip(r.z, r.z[1:]):
            if s1 - s0 < 1e-6 and (s0, z0) != r.z[0]:
                continue
            a, b, c, d = _cubic(z0, z1, s1 - s0) if abs(z1 - z0) > 1e-9 else (z0, 0, 0, 0)
            ET.SubElement(ep, "elevation", s=f"{min(s0, max(0.0, r.length - 1e-3)):.6f}",
                          a=f"{a:.6f}", b=f"{b:.8f}", c=f"{c:.10f}", d=f"{d:.12f}")
        ET.SubElement(re_, "lateralProfile")
        lanes = ET.SubElement(re_, "lanes")
        for sec in r.sections:
            o = sec.offset
            ET.SubElement(lanes, "laneOffset", s=f"{sec.s0:.6f}",
                          a=f"{o[0]:.6f}", b=f"{o[1]:.8f}", c=f"{o[2]:.10f}", d=f"{o[3]:.12f}")
        nsec = len(r.sections)
        for k, sec in enumerate(r.sections):
            ls = ET.SubElement(lanes, "laneSection", s=f"{sec.s0:.6f}")
            both = any(l.type in _TRAFFIC for l in sec.left) and any(l.type in _TRAFFIC for l in sec.right)
            if sec.left:
                le = ET.SubElement(ls, "left")
                for l in reversed(sec.left):
                    self._lane_xml(le, r, k, nsec, l, sec.left)
            ce = ET.SubElement(ls, "center")
            c0 = ET.SubElement(ce, "lane", id="0", type="none", level="false")
            if r.junction is None:
                ET.SubElement(c0, "roadMark", sOffset="0", type="solid",
                              color="yellow" if both else "white", width="0.12", laneChange="none")
            if sec.right:
                rl = ET.SubElement(ls, "right")
                for l in sec.right:
                    self._lane_xml(rl, r, k, nsec, l, sec.right)
        ET.SubElement(re_, "objects")
        ET.SubElement(re_, "signals")
        return re_

    def _lane_xml(self, parent, r: CRoad, k, nsec, l: CLane, side):
        el = ET.SubElement(parent, "lane", id=str(l.id), type=l.type, level="false")
        pred = l.pred if k > 0 else r.lane_link["start"].get(l.id)
        succ = l.succ if k < nsec - 1 else r.lane_link["end"].get(l.id)
        if pred is not None or succ is not None:
            lk = ET.SubElement(el, "link")
            if pred is not None:
                ET.SubElement(lk, "predecessor", id=str(pred))
            if succ is not None:
                ET.SubElement(lk, "successor", id=str(succ))
        a, b, c, d = l.poly
        ET.SubElement(el, "width", sOffset="0", a=f"{a:.6f}", b=f"{b:.8f}", c=f"{c:.10f}", d=f"{d:.12f}")
        if r.junction is None:
            idx = abs(l.id) - 1
            outer = side[idx + 1] if idx + 1 < len(side) else None
            if l.type in _TRAFFIC:
                mt, lc = ("broken", "both") if outer is not None and outer.type in _TRAFFIC else ("solid", "none")
            elif l.type in ("shoulder", "parking", "biking"):
                mt, lc = "solid", "none"
            else:
                mt, lc = "none", "none"
            ET.SubElement(el, "roadMark", sOffset="0", type=mt, color="white", width="0.15", laneChange=lc)
        if l.type in _TRAFFIC:
            ET.SubElement(el, "speed", sOffset="0", max=f"{r.speed:.1f}", unit="km/h")

    # ── rendering ────────────────────────────────────────────────────────
    def render_to_file(self, path: str, dpi: int = 110, highlight: Sequence[str] = ()) -> str:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.patches import Polygon as MPoly
        colors = {"driving": "#5b5b60", "bidirectional": "#6a6a70", "shoulder": "#a3a3a3", "sidewalk": "#d9c9a3",
                  "biking": "#b06060", "parking": "#6a7a8c", "median": "#7d9a5c", "border": "#c0c0c0",
                  "restricted": "#9c6a9c", "none": "#dddddd"}
        fig, ax = plt.subplots(figsize=(11, 11))
        xs, ys = [], []
        mean_z = {r.name: sum(r.z_at(s) for s in r.ref.samples(5.0)) / len(r.ref.samples(5.0))
                              for r in self.croads.values()}
        order = sorted(self.croads.values(), key=lambda r: (round(mean_z[r.name], 1), r.junction is None))
        for r in order:
            step = max(0.5, min(2.0, r.length / 60))
            per = {}
            for k, sec in enumerate(r.sections):
                s_end = r.sections[k + 1].s0 if k + 1 < len(r.sections) else r.length
                n = max(2, int(math.ceil((s_end - sec.s0) / step)) + 1)
                for i in range(n):
                    s = sec.s0 + (s_end - sec.s0) * i / (n - 1)
                    for _k, l, ti, to in r.lane_edges(s, k):
                        per.setdefault(id(l), (l, []))[1].append((s, ti, to))
            for l, rows in per.values():
                if len(rows) < 2:
                    continue
                inner = [r.ref.point(s, ti) for s, ti, to in rows]
                outer = [r.ref.point(s, to) for s, ti, to in rows]
                pts = inner + outer[::-1]
                xs += [p[0] for p in pts]
                ys += [p[1] for p in pts]
                junc = r.junction is not None
                high = mean_z[r.name] > 1.0
                ax.add_patch(MPoly(pts, closed=True, facecolor=colors.get(l.type, "#888"),
                                   alpha=0.35 if junc else 0.95,
                                   edgecolor=("#000" if high else "#222") if not junc else "none",
                                   linewidth=0.8 if high and not junc else 0.3, zorder=2 + mean_z[r.name] * 0.1))
                if l.type in _TRAFFIC and not junc and r.length > 6:
                    s_mid = r.length * 0.5
                    ti = [t for (s, t, _o) in rows]
                    k0 = min(range(len(rows)),  # pylint: disable-next=cell-var-from-loop
                             key=lambda i: abs(rows[i][0] - s_mid))
                    tm = (rows[k0][1] + rows[k0][2]) / 2
                    p1 = r.ref.point(rows[k0][0], tm)
                    s2 = rows[k0][0] + (2.5 if l.id < 0 else -2.5)
                    p2 = r.ref.point(min(max(s2, 0), r.length), tm)
                    ax.annotate("", xy=p2, xytext=p1, arrowprops=dict(arrowstyle="-|>", color="white", lw=1.0))
                if junc and l.type in _TRAFFIC:
                    mid = [r.ref.point(s, (ti + to) / 2) for s, ti, to in rows]
                    ax.plot([p[0] for p in mid], [p[1] for p in mid], "-", color="#1f77b4", lw=0.6, alpha=0.7)
            if r.junction is None:
                x, y = r.ref.point(r.length / 2, 0)
                zs = [r.z_at(0.0), r.z_at(r.length)]
                zmax = max(r.z_at(s) for s in r.ref.samples(5.0))
                ztag = "" if max(abs(zs[0]), abs(zs[1]), zmax) < 0.05 else (
                    f"\nz {zs[0]:.1f}→{zs[1]:.1f}" + (f" (max {zmax:.1f})" if zmax > max(zs) + 0.05 else ""))
                ax.text(x, y, r.name + ztag, fontsize=8, zorder=50, color="black" if r.name not in highlight else "red",
                        ha="center", va="center",
                        bbox=dict(boxstyle="round,pad=0.15", fc="white", ec="none", alpha=0.75))
        used = self.layout._port_use
        for rs in self.layout.roads.values():
            for p in (rs.start, rs.end):
                x, y, _h = p.pose
                if p.label in used:
                    continue
                ax.plot([x], [y], "o", ms=5, mfc="none", mec="#d62728", mew=1.2)
        for j in self.layout.junctions:
            px = [p.pose[0] for p in j["ports"]]
            py = [p.pose[1] for p in j["ports"]]
            ax.text(sum(px) / len(px), sum(py) / len(py), j["name"],
                    color="#1f4e8c", fontsize=9, ha="center", weight="bold")
        for d in self.errors:
            m = re.search(r"around \((-?\d+), (-?\d+)\)", d["message"])
            if m:
                ax.plot([float(m.group(1))], [float(m.group(2))], "x", color="red", ms=12, mew=2)
        if xs:
            pad = 10
            ax.set_xlim(min(xs) - pad, max(xs) + pad)
            ax.set_ylim(min(ys) - pad, max(ys) + pad)
        ax.set_aspect("equal")
        ax.grid(True, lw=0.3, alpha=0.4)
        ax.set_title(
            f"{self.name}: {len(self.errors)} error(s), {len(self.warnings)} warning(s) — red circles are open "
            f"ports; blue lines are junction movements", fontsize=9)
        fig.savefig(path, dpi=dpi, bbox_inches="tight")
        plt.close(fig)
        return path
