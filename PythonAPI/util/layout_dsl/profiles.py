"""Road cross-sections: lane definitions, profiles and the helpers that build them."""
# `type` and `id` are the OpenDRIVE attribute names of a lane.
# pylint: disable=redefined-builtin
from __future__ import annotations

import re
from typing import Any, List, Optional, Tuple, Union


LANE_TYPES = ("driving", "shoulder", "sidewalk", "biking", "parking", "median", "border",
              "restricted", "bidirectional", "none")
_TYPE_ALIASES = {"drive": "driving", "lane": "driving", "car": "driving", "walk": "sidewalk",
                 "footpath": "sidewalk", "bike": "biking", "cycle": "biking", "park": "parking",
                 "kerb": "border", "curb": "border", "twltl": "bidirectional"}
_TRAFFIC = ("driving", "bidirectional")
_SPEED = {"motorway": 120, "trunk": 100, "rural": 90, "town": 50, "lowSpeed": 30}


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
