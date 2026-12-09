#!/usr/bin/env python
"""Converts an OpenDRIVE map between right-hand and left-hand traffic."""

# Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma de
# Barcelona (UAB).
#
# This work is licensed under the terms of the MIT license.
# For a copy, see <https://opensource.org/licenses/MIT>.

# Flips every road between RHT and LHT and moves the traffic elements to match.
# Usage: python convert_xodr_traffic_side.py Town10HD_Opt.xodr Town10HD_Opt_LHT.xodr
# The geometry and junction passes are long by nature; the size checks do not help them.
# pylint: disable=too-many-lines,too-many-locals,too-many-arguments,too-many-positional-arguments,too-many-instance-attributes,too-many-branches,too-many-statements,too-many-public-methods

import argparse
import bisect
import math
import re
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict

SAMPLE_STEP = 0.25
STRAIGHT_THRESHOLD = math.radians(35.0)
UTURN_THRESHOLD = math.radians(150.0)
KEPT_OBJECT_TYPES = {'crosswalk', 'parking', 'parkingspace'}
KEPT_OBJECT_NAMES = ('crosswalk', 'region', 'parking')
SWAPPED_LANE_TYPES = {'entry': 'exit', 'exit': 'entry', 'onRamp': 'offRamp', 'offRamp': 'onRamp'}
ARROW_NAME = re.compile(r'^(Stencil_ArrowType\d+)([LR])$')
DRIVING_TYPES = {'driving', 'bidirectional', 'entry', 'exit', 'onramp', 'offramp', 'connectingramp'}
APPROACH_ANGLE = math.radians(30.0)
APPROACH_LATERAL = 40.0
APPROACH_LONGITUDINAL = 20.0
NEAR_JUNCTION = 30.0
JUNCTION_ELEMENT = re.compile(r'stop|yield|stencil|line|signal|light', re.IGNORECASE)
JUNCTION_SIGNAL_TYPES = {'205', '206', '294'}
MIRRORED_RELATION = {'left': 'right', 'right': 'left', 'straight': 'straight', 'uturn': 'uturn'}


# ==============================================================================
# -- Helpers -------------------------------------------------------------------
# ==============================================================================

def fmt(value):
    """Formats a float the way OpenDRIVE files write them."""
    return f'{value:.16e}'


def wrap_angle(angle):
    """Wraps an angle to [-pi, pi]."""
    return math.atan2(math.sin(angle), math.cos(angle))


def attr_float(elem, name, default=0.0):
    """Reads a float attribute, or the default when it is missing or empty."""
    value = elem.get(name)
    return float(value) if value not in (None, '') else default


def cubic(record, ds):
    """Evaluates an OpenDRIVE cubic record (a, b, c, d) at ds."""
    return record[0] + record[1] * ds + record[2] * ds * ds + record[3] * ds * ds * ds


def is_positive_direction(lane_id, rule):
    """Lanes that travel along the road's s direction: negative ids in RHT, positive in LHT."""
    return (lane_id < 0) == (rule == 'RHT')


def flip_orientation(elem):
    """Swaps an element's orientation between + and -."""
    orientation = elem.get('orientation')
    if orientation == '+':
        elem.set('orientation', '-')
    elif orientation == '-':
        elem.set('orientation', '+')


def lane_range(from_lane, to_lane):
    """Lists the lane ids between two lanes, without lane 0."""
    low, high = sorted((from_lane, to_lane))
    return [lane for lane in range(low, high + 1) if lane != 0]


# ==============================================================================
# -- Road geometry -------------------------------------------------------------
# ==============================================================================

class RoadGeometry:
    """Samples a road's reference line so it can be evaluated and projected on."""

    def __init__(self, road_elem):
        self.length = attr_float(road_elem, 'length')
        self.s, self.x, self.y, self.hdg = [], [], [], []
        plan_view = road_elem.find('planView')
        for geometry in plan_view.findall('geometry') if plan_view is not None else []:
            self._sample(geometry)
        if not self.s:
            self.s, self.x, self.y, self.hdg = [0.0], [0.0], [0.0], [0.0]

    def _add(self, s, x, y, hdg):
        if self.s and s <= self.s[-1]:
            self.s.pop()
            self.x.pop()
            self.y.pop()
            self.hdg.pop()
        self.s.append(s)
        self.x.append(x)
        self.y.append(y)
        self.hdg.append(hdg)

    def _sample(self, geometry):
        s0 = attr_float(geometry, 's')
        x0 = attr_float(geometry, 'x')
        y0 = attr_float(geometry, 'y')
        h0 = attr_float(geometry, 'hdg')
        length = attr_float(geometry, 'length')
        if len(geometry) == 0 or length <= 0.0:
            return
        kind = geometry[0]
        steps = max(1, int(math.ceil(length / SAMPLE_STEP)))

        if kind.tag == 'line' or (kind.tag == 'arc' and abs(attr_float(kind, 'curvature')) < 1e-12):
            for i in range(steps + 1):
                u = length * i / steps
                self._add(s0 + u, x0 + u * math.cos(h0), y0 + u * math.sin(h0), h0)

        elif kind.tag == 'arc':
            k = attr_float(kind, 'curvature')
            for i in range(steps + 1):
                u = length * i / steps
                h = h0 + k * u
                self._add(s0 + u, x0 + (math.sin(h) - math.sin(h0)) / k,
                          y0 - (math.cos(h) - math.cos(h0)) / k, h)

        elif kind.tag == 'spiral':
            c0 = attr_float(kind, 'curvStart')
            c1 = attr_float(kind, 'curvEnd')
            rate = (c1 - c0) / length
            fine = max(steps * 8, 16)
            x, y = x0, y0
            self._add(s0, x, y, h0)
            for i in range(1, fine + 1):
                u_mid = length * (i - 0.5) / fine
                h_mid = h0 + c0 * u_mid + 0.5 * rate * u_mid * u_mid
                x += math.cos(h_mid) * length / fine
                y += math.sin(h_mid) * length / fine
                if i % 8 == 0 or i == fine:
                    u = length * i / fine
                    self._add(s0 + u, x, y, h0 + c0 * u + 0.5 * rate * u * u)

        elif kind.tag in ('poly3', 'paramPoly3'):
            self._sample_polynomial(kind, s0, x0, y0, h0, length, steps)

    def _sample_polynomial(self, kind, s0, x0, y0, h0, length, steps):
        fine = max(steps * 8, 64)
        if kind.tag == 'poly3':
            v = [attr_float(kind, name) for name in 'abcd']

            def local(p):
                return p, cubic(v, p), 1.0, v[1] + 2 * v[2] * p + 3 * v[3] * p * p
            # Walk u until the arc length reaches the geometry length.
            p_end, arc, p = 0.0, 0.0, 0.0
            du = length / fine
            while arc < length and p < 10.0 * length:
                slope = local(p + 0.5 * du)[3]
                arc += du * math.sqrt(1.0 + slope * slope)
                p += du
            p_end = p
        else:
            cu = [attr_float(kind, name + 'U') for name in 'abcd']
            cv = [attr_float(kind, name + 'V') for name in 'abcd']

            def local(p):
                return (cubic(cu, p), cubic(cv, p),
                        cu[1] + 2 * cu[2] * p + 3 * cu[3] * p * p,
                        cv[1] + 2 * cv[2] * p + 3 * cv[3] * p * p)
            p_end = 1.0 if kind.get('pRange') == 'normalized' else length

        points = []
        arc = 0.0
        prev = None
        for i in range(fine + 1):
            p = p_end * i / fine
            lu, lv, du_dp, dv_dp = local(p)
            gx = x0 + lu * math.cos(h0) - lv * math.sin(h0)
            gy = y0 + lu * math.sin(h0) + lv * math.cos(h0)
            if prev is not None:
                arc += math.hypot(gx - prev[0], gy - prev[1])
            prev = (gx, gy)
            points.append((arc, gx, gy, h0 + math.atan2(dv_dp, du_dp)))
        scale = length / arc if arc > 0.0 else 1.0
        for i, (a, gx, gy, h) in enumerate(points):
            if i % 8 == 0 or i == fine:
                self._add(s0 + a * scale, gx, gy, h)

    def evaluate(self, s):
        """Returns (x, y, heading) of the reference line at s."""
        s = min(max(s, self.s[0]), self.s[-1])
        i = bisect.bisect_right(self.s, s) - 1
        i = min(max(i, 0), len(self.s) - 2) if len(self.s) > 1 else 0
        if len(self.s) == 1:
            return self.x[0], self.y[0], self.hdg[0]
        span = self.s[i + 1] - self.s[i]
        f = (s - self.s[i]) / span if span > 0.0 else 0.0
        hdg = self.hdg[i] + f * wrap_angle(self.hdg[i + 1] - self.hdg[i])
        return (self.x[i] + f * (self.x[i + 1] - self.x[i]),
                self.y[i] + f * (self.y[i + 1] - self.y[i]), hdg)

    def project(self, px, py):
        """Returns (s, t, interior) of the point's projection on the reference line."""
        best_i, best_d = 0, float('inf')
        for i in range(len(self.s)):
            d = (self.x[i] - px) ** 2 + (self.y[i] - py) ** 2
            if d < best_d:
                best_i, best_d = i, d
        best_d, best_s, best_inside = float('inf'), None, False
        for i in (best_i - 1, best_i):
            if i < 0 or i + 1 >= len(self.s):
                continue
            ax, ay = self.x[i], self.y[i]
            bx, by = self.x[i + 1], self.y[i + 1]
            seg = (bx - ax) ** 2 + (by - ay) ** 2
            f = ((px - ax) * (bx - ax) + (py - ay) * (by - ay)) / seg if seg > 0.0 else 0.0
            inside = 0.0 <= f <= 1.0
            f = min(max(f, 0.0), 1.0)
            fx, fy = ax + f * (bx - ax), ay + f * (by - ay)
            d = (px - fx) ** 2 + (py - fy) ** 2
            if d < best_d:
                best_d, best_s, best_inside = d, self.s[i] + f * (self.s[i + 1] - self.s[i]), inside
        if best_s is None:
            return self.s[0], 0.0, False
        s = best_s
        x, y, hdg = self.evaluate(s)
        t = -(px - x) * math.sin(hdg) + (py - y) * math.cos(hdg)
        interior = best_inside or 0.01 < s < self.length - 0.01
        return s, t, interior


# ==============================================================================
# -- Road model ----------------------------------------------------------------
# ==============================================================================

class Road:
    """The parts of an OpenDRIVE road the conversion needs."""

    def __init__(self, elem):
        self.elem = elem
        self.id = elem.get('id')
        self.junction = elem.get('junction', '-1')
        self.rule = elem.get('rule', 'RHT').upper()
        self.length = attr_float(elem, 'length')
        link = elem.find('link')
        self.links = {end: self._read_link(link, tag) for tag, end in (('predecessor', 'start'),
                                                                       ('successor', 'end'))}
        lanes = elem.find('lanes')
        self.lane_offsets = []
        self.sections = []
        if lanes is not None:
            self.lane_offsets = sorted(
                (attr_float(o, 's'), [attr_float(o, n) for n in 'abcd'])
                for o in lanes.findall('laneOffset'))
            for section in lanes.findall('laneSection'):
                lane_elems = {}
                for side in ('left', 'center', 'right'):
                    node = section.find(side)
                    if node is not None:
                        for lane in node.findall('lane'):
                            lane_elems[int(lane.get('id'))] = lane
                self.sections.append((attr_float(section, 's'), lane_elems))
            self.sections.sort(key=lambda item: item[0])
        self._geometry = None

    @staticmethod
    def _read_link(link, tag):
        """Returns (elementType, elementId, contactPoint) of a road link, or None."""
        node = None if link is None else link.find(tag)
        if node is None:
            return None
        return (node.get('elementType', 'road'), node.get('elementId'), node.get('contactPoint'))

    @property
    def is_junction(self):
        """Whether the road belongs to a junction."""
        return self.junction != '-1'

    @property
    def geometry(self):
        """The sampled reference line, built on first use."""
        if self._geometry is None:
            self._geometry = RoadGeometry(self.elem)
        return self._geometry

    def section_at(self, s):
        """Returns the (s, lanes) of the lane section at s."""
        index = 0
        for i, (section_s, _) in enumerate(self.sections):
            if section_s <= s + 1e-9:
                index = i
        return self.sections[index] if self.sections else (0.0, {})

    def lanes_at(self, s):
        """Returns the lanes of the lane section at s, by id."""
        return self.section_at(s)[1]

    def lane_offset(self, s):
        """Returns the lane offset at s."""
        offset = 0.0
        for start, record in self.lane_offsets:
            if start <= s + 1e-9:
                offset = cubic(record, s - start)
        return offset

    def lane_width(self, lane, ds):
        """Returns the width of a lane at ds from the start of its section."""
        width = 0.0
        records = sorted((attr_float(w, 'sOffset'), [attr_float(w, n) for n in 'abcd'])
                         for w in lane.findall('width'))
        for start, record in records:
            if start <= ds + 1e-9:
                width = cubic(record, ds - start)
        return max(width, 0.0)

    def lane_boundaries(self, s):
        """Returns the t of the boundaries on each side: [offset, outer edge of lane 1, ...]."""
        section_s, lanes = self.section_at(s)
        ds = s - section_s
        offset = self.lane_offset(s)
        left, right = [offset], [offset]
        lane_id = 1
        while lane_id in lanes:
            left.append(left[-1] + self.lane_width(lanes[lane_id], ds))
            lane_id += 1
        lane_id = -1
        while lane_id in lanes:
            right.append(right[-1] - self.lane_width(lanes[lane_id], ds))
            lane_id -= 1
        return left, right

    def mirror_t(self, s, t):
        """Moves t to the same place in the lane with the opposite id, or past the opposite edge."""
        left, right = self.lane_boundaries(s)
        offset = left[0]
        if t >= offset:
            here, there = left, right
        else:
            here, there = right, left
        distance = abs(t - offset)
        edges = [abs(b - offset) for b in here]
        other = [abs(b - offset) for b in there]
        sign = 1.0 if there is left else -1.0
        if distance >= edges[-1]:
            return offset + sign * (other[-1] + distance - edges[-1])
        k = 1
        while k < len(edges) and edges[k] <= distance:
            k += 1
        if k >= len(other):
            return 2.0 * offset - t
        width = edges[k] - edges[k - 1]
        fraction = (distance - edges[k - 1]) / width if width > 0.0 else 0.5
        return offset + sign * (other[k - 1] + fraction * (other[k] - other[k - 1]))

    def is_driving(self, lane_id):
        """Whether the lane carries traffic in any section."""
        return any(lane_id in lanes and (lanes[lane_id].get('type') or '').lower() in DRIVING_TYPES
                   for _, lanes in self.sections)

    def driving_extent(self, s):
        """Returns the lowest and highest t covered by driving lanes at s, or None."""
        left, right = self.lane_boundaries(s)
        lanes = self.lanes_at(s)
        ts = []
        for k in range(1, len(left)):
            if (lanes[k].get('type') or '').lower() in DRIVING_TYPES:
                ts += [left[k - 1], left[k]]
        for k in range(1, len(right)):
            if (lanes[-k].get('type') or '').lower() in DRIVING_TYPES:
                ts += [right[k - 1], right[k]]
        return (min(ts), max(ts)) if ts else None

    def one_way_side(self, s):
        """Returns 1 or -1 when every driving lane at s is on that side, or None."""
        sides = {1 if lane_id > 0 else -1 for lane_id, lane in self.lanes_at(s).items()
                 if lane_id != 0 and (lane.get('type') or '').lower() in DRIVING_TYPES}
        return sides.pop() if len(sides) == 1 else None

    def near_exit_junction(self, s, rule, junction_roads):
        """Whether s is close to the junction a one-way road's traffic leaves into under rule."""
        side = self.one_way_side(s)
        if side is None:
            return False
        end = 'end' if is_positive_direction(side, rule) else 'start'
        link = self.links[end]
        if link is None or not (link[0] == 'junction' or link[1] in junction_roads):
            return False
        distance = self.length - s if end == 'end' else s
        return distance <= min(NEAR_JUNCTION, 0.5 * self.length)

    def lane_link(self, lane_id, end):
        """Returns the id of the lane linked to lane_id at the given end of the road."""
        lanes = self.sections[0][1] if end == 'start' else self.sections[-1][1]
        lane = lanes.get(lane_id)
        if lane is None:
            return None
        link = lane.find('link')
        node = None if link is None else link.find('predecessor' if end == 'start' else 'successor')
        return None if node is None else int(node.get('id'))

    def entry(self, lane_id, rule):
        """Returns the end where traffic on the lane enters the road."""
        return 'start' if is_positive_direction(lane_id, rule) else 'end'

    def heading_change(self):
        """Returns the change of heading from the road's start to its end."""
        geometry = self.geometry
        return wrap_angle(geometry.evaluate(self.length)[2] - geometry.evaluate(0.0)[2])


def find_root(parent, i):
    """Returns the root of i in a union-find parent list, compressing the path."""
    while parent[i] != i:
        parent[i] = parent[parent[i]]
        i = parent[i]
    return i


def relation(road, lane_id, rule):
    """Classifies the movement along a junction lane as left, right, straight or uturn."""
    change = road.heading_change()
    if not is_positive_direction(lane_id, rule):
        change = -change
    if abs(change) >= UTURN_THRESHOLD:
        return 'uturn'
    if abs(change) <= STRAIGHT_THRESHOLD:
        return 'straight'
    return 'left' if change > 0.0 else 'right'


# ==============================================================================
# -- Converter -----------------------------------------------------------------
# ==============================================================================

class Converter:
    """Converts a parsed OpenDRIVE tree to the opposite traffic side."""

    def __init__(self, root):
        self.root = root
        self.roads = {}
        for road_elem in root.findall('road'):
            road = Road(road_elem)
            self.roads[road.id] = road
        rules = {road.rule for road in self.roads.values()}
        if len(rules) != 1:
            raise ValueError('the map mixes RHT and LHT roads; convert maps with a single rule only')
        self.source = rules.pop()
        self.target = 'LHT' if self.source == 'RHT' else 'RHT'
        self.junction_lanes = defaultdict(set)
        self.stats = defaultdict(int)
        self.warnings = []
        self.approach_of = {}
        self.approach_axis = {}
        self.signal_arms = defaultdict(set)
        self.signal_new_arms = defaultdict(lambda: defaultdict(int))
        self.removed = []

    def warn(self, message):
        """Records a warning for the summary."""
        self.warnings.append(message)

    # -- Junction lanes --------------------------------------------------------

    def collect_junction_lanes(self):
        """Keeps the junction lanes the connections link, which are the ones traffic uses."""
        for junction in self.root.findall('junction'):
            for connection in junction.findall('connection'):
                road = self.roads.get(connection.get('connectingRoad'))
                if road is None:
                    continue
                for lane_link in connection.findall('laneLink'):
                    lane_id = int(lane_link.get('to'))
                    if road.is_driving(lane_id):
                        self.junction_lanes[road.id].add(lane_id)

    def road_end(self, road, lane_id, rule):
        """Returns the (road, contact point) traffic on a junction lane comes from."""
        link = road.links[road.entry(lane_id, rule)]
        if link is None or link[0] != 'road' or link[1] not in self.roads:
            return None
        return (link[1], link[2] or 'end')

    def arm(self, road, lane_id, rule):
        """Returns the approach traffic on a junction lane comes from."""
        return self.approach_of.get(self.road_end(road, lane_id, rule))

    def build_approaches(self):
        """Groups the road ends around each junction into approaches."""
        # Both carriageways of a divided road form one approach: the rule flip swaps their roles.
        ends = defaultdict(set)
        for road_id, lanes in self.junction_lanes.items():
            road = self.roads[road_id]
            for lane_id in lanes:
                for rule in (self.source, self.target):
                    end = self.road_end(road, lane_id, rule)
                    if end is not None:
                        ends[road.junction].add(end)
        for junction_id, junction_ends in ends.items():
            frames = []
            for road_id, contact in sorted(junction_ends):
                road = self.roads[road_id]
                s = 0.0 if contact == 'start' else road.length
                x, y, hdg = road.geometry.evaluate(s)
                extent = road.driving_extent(s) or (0.0, 0.0)
                into = hdg if contact == 'end' else hdg + math.pi
                points = [(x - t * math.sin(hdg), y + t * math.cos(hdg)) for t in extent]
                centre = (0.5 * (points[0][0] + points[1][0]), 0.5 * (points[0][1] + points[1][1]))
                frames.append(((road_id, contact), into, centre, points))
            parent = list(range(len(frames)))
            for i, (_, into_i, c_i, _) in enumerate(frames):
                for j in range(i + 1, len(frames)):
                    _, into_j, c_j, _ = frames[j]
                    if abs(wrap_angle(into_i - into_j)) > APPROACH_ANGLE:
                        continue
                    dx, dy = c_j[0] - c_i[0], c_j[1] - c_i[1]
                    lon = dx * math.cos(into_i) + dy * math.sin(into_i)
                    lat = -dx * math.sin(into_i) + dy * math.cos(into_i)
                    if abs(lon) < APPROACH_LONGITUDINAL and abs(lat) < APPROACH_LATERAL:
                        parent[find_root(parent, j)] = find_root(parent, i)
            groups = defaultdict(list)
            for i, frame in enumerate(frames):
                groups[find_root(parent, i)].append(frame)
            for root_index, members in groups.items():
                approach = (junction_id, frames[root_index][0])
                into = frames[root_index][1]
                nx, ny = -math.sin(into), math.cos(into)
                ox, oy = frames[root_index][2]
                lateral = [(px - ox) * nx + (py - oy) * ny for m in members for px, py in m[3]]
                mid = 0.5 * (min(lateral) + max(lateral))
                self.approach_axis[approach] = (ox + mid * nx, oy + mid * ny, into)
                for member in members:
                    self.approach_of[member[0]] = approach
                if len(members) > 1:
                    self.stats['approaches with several roads'] += 1

    # -- Signal references -----------------------------------------------------

    def rebuild_junction_references(self):
        """Rebuilds the signal references on junction lanes for the new driving direction."""
        arm_signals = defaultdict(lambda: defaultdict(set))
        arm_relations = defaultdict(set)
        lane_signals = defaultdict(set)

        for road_id, lanes in self.junction_lanes.items():
            road = self.roads[road_id]
            for lane_id in lanes:
                arm = self.arm(road, lane_id, self.source)
                if arm is not None:
                    arm_relations[arm].add(relation(road, lane_id, self.source))

        for road in self.roads.values():
            if not road.is_junction:
                continue
            signals = road.elem.find('signals')
            if signals is None:
                continue
            for elem in list(signals):
                if elem.tag not in ('signal', 'signalReference'):
                    continue
                signal_id = elem.get('id')
                lanes = []
                for validity in elem.findall('validity'):
                    lanes += lane_range(int(validity.get('fromLane')), int(validity.get('toLane')))
                for lane_id in lanes:
                    if lane_id not in self.junction_lanes.get(road.id, ()):
                        continue
                    arm = self.arm(road, lane_id, self.source)
                    if arm is None:
                        continue
                    arm_signals[arm][relation(road, lane_id, self.source)].add(signal_id)
                    lane_signals[(road.id, lane_id)].add(signal_id)
                    self.signal_arms[signal_id].add(arm)
                if elem.tag == 'signalReference':
                    signals.remove(elem)
                    self.stats['junction references removed'] += 1
                elif lanes:
                    for validity in elem.findall('validity'):
                        elem.remove(validity)
                    elem.insert(0, ET.Element('validity', {'fromLane': '0', 'toLane': '0'}))

        assigned = defaultdict(lambda: defaultdict(list))
        fallback = []
        for road_id in sorted(self.junction_lanes, key=lambda x: int(x) if x.isdigit() else x):
            road = self.roads[road_id]
            for lane_id in sorted(self.junction_lanes[road_id]):
                arm = self.arm(road, lane_id, self.target)
                if arm is None:
                    continue
                if arm in arm_signals:
                    # An LHT right turn crosses traffic like an RHT left turn, so it takes that signal.
                    role = MIRRORED_RELATION[relation(road, lane_id, self.target)]
                    signals = arm_signals[arm].get(role)
                    if not signals:
                        if role in arm_relations[arm]:
                            continue
                        signals = set().union(*arm_signals[arm].values())
                    for signal_id in signals:
                        assigned[road_id][signal_id].append(lane_id)
                        self.signal_new_arms[signal_id][arm] += 1
                elif arm not in arm_relations:
                    fallback.append((road_id, lane_id, arm))

        # A one-way approach that only took traffic out keeps the signals of the lanes it now feeds,
        # preferring those left without lanes. Each lane keeps its phase, so no conflict appears.
        used = set(self.signal_new_arms)
        for road_id, lane_id, arm in fallback:
            signals = lane_signals.get((road_id, lane_id), set())
            orphans = signals - used
            if signals and not orphans:
                self.stats['lanes sharing a signal with another approach'] += 1
            for signal_id in orphans or signals:
                assigned[road_id][signal_id].append(lane_id)
                self.signal_new_arms[signal_id][arm] += 1

        for road_id in sorted(assigned, key=lambda x: int(x) if x.isdigit() else x):
            road = self.roads[road_id]
            per_signal = assigned[road_id]
            if not per_signal:
                continue
            signals = road.elem.find('signals')
            if signals is None:
                signals = ET.SubElement(road.elem, 'signals')
            for signal_id in sorted(per_signal):
                lanes = per_signal[signal_id]
                entry = road.entry(lanes[0], self.target)
                s = min(1.0, 0.5 * road.length)
                s = s if entry == 'start' else road.length - s
                reference = ET.SubElement(signals, 'signalReference', {
                    'id': signal_id, 's': fmt(s), 't': fmt(0.0),
                    'orientation': '+' if lanes[0] > 0 else '-'})
                for lane_id in lanes:
                    ET.SubElement(reference, 'validity',
                                  {'fromLane': str(lane_id), 'toLane': str(lane_id)})
                self.stats['junction references added'] += 1

    # -- Signals and objects ---------------------------------------------------

    def negate_validities(self, road, elem):
        """Moves validities to the lanes with the opposite id, keeping the direction of travel."""
        s = attr_float(elem, 's')
        lanes = road.lanes_at(s)
        for validity in elem.findall('validity'):
            new = []
            for name in ('fromLane', 'toLane'):
                lane_id = -int(validity.get(name))
                if lane_id != 0 and lane_id not in lanes:
                    same_side = [l for l in lanes if l * lane_id > 0]
                    if same_side:
                        lane_id = max(same_side, key=abs) if abs(lane_id) > max(map(abs, same_side)) \
                            else min(same_side, key=abs)
                new.append(lane_id)
            validity.set('fromLane', str(new[0]))
            validity.set('toLane', str(new[1]))

    def remove_signal(self, signal_id):
        """Removes a signal, the references to it and the controller entries that name it."""
        for road in self.roads.values():
            signals = road.elem.find('signals')
            if signals is None:
                continue
            for elem in list(signals):
                if elem.get('id') == signal_id and elem.tag in ('signal', 'signalReference'):
                    signals.remove(elem)
        for controller in self.root.findall('controller'):
            for control in controller.findall('control'):
                if control.get('signalId') == signal_id:
                    controller.remove(control)
            if not controller.findall('control'):
                self.root.remove(controller)
                for junction in self.root.findall('junction'):
                    for ref in junction.findall('controller'):
                        if ref.get('id') == controller.get('id'):
                            junction.remove(ref)

    @staticmethod
    def is_junction_element(elem):
        """Whether an element belongs to a junction: a stop, yield, light, stop line or road paint."""
        kind = elem.get('type') or ''
        return (kind in JUNCTION_SIGNAL_TYPES or kind.startswith('1000') or kind == 'roadMark' or
                bool(JUNCTION_ELEMENT.search(elem.get('name') or '')))

    def keep_on_one_way_road(self, road, elem, heading_attr):
        """Keeps an element on its side of a reversed one-way road and turns it around."""
        # A reversed one-way road keeps its kerb on the same side, so only the facing turns around.
        # Information signs keep their distance from the road's entry, which is now the other end.
        if not self.is_junction_element(elem) and elem.find('positionInertial') is None and \
                elem.find('repeat') is None:
            old_s = attr_float(elem, 's')
            elem.set('s', fmt(max(0.0, road.length - old_s)))
            for corner in elem.iter('cornerRoad'):
                corner.set('s', fmt(max(0.0, road.length - attr_float(corner, 's'))))
            self.stats['signs moved to the new entry of one-way roads'] += 1
        if elem.get(heading_attr) is not None:
            elem.set(heading_attr, fmt(wrap_angle(attr_float(elem, heading_attr) + math.pi)))
        inertial = elem.find('positionInertial')
        if inertial is not None:
            inertial.set('hdg', fmt(wrap_angle(attr_float(inertial, 'hdg') + math.pi)))

    def junction_road_ids(self):
        """Returns the ids of the roads inside junctions."""
        return {road.id for road in self.roads.values() if road.is_junction}

    def mirror_in_road(self, road, elem, heading_attr):
        """Mirrors an element across its road into the lane with the opposite id."""
        s = attr_float(elem, 's')
        elem.set('t', fmt(road.mirror_t(s, attr_float(elem, 't'))))
        if elem.get(heading_attr) is not None:
            elem.set(heading_attr, fmt(wrap_angle(-attr_float(elem, heading_attr))))
        flip_orientation(elem)

    def approach_roads(self, approach):
        """Returns the ids of the roads that form an approach."""
        return {end[0] for end, group in self.approach_of.items() if group == approach}

    @staticmethod
    def transfer(old, new, px, py, heading):
        """Mirrors a pose across the old approach axis and moves it to the new approach."""
        dx, dy = px - old[0], py - old[1]
        lon = dx * math.cos(old[2]) + dy * math.sin(old[2])
        lat = -(-dx * math.sin(old[2]) + dy * math.cos(old[2]))
        local = wrap_angle(heading - old[2])
        return (new[0] + lon * math.cos(new[2]) - lat * math.sin(new[2]),
                new[1] + lon * math.sin(new[2]) + lat * math.cos(new[2]),
                wrap_angle(new[2] - local))

    def find_road_for(self, px, py, preferred):
        """Finds the road a point projects onto, preferring the given one."""
        candidates = [preferred] + [r for r in self.roads.values() if r is not preferred]
        best, best_t = None, float('inf')
        for road in candidates:
            geometry = road.geometry
            if road is not preferred:
                margin = 30.0
                if (px < min(geometry.x) - margin or px > max(geometry.x) + margin or
                        py < min(geometry.y) - margin or py > max(geometry.y) + margin):
                    continue
            s, t, interior = geometry.project(px, py)
            if not interior:
                continue
            if road is preferred and abs(t) < 30.0:
                return road, s, t
            if best is None or abs(t) < best_t:
                best, best_t = (road, s, t), abs(t)
        return best

    def move_signal_across_arm(self, road, elem, old, new, heading_attr='hOffset', container='signals'):
        """Mirrors an element across one approach and moves it to another, onto the road below it."""
        geometry = road.geometry
        s = attr_float(elem, 's')
        x, y, hdg = geometry.evaluate(s)
        t = attr_float(elem, 't')
        px, py = x - t * math.sin(hdg), y + t * math.cos(hdg)
        heading = hdg + attr_float(elem, heading_attr)
        nx, ny, nheading = self.transfer(old, new, px, py, heading)
        found = self.find_road_for(nx, ny, road)
        if found is None:
            self.warn(f"{elem.tag} {elem.get('id')} on road {road.id}: no road under its mirrored position, "
                      'mirrored in the road instead')
            self.mirror_in_road(road, elem, heading_attr)
            return
        new_road, new_s, new_t = found
        new_hdg = new_road.geometry.evaluate(new_s)[2]
        elem.set('s', fmt(new_s))
        elem.set('t', fmt(new_t))
        elem.set(heading_attr, fmt(wrap_angle(nheading - new_hdg)))
        flip_orientation(elem)
        for corner in elem.iter('cornerLocal'):
            corner.set('v', fmt(-attr_float(corner, 'v')))
        inertial = elem.find('positionInertial')
        if inertial is not None:
            ix, iy, ih = self.transfer(old, new, attr_float(inertial, 'x'),
                                       attr_float(inertial, 'y'), attr_float(inertial, 'hdg'))
            inertial.set('x', fmt(ix))
            inertial.set('y', fmt(iy))
            inertial.set('hdg', fmt(ih))
        if new_road is not road:
            road.elem.find(container).remove(elem)
            parent = new_road.elem.find(container)
            if parent is None:
                parent = ET.SubElement(new_road.elem, container)
            parent.append(elem)
            self.stats[f'{container} moved to another road'] += 1

    def convert_signals(self):
        """Moves every signal and road reference to match the new driving direction."""
        # Snapshot first: a signal can move to a road the loop has not reached yet.
        elements = []
        for road in self.roads.values():
            signals = road.elem.find('signals')
            if signals is not None:
                elements += [(road, elem) for elem in signals]
        for road, elem in elements:
            if elem.tag == 'signalReference':
                # Junction references were rebuilt; the others keep their direction of travel.
                if road.is_junction:
                    continue
                elem.set('t', fmt(-attr_float(elem, 't')))
                flip_orientation(elem)
                self.negate_validities(road, elem)
                self.stats['road references mirrored'] += 1
                continue
            if elem.tag != 'signal':
                continue
            arms = self.signal_arms.get(elem.get('id'), set())
            new_arms = self.signal_new_arms.get(elem.get('id'), {})
            approach = next(iter(arms)) if len(arms) == 1 else None
            # A signal shared by two approaches stands at the one where it controls most lanes.
            new_approach = max(new_arms, key=new_arms.get) if new_arms else approach
            if approach is not None and not new_arms:
                if all(self.roads[r].one_way_side(
                        0.0 if end[1] == 'start' else self.roads[r].length) is not None
                       for end, group in self.approach_of.items() if group == approach
                       for r in [end[0]]):
                    # Its approach is a one-way road that now only takes traffic out of the junction.
                    self.remove_signal(elem.get('id'))
                    label = elem.get('name') or elem.get('type')
                    self.removed.append(f"signal {elem.get('id')} ({label}): its one-way approach now leaves "
                                        'the junction')
                    continue
                self.warn(f"signal {elem.get('id')} controls no lane after the conversion: its approach only "
                          'takes traffic out now')
            if not arms and not road.is_junction and road.one_way_side(attr_float(elem, 's')) is not None:
                if self.is_junction_element(elem) and road.near_exit_junction(
                        attr_float(elem, 's'), self.target, self.junction_road_ids()):
                    self.remove_signal(elem.get('id'))
                    label = elem.get('name') or elem.get('type')
                    self.removed.append(f"signal {elem.get('id')} ({label}) on one-way road {road.id}: it stood "
                                        'where traffic now leaves the junction')
                else:
                    self.keep_on_one_way_road(road, elem, 'hOffset')
                    self.stats['signals turned around on one-way roads'] += 1
                continue
            if approach is not None and (
                    new_approach != approach or self.approach_roads(approach) != {road.id}):
                self.move_signal_across_arm(road, elem, self.approach_axis[approach],
                                            self.approach_axis[new_approach])
                if new_approach != approach:
                    self.stats['signals moved to another approach'] += 1
                else:
                    self.stats['signals mirrored across their approach'] += 1
            else:
                if road.is_junction and not arms:
                    self.warn(f"signal {elem.get('id')} on junction road {road.id} controls no lane; mirrored "
                              'in the road')
                self.mirror_in_road(road, elem, 'hOffset')
                inertial = elem.find('positionInertial')
                if inertial is not None:
                    x, y, hdg = road.geometry.evaluate(attr_float(elem, 's'))
                    ix, iy, ih = self.transfer((x, y, hdg), (x, y, hdg), attr_float(inertial, 'x'),
                                               attr_float(inertial, 'y'), attr_float(inertial, 'hdg'))
                    inertial.set('x', fmt(ix))
                    inertial.set('y', fmt(iy))
                    inertial.set('hdg', fmt(ih))
                if not road.is_junction:
                    self.negate_validities(road, elem)
                self.stats['signals mirrored in their road'] += 1

    def convert_objects(self):
        """Moves, turns or removes the objects to match the new driving direction."""
        junction_roads = self.junction_road_ids()
        # Snapshot first: a junction object can move to a road the loop has not reached yet.
        elements = []
        for road in self.roads.values():
            objects = road.elem.find('objects')
            if objects is not None:
                elements += [(road, objects, elem) for elem in objects.findall('object')]
        for road, objects, elem in elements:
            kind = (elem.get('type') or '').lower()
            name = elem.get('name') or ''
            if kind in KEPT_OBJECT_TYPES or any(k in name.lower() for k in KEPT_OBJECT_NAMES):
                self.stats['objects kept'] += 1
                continue
            s = attr_float(elem, 's')
            approach = None
            if road.is_junction:
                end = 'start' if s < 0.5 * road.length else 'end'
                link = road.links[end]
                if link is not None and link[0] == 'road':
                    approach = self.approach_of.get((link[1], link[2] or 'end'))
            if approach is not None:
                # Mirror it across the approach at the nearer end, as junction lights are.
                axis = self.approach_axis[approach]
                self.move_signal_across_arm(road, elem, axis, axis, 'hdg', 'objects')
                self.stats['junction objects mirrored across their approach'] += 1
            elif not road.is_junction and road.one_way_side(s) is not None:
                if self.is_junction_element(elem) and road.near_exit_junction(s, self.target, junction_roads):
                    objects.remove(elem)
                    self.removed.append(f"object {elem.get('id')} ({name}) on one-way road {road.id}: it stood "
                                        'where traffic now leaves the junction')
                else:
                    self.keep_on_one_way_road(road, elem, 'hdg')
                    self.stats['objects turned around on one-way roads'] += 1
                continue
            else:
                self.mirror_in_road(road, elem, 'hdg')
                for corner in elem.iter('cornerLocal'):
                    corner.set('v', fmt(-attr_float(corner, 'v')))
                for corner in elem.iter('cornerRoad'):
                    corner.set('t', fmt(road.mirror_t(attr_float(corner, 's'), attr_float(corner, 't'))))
                for repeat in elem.findall('repeat'):
                    for attr in ('tStart', 'tEnd'):
                        if repeat.get(attr) is not None:
                            repeat.set(attr, fmt(-attr_float(repeat, attr)))
                self.negate_validities(road, elem)
                self.stats['objects mirrored'] += 1
            match = ARROW_NAME.match(name)
            if match:
                elem.set('name', match.group(1) + ('R' if match.group(2) == 'L' else 'L'))
                self.stats['arrow stencils swapped'] += 1

    # -- Junction connections --------------------------------------------------

    def rebuild_connections(self):
        """Rebuilds the junction connections so each starts from the road that now feeds it."""
        for junction in self.root.findall('junction'):
            old = junction.findall('connection')
            if not old:
                continue
            insert_at = list(junction).index(old[0])
            tail = old[-1].tail
            for connection in old:
                junction.remove(connection)
            grouped = defaultdict(list)
            for road_id in sorted({c.get('connectingRoad') for c in old},
                                  key=lambda x: int(x) if x.isdigit() else x):
                road = self.roads.get(road_id)
                if road is None:
                    continue
                for lane_id in sorted(self.junction_lanes.get(road_id, ()), key=abs):
                    end = road.entry(lane_id, self.target)
                    link = road.links[end]
                    incoming_lane = road.lane_link(lane_id, end)
                    if link is None or link[0] != 'road' or incoming_lane is None:
                        continue
                    grouped[(link[1], road_id, end)].append((incoming_lane, lane_id))
            for index, ((incoming, connecting, end), lane_links) in enumerate(sorted(
                    grouped.items(), key=lambda item: (int(item[0][1]) if item[0][1].isdigit() else 0,
                                                       item[0][2]))):
                connection = ET.Element('connection', {
                    'id': str(index), 'incomingRoad': incoming,
                    'connectingRoad': connecting, 'contactPoint': end})
                for incoming_lane, lane_id in lane_links:
                    ET.SubElement(connection, 'laneLink',
                                  {'from': str(incoming_lane), 'to': str(lane_id)})
                connection.tail = tail
                junction.insert(insert_at + index, connection)
            self.stats['junction connections'] += len(grouped)

    # -- Roads -----------------------------------------------------------------

    def convert_roads(self):
        """Flips every road's rule and swaps the entry and exit lane types."""
        for road in self.roads.values():
            road.elem.set('rule', self.target)
            for lanes in road.sections:
                for lane in lanes[1].values():
                    lane_type = lane.get('type')
                    if lane_type in SWAPPED_LANE_TYPES:
                        lane.set('type', SWAPPED_LANE_TYPES[lane_type])
                        self.stats['lane types swapped'] += 1

    def repair_lane_links(self):
        """Drops the lane links the new driving direction follows to a lane that does not exist."""
        # LibCarla dereferences these as null lanes, and RHT never followed them.
        for road in self.roads.values():
            for index, (section_s, lanes) in enumerate(road.sections):
                for lane_id, lane in lanes.items():
                    link = lane.find('link')
                    if lane_id == 0 or link is None:
                        continue
                    forward = is_positive_direction(lane_id, self.target)
                    node = link.find('successor' if forward else 'predecessor')
                    if node is None or int(node.get('id')) == 0:
                        continue
                    target = int(node.get('id'))
                    inner = index < len(road.sections) - 1 if forward else index > 0
                    if inner:
                        others = road.sections[index + 1:] if forward else road.sections[:index]
                        exists = any(target in other for _, other in others)
                    else:
                        next_link = road.links['end' if forward else 'start']
                        if next_link is None or next_link[0] != 'road' or next_link[1] not in self.roads:
                            continue
                        exists = any(target in other for _, other in self.roads[next_link[1]].sections)
                    if not exists:
                        link.remove(node)
                        self.warn(f'road {road.id} lane {lane_id} (section at s={section_s:.2f}): dropped its '
                                  f'link to lane {target}, which does not exist')
                        self.stats['broken lane links dropped'] += 1

    def run(self):
        """Runs the whole conversion in place."""
        self.collect_junction_lanes()
        self.build_approaches()
        self.rebuild_junction_references()
        self.convert_signals()
        self.convert_objects()
        self.rebuild_connections()
        self.convert_roads()
        self.repair_lane_links()
        self.stats['roads'] = len(self.roads)


def main():
    """Converts the file given on the command line."""
    parser = argparse.ArgumentParser(description=__doc__.split('\n', maxsplit=1)[0])
    parser.add_argument('input', help='OpenDRIVE file to convert')
    parser.add_argument('output', help='file to write the converted map to')
    parser.add_argument('-q', '--quiet', action='store_true', help='print nothing but errors')
    args = parser.parse_args()

    tree = ET.parse(args.input)
    try:
        converter = Converter(tree.getroot())
    except ValueError as error:
        sys.exit(f'error: {error}')
    converter.run()
    tree.write(args.output, encoding='utf-8', xml_declaration=True)

    if not args.quiet:
        print(f'Converted {args.input} from {converter.source} to {converter.target}: {args.output}')
        for key in sorted(converter.stats):
            print(f'  {key}: {converter.stats[key]}')
        if converter.removed:
            print(f'  removed {len(converter.removed)} elements that make no sense under the new rule:')
            for removed in converter.removed:
                print('    ' + removed)
        for warning in converter.warnings:
            print('  warning: ' + warning)


if __name__ == '__main__':
    main()
