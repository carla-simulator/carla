"""Roads and their ends: the compiled road model, elevation, ports and RoadSpec."""
# The modules of this package are one compiler split by role, so they read
# each other's private state.
# `type` and `id` are the OpenDRIVE attribute names of a lane.
# pylint: disable=protected-access,redefined-builtin
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from .geometry import RefLine, _deg
from .profiles import LaneDef, Profile, _SPEED, _TRAFFIC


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


def _port_z(p: Port) -> float:
    """Height of the road surface at a port."""
    return p.road._compiled.z_at(p.road.ref.length if p.which == "end" else 0.0)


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
