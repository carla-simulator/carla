"""Reference-line geometry: line, arc and spiral pieces, and smooth fits between two poses."""
from __future__ import annotations

import math
from typing import List, Optional, Tuple


TAU = 2.0 * math.pi


def _wrap(a: float) -> float:
    return (a + math.pi) % TAU - math.pi


def _deg(a: float) -> float:
    return math.degrees(a)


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
