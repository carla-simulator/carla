"""Layout: the roads of a map, the joints and junctions that connect them, and pose helpers."""
# The modules of this package are one compiler split by role, so they read
# each other's private state.
# pylint: disable=protected-access
from __future__ import annotations

import math
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .compiler import CompiledLayout
from .diagnostics import Diagnostics
from .geometry import RefLine, Seg, _deg, _fit, _wrap
from .profiles import Profile
from .roads import Port, RoadSpec, _port_z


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
            zs = _port_z(start_port) if start_port is not None else None
            ze = _port_z(end_port) if end_port is not None else None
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
