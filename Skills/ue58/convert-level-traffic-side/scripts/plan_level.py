#!/usr/bin/env python3
"""Plans the opposite-traffic copy of a CARLA level from its dump and the OpenDRIVE conversion.

Usage: plan_level.py --dump DIR --source-xodr RHT.xodr --target-xodr LHT.xodr --ops OPS.json
                     --target-level /Game/.../Map_LHT --out DIR

Writes plan.json, which apply_plan.py executes in the editor, report.md, and target.xodr: the target file with
the signals that moved with their light. Nothing in the project changes.
"""
# The planner is one pass over many actor kinds; splitting it would only scatter the geometry it shares.
# pylint: disable=too-many-locals,too-many-branches,too-many-statements,too-many-arguments,too-many-lines
# pylint: disable=too-many-positional-arguments,too-many-instance-attributes,import-outside-toplevel
# pylint: disable=unsubscriptable-object,too-few-public-methods,import-error,too-many-public-methods
# pylint: disable=too-many-return-statements

import argparse
import fnmatch
import json
import math
import os
import re
import struct
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict

import numpy as np

from semantic import VEHICLES, label as semantic_label

HERE = os.path.dirname(os.path.abspath(__file__))
RECIPES = os.path.join(HERE, '..', 'references', 'recipes.json')
PAINT_LIFT = 1.5
OPENDRIVE_TRIGGERS = 'OpenDriveTriggers'
# Signal types whose trigger boxes the server builds from the signal: yield, stop, speed limit.
OPENDRIVE_BOX_TYPES = ('205', '206', '274')
TIE_REACH = 480.0  # cm: the server ties a sign to a signal within 5 m; this leaves a margin
MERGE_WIDTH = 1.0  # m: a lane narrower than this is ending by merging into the one beside it
MERGE_REACH = 300.0  # m after a junction within which an exit lane that tapers away counts as a merge
GIVE_WAY_TYPES = ('205', '206')


def signal_type(tag, elem):
    """The signal type of an element; CARLA reads objects named Speed_N and Stencil_STOP as speed and stop signals."""
    name = (elem.get('name') or '').lower()
    if tag == 'object' and name.startswith('speed_'):
        return '274'
    if tag == 'object' and 'stencil_stop' in name:
        return '206'
    return elem.get('type') or ''
PAINT_REACH = 40.0


def wrap(angle):
    """Wraps degrees into [-180, 180)."""
    return (angle + 180.0) % 360.0 - 180.0


def ue_to_od(x, y):
    """UE centimetres, y down, to OpenDRIVE metres, y up."""
    return x / 100.0, -y / 100.0


def od_to_ue(x, y):
    """OpenDRIVE metres, y up, to UE centimetres, y down."""
    return x * 100.0, -y * 100.0


def matches(name, patterns):
    """Whether name matches any of the shell patterns."""
    return any(fnmatch.fnmatchcase(name, p) for p in patterns)


def short_class(actor):
    """The class name without its package path."""
    return actor['class'].split('.')[-1]


# ==============================================================================
# -- OpenDRIVE -----------------------------------------------------------------
# ==============================================================================

class OpenDrive:
    """Element poses and road lookups of one OpenDRIVE file, in UE coordinates."""

    def __init__(self, cx, path):
        self.cx = cx
        self.root = ET.parse(path).getroot()
        self.conv = cx.Converter(self.root)
        self.conv.collect_junction_lanes()
        self.conv.build_approaches()
        self.elements = self._elements()

    def _elements(self):
        cx = self.cx
        out = {}
        for road in self.conv.roads.values():
            for tag in ('signal', 'object'):
                for elem in road.elem.iter(tag):
                    if elem.get('id') is None or elem.get('s') is None:
                        continue
                    s, t = cx.attr_float(elem, 's'), cx.attr_float(elem, 't')
                    x, y, hdg = road.geometry.evaluate(s)
                    px, py = x - t * math.sin(hdg), y + t * math.cos(hdg)
                    heading = hdg + cx.attr_float(elem, 'hdg' if tag == 'object' else 'hOffset')
                    outline = []
                    for corner in elem.iter('cornerLocal'):
                        u, v = cx.attr_float(corner, 'u'), cx.attr_float(corner, 'v')
                        outline.append(od_to_ue(px + u * math.cos(heading) - v * math.sin(heading),
                                                py + u * math.sin(heading) + v * math.cos(heading)))
                    for corner in elem.iter('cornerRoad'):
                        cs, ct = cx.attr_float(corner, 's'), cx.attr_float(corner, 't')
                        rx, ry, rh = road.geometry.evaluate(cs)
                        outline.append(od_to_ue(rx - ct * math.sin(rh), ry + ct * math.cos(rh)))
                    ux, uy = od_to_ue(px, py)
                    out[f"{tag}:{elem.get('id')}"] = {
                        'name': elem.get('name') or '', 'type': signal_type(tag, elem), 'road': road.id,
                        'x': ux, 'y': uy, 'yaw': -math.degrees(heading),
                        'z': cx.attr_float(elem, 'zOffset') * 100.0,
                        'length': cx.attr_float(elem, 'length') * 100.0,
                        'width': cx.attr_float(elem, 'width') * 100.0, 'outline': outline}
        return out

    def road_under(self, x, y):
        """The road whose lanes cover a UE point, preferring roads outside junctions."""
        px, py = ue_to_od(x, y)
        best = None
        for road in self.conv.roads.values():
            g = road.geometry
            if px < min(g.x) - 30 or px > max(g.x) + 30 or py < min(g.y) - 30 or py > max(g.y) + 30:
                continue
            s, t, interior = g.project(px, py)
            if not interior or road.lane_at(s, t) is None:
                continue
            rank = (road.is_junction, abs(t))
            if best is None or rank < best[0]:
                best = (rank, road)
        return best[1] if best else None


class Ops:
    """Maps UE points the way the conversion moved each OpenDRIVE element."""

    def __init__(self, source, target, ops):
        self.source = source
        self.target = target
        self.ops = ops

    def kind(self, key):
        """The conversion's operation on an element: axis, road, turn, removed, or None when kept."""
        op = self.ops.get(key)
        if op is None:
            return None
        if key not in self.target.elements:
            return 'removed'
        return op['kind']

    def reflects(self, key):
        """Whether the element was mirrored, which turns left-handed geometry right-handed."""
        return self.kind(key) in ('axis', 'road')

    def mapper(self, key):
        """A function that maps a UE point the way the element moved."""
        op = self.ops.get(key)
        kind = self.kind(key)
        conv = self.source.conv
        if kind == 'axis':
            old, new, shift = op['old'], op['new'], op.get('shift', [0.0, 0.0])

            def axis(x, y):
                px, py = ue_to_od(x, y)
                nx, ny, _ = conv.transfer(old, new, px, py, 0.0)
                return od_to_ue(nx + shift[0], ny + shift[1])
            return axis
        if kind == 'road':
            return road_mirror(conv.roads[op['road']])
        if kind == 'turn':
            return rigid_mapper(self.source.elements[key], self.target.elements[key])
        return lambda x, y: (x, y)

    def correction(self, key):
        """A rigid fix from where the operation predicts an element to where the target file has it."""
        # Signals edited by hand in the target file move their actors with them.
        old, new = self.source.elements.get(key), self.target.elements.get(key)
        if old is None or new is None or self.kind(key) not in ('axis', 'road'):
            return None
        px, py = self.mapper(key)(old['x'], old['y'])
        if math.hypot(new['x'] - px, new['y'] - py) < 10.0:
            return None
        return new['x'] - px, new['y'] - py


def road_mirror(road):
    """Maps UE points into the lane with the opposite id of the road, lane by lane."""
    def mirror(x, y):
        px, py = ue_to_od(x, y)
        s, t, _ = road.geometry.project(px, py)
        t2 = road.mirror_t(s, t)
        rx, ry, h = road.geometry.evaluate(s)
        # A point past the road's end keeps its distance beyond it, instead of being pulled onto the end.
        ahead = (px - rx) * math.cos(h) + (py - ry) * math.sin(h)
        return od_to_ue(rx - t2 * math.sin(h) + ahead * math.cos(h), ry + t2 * math.cos(h) + ahead * math.sin(h))
    return mirror


def one_way_turn(road, x, y):
    """The rigid move of a reversed one-way road at a UE point: to the same distance from the other end,
    on the same side, turned around; returns the mapper and the change of yaw in degrees."""
    px, py = ue_to_od(x, y)
    s, t, _ = road.geometry.project(px, py)
    s2 = max(0.0, road.length - s)
    _, _, h = road.geometry.evaluate(s)
    rx, ry, h2 = road.geometry.evaluate(s2)
    nx, ny = od_to_ue(rx - t * math.sin(h2), ry + t * math.cos(h2))
    old = {'x': x, 'y': y, 'yaw': -math.degrees(h)}
    new = {'x': nx, 'y': ny, 'yaw': -math.degrees(h2) + 180.0}
    return rigid_mapper(old, new), new['yaw'] - old['yaw']


def crosses(a, b):
    """Whether two polylines of (x, y) points cross, ignoring their first metre where paths fan out."""
    def ccw(p, q, r):
        return (r[1] - p[1]) * (q[0] - p[0]) - (q[1] - p[1]) * (r[0] - p[0])
    for p1, p2 in zip(a[1:], a[2:]):
        for q1, q2 in zip(b[1:], b[2:]):
            if ccw(p1, p2, q1) * ccw(p1, p2, q2) < 0 and ccw(q1, q2, p1) * ccw(q1, q2, p2) < 0:
                return True
    return False


def one_way_map(road):
    """Maps UE points of a reversed one-way road to the same distance from its other end, on the same side."""
    def turn(x, y):
        px, py = ue_to_od(x, y)
        s, t, _ = road.geometry.project(px, py)
        rx, ry, h = road.geometry.evaluate(max(0.0, road.length - s))
        return od_to_ue(rx - t * math.sin(h), ry + t * math.cos(h))
    return turn


def reflected_yaw(road, x, y, yaw, normal_axis, along=10.0):
    """Yaw of an object reflected across a road, exactly: its facing axis mirrored about the road's direction at
    its place (measuring the mirror of a nearby point skews it where the lanes differ in width). An object that
    faces along the road, within along degrees, keeps its yaw, parallel to its counterpart across the road."""
    s = road.geometry.project(*ue_to_od(x, y))[0]
    heading = -math.degrees(road.geometry.evaluate(min(max(s, 0.0), road.length))[2])
    extra = 90.0 if normal_axis == 'y' else 0.0
    off = wrap(yaw + extra - heading)
    if min(abs(off), 180.0 - abs(off)) <= along:
        return wrap(yaw)
    return wrap(2.0 * heading - (yaw + extra) - extra)


def rigid_mapper(old, new):
    """Maps UE points rigidly from an element's old pose to its new one."""
    dyaw = math.radians(new['yaw'] - old['yaw'])
    c, s = math.cos(dyaw), math.sin(dyaw)

    def rigid(x, y):
        dx, dy = x - old['x'], y - old['y']
        return new['x'] + c * dx - s * dy, new['y'] + s * dx + c * dy
    return rigid


def mapped_yaw(f, x, y, yaw, normal_axis):
    """Yaw that keeps an object's face, along its local X or Y axis, facing the same traffic after f."""
    nx, ny = f(x, y)
    a = math.radians(yaw + (90.0 if normal_axis == 'y' else 0.0))
    fx, fy = f(x + 100.0 * math.cos(a), y + 100.0 * math.sin(a))
    return wrap(math.degrees(math.atan2(fy - ny, fx - nx)) - (90.0 if normal_axis == 'y' else 0.0))


# ==============================================================================
# -- Lanes (carla.Map, offline) ------------------------------------------------
# ==============================================================================

class Lanes:
    """Lane samples of a map for clearance and lane-type queries."""

    def __init__(self, carla, path):
        self.carla = carla
        with open(path, encoding='utf-8') as xodr:
            self.map = carla.Map(os.path.basename(path), xodr.read())
        samples = []
        for w in self.map.generate_waypoints(0.5):
            if w.lane_type != carla.LaneType.Driving:
                continue
            loc, fwd = w.transform.location, w.transform.get_forward_vector()
            samples.append((loc.x * 100, loc.y * 100, fwd.x, fwd.y, w.lane_width * 50))
        self.driving = np.array(samples)

    def clearance(self, x, y):
        """Distance in cm from a point to the nearest driving lane; negative inside one."""
        a = self.driving
        dx, dy = x - a[:, 0], y - a[:, 1]
        lon = dx * a[:, 2] + dy * a[:, 3]
        lat = -dx * a[:, 3] + dy * a[:, 2]
        near = np.abs(lon) < 30.0
        if not near.any():
            return 1e6
        return float((np.abs(lat[near]) - a[near, 4]).min())

    def waypoint(self, x, y, any_type=False):
        """The waypoint at a UE point; with any_type, of any lane type and only if the point is on a lane."""
        carla = self.carla
        loc = carla.Location(x / 100.0, y / 100.0, 0.0)
        if any_type:
            return self.map.get_waypoint(loc, project_to_road=False, lane_type=carla.LaneType.Any)
        return self.map.get_waypoint(loc)

    def vehicle_lane(self, x, y):
        """Whether a UE point lies in a lane a vehicle can be in: driving, parking, shoulder, biking and the like."""
        carla = self.carla
        t = carla.LaneType
        types = t.Driving | t.Parking | t.Shoulder | t.Biking | t.Bidirectional | t.Stop | t.Restricted | \
            t.Entry | t.Exit | t.OnRamp | t.OffRamp
        return self.map.get_waypoint(carla.Location(x / 100.0, y / 100.0, 0.0), project_to_road=False,
                                     lane_type=types) is not None

    def in_junction(self, x, y):
        """Whether a UE point lies on a lane of any type inside a junction."""
        carla = self.carla
        w = self.map.get_waypoint(carla.Location(x / 100.0, y / 100.0, 0.0), project_to_road=False,
                                  lane_type=carla.LaneType.Any)
        return w is not None and w.is_junction

    def outward(self, x, y):
        """The unit vector, in UE axes, from the nearest driving lane's centre line out through a point."""
        a = self.driving
        i = int(np.argmin((a[:, 0] - x) ** 2 + (a[:, 1] - y) ** 2))
        nx, ny = -a[i, 3], a[i, 2]
        side = 1.0 if (x - a[i, 0]) * nx + (y - a[i, 1]) * ny >= 0 else -1.0
        return side * nx, side * ny

    def conflicts(self, x, y, reach=60.0):
        """Whether the driving lane at a UE point leads, within reach metres, into a junction where one of its
        manoeuvres crosses or merges with a manoeuvre from another road."""
        carla = self.carla
        w = self.map.get_waypoint(carla.Location(x / 100.0, y / 100.0, 0.0))
        # A box at the entry can sit on the junction's own lanes: start from the approach lane behind it.
        back = 0
        while w is not None and w.is_junction and back < 30:
            prev = w.previous(1.0)
            w = prev[0] if prev else None
            back += 1
        # Every lane passed on the way in counts as the stop's own: a road shorter than a step can sit just
        # before the junction.
        travelled, own = 0.0, set()
        while w is not None and not w.is_junction and travelled < reach:
            own.add((w.road_id, w.lane_id))
            # A lane that narrows away ends by merging into the lane beside it: traffic there gives way.
            if w.lane_width < MERGE_WIDTH:
                return True
            nxt = w.next(0.25)
            w = nxt[0] if nxt else None
            travelled += 0.25
        if w is None or not w.is_junction:
            return False
        paths = []
        for start, end in w.get_junction().get_waypoints(carla.LaneType.Driving):
            # A short step back, so a road shorter than a metre before the junction is not skipped.
            prev = start.previous(0.2)
            # The road it really comes from: a connector can start on another junction lane of the same junction.
            steps = 0
            while prev and prev[0].is_junction and steps < 200:
                prev, steps = prev[0].previous(0.5), steps + 1
            source = (prev[0].road_id, prev[0].lane_id) if prev else None
            # Follow the manoeuvre out of the junction: a turn can run on several chained junction lanes.
            pts, cur = [start], start
            while cur.is_junction and len(pts) < 300:
                nxt = cur.next(1.0)
                if not nxt:
                    break
                cur = nxt[0]
                pts.append(cur)
            line = [(p.transform.location.x, p.transform.location.y) for p in pts]
            # The lane it leaves the junction on: two manoeuvres into the same lane merge.
            exit_lane = (cur.road_id, cur.lane_id) if not cur.is_junction else (end.road_id, end.lane_id)
            paths.append((source, exit_lane, line, cur if not cur.is_junction else None))
        mine = [p for p in paths if p[0] in own]
        roads = {road for road, _ in own}
        others = [p for p in paths if p[0] is not None and p[0][0] not in roads]
        if any(o_exit == m_exit or crosses(m_line, o_line)
               for _, m_exit, m_line, _ in mine for _, o_exit, o_line, _ in others):
            return True
        # An on-ramp often joins as a lane of its own that tapers away after the junction: a merge too.
        for _, _, _, out in mine:
            travelled = 0.0
            while out is not None and travelled < MERGE_REACH:
                if out.lane_width < MERGE_WIDTH:
                    return True
                if out.is_junction:
                    break
                nxt = out.next(1.0)
                out, travelled = (nxt[0] if nxt else None), travelled + 1.0
        return False

    def direction(self, x, y):
        """The unit travel direction, in UE axes, of the driving lane at a point, or None off them."""
        carla = self.carla
        w = self.map.get_waypoint(carla.Location(x / 100.0, y / 100.0, 0.0), project_to_road=False,
                                  lane_type=carla.LaneType.Driving)
        if w is None:
            return None
        f = w.transform.get_forward_vector()
        return f.x, f.y

    def turns(self, x, y):
        """The turns allowed from the driving lane at a point into the next junction, as a sorted tuple."""
        w = self.waypoint(x, y)
        travelled = 0.0
        while w is not None and not w.is_junction and travelled < 80.0:
            nxt = w.next(1.0)
            if not nxt:
                return ()
            w, travelled = nxt[0], travelled + 1.0
        if w is None or not w.is_junction:
            return ()
        # Start from the lane just before the junction, so every branch out of it is seen.
        prev = w.previous(1.0)
        start = prev[0] if prev else w
        out = set()
        for branch in start.next(1.0):
            yaw0 = branch.transform.rotation.yaw
            end, steps = branch, 0
            while end.is_junction and steps < 120:
                nxt = end.next(1.0)
                if not nxt:
                    break
                end, steps = nxt[0], steps + 1
            delta = wrap(end.transform.rotation.yaw - yaw0)
            out.add('straight' if abs(delta) < 35 else ('uturn' if abs(delta) > 150 else
                                                        ('right' if delta > 0 else 'left')))
        return tuple(sorted(out))


# ==============================================================================
# -- Meshes --------------------------------------------------------------------
# ==============================================================================

def read_mesh(path):
    """Reads a mesh dumped by dump_level.py: positions, triangles and material ids, by id."""
    with open(path, 'rb') as data:
        nv, nt = struct.unpack('<ii', data.read(8))
        positions = np.frombuffer(data.read(12 * nv), dtype='<f4').reshape(nv, 3).astype(np.float64)
        triangles = np.frombuffer(data.read(12 * nt), dtype='<i4').reshape(nt, 3)
        materials = np.frombuffer(data.read(4 * nt), dtype='<i4')
    return positions, triangles, materials


def planar_uv_map(mesh_file, world):
    """The 3x2 matrix mapping world (x, y, 1) to a mesh's UVs when they are a planar projection, from the
    STEM.uv file dump_level.py writes; None when there is none or the UVs are not planar."""
    path = mesh_file[:-len('.bin')] + '.uv'
    if not os.path.exists(path):
        return None
    uvs = np.fromfile(path, dtype='<f4').reshape(-1, 2).astype(np.float64)
    if len(uvs) != len(world) or len(uvs) < 3:
        return None
    a = np.c_[world[:, :2], np.ones(len(world))]
    uv_map = np.linalg.lstsq(a, uvs, rcond=None)[0]
    return uv_map if np.abs(a @ uv_map - uvs).max() < 0.01 else None


def actor_matrix(actor):
    """The actor's transform as (rotation 3x3, translation, scale); roll and pitch are assumed zero."""
    yaw = math.radians(actor['rot'][2])
    c, s = math.cos(yaw), math.sin(yaw)
    return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]]), np.array(actor['loc']), np.array(actor['scale'])


def paint_islands(world, tri):
    """Labels each triangle with its connected island; vertices split at UV seams join by position."""
    keys = {}
    ids = np.array([keys.setdefault(tuple(p), len(keys)) for p in np.round(world, 1).tolist()])
    parent = list(range(len(keys)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for a, b, c in ids[tri]:
        ra, rb, rc = root(a), root(b), root(c)
        parent[rb] = ra
        parent[root(rc)] = ra
    return np.array([root(ids[t[0]]) for t in tri])


class RoadSurface:
    """Height of the road meshes at a point, for laying moved paint on the road."""

    CELL = 200.0

    def __init__(self, triangles, owners=None, uv_maps=None, materials=None):
        self.tri = triangles
        # The road mesh of each triangle, and per mesh the plane that maps world x, y to its texture UV.
        self.owners = owners
        self.uv_maps = uv_maps or []
        self.materials = materials
        self.grid = defaultdict(list)
        lo = np.floor(triangles[:, :, :2].min(1) / self.CELL).astype(int)
        hi = np.floor(triangles[:, :, :2].max(1) / self.CELL).astype(int)
        for i, ((x0, y0), (x1, y1)) in enumerate(zip(lo, hi)):
            for gx in range(x0, x1 + 1):
                for gy in range(y0, y1 + 1):
                    self.grid[(gx, gy)].append(i)

    def top(self, x, y, radius):
        """The highest road surface within radius of a point: the road has relief finer than the paint."""
        best = self.height(x, y)
        cx, cy = int(math.floor(x / self.CELL)), int(math.floor(y / self.CELL))
        cand = set()
        for gx in (cx - 1, cx, cx + 1):
            for gy in (cy - 1, cy, cy + 1):
                cand.update(self.grid.get((gx, gy), ()))
        if cand:
            pts = self.tri[list(cand)].reshape(-1, 3)
            near = np.hypot(pts[:, 0] - x, pts[:, 1] - y) < radius
            if near.any():
                z = float(pts[near, 2].max())
                best = z if best is None else max(best, z)
        return best

    def nearest(self, x, y):
        """The index of the road triangle whose centre is nearest a point, or None."""
        cx, cy = int(math.floor(x / self.CELL)), int(math.floor(y / self.CELL))
        cand = [i for gx in (cx - 1, cx, cx + 1) for gy in (cy - 1, cy, cy + 1) for i in self.grid.get((gx, gy), ())]
        if not cand:
            return None
        cent = self.tri[cand][:, :, :2].mean(1)
        return cand[int(np.argmin(np.hypot(cent[:, 0] - x, cent[:, 1] - y)))]

    def uv_at(self, x, y):
        """The texture UV the nearest road mesh would have at a point, or None if its UVs are not planar."""
        i = None if self.owners is None else self.nearest(x, y)
        uv_map = None if i is None else self.uv_maps[self.owners[i]]
        return None if uv_map is None else (np.array([x, y, 1.0]) @ uv_map).tolist()

    def material_at(self, x, y):
        """The material of the road triangle nearest a point, or None."""
        i = None if self.materials is None else self.nearest(x, y)
        return None if i is None else self.materials[i]

    def height(self, x, y):
        """The highest road surface z under a point, or None."""
        cand = self.grid.get((int(math.floor(x / self.CELL)), int(math.floor(y / self.CELL))))
        if not cand:
            return None
        t = self.tri[cand]
        a, b, c = t[:, 0], t[:, 1], t[:, 2]
        v0, v1 = b[:, :2] - a[:, :2], c[:, :2] - a[:, :2]
        v2 = np.array([x, y]) - a[:, :2]
        den = v0[:, 0] * v1[:, 1] - v1[:, 0] * v0[:, 1]
        ok = np.abs(den) > 1e-9
        u = np.where(ok, (v2[:, 0] * v1[:, 1] - v1[:, 0] * v2[:, 1]) / np.where(ok, den, 1), -1)
        v = np.where(ok, (v0[:, 0] * v2[:, 1] - v2[:, 0] * v0[:, 1]) / np.where(ok, den, 1), -1)
        inside = ok & (u >= -1e-6) & (v >= -1e-6) & (u + v <= 1 + 1e-6)
        if not inside.any():
            return None
        z = a[:, 2] + u * (b[:, 2] - a[:, 2]) + v * (c[:, 2] - a[:, 2])
        return float(z[inside].max())


# ==============================================================================
# -- Planner -------------------------------------------------------------------
# ==============================================================================

class Planner:
    """Builds the plan: actor edits, actor deletions and marking mesh edits."""

    def __init__(self, args, cx, carla):
        with open(os.path.join(args.dump, 'level.json'), encoding='utf-8') as dump:
            self.level = json.load(dump)
        with open(args.recipes or RECIPES, encoding='utf-8') as recipes:
            self.recipes = json.load(recipes)
        with open(args.ops, encoding='utf-8') as ops:
            ops_data = json.load(ops)
        self.source = OpenDrive(cx, args.source_xodr)
        self.target = OpenDrive(cx, args.target_xodr)
        self.ops = Ops(self.source, self.target, ops_data['elements'])
        self.lanes_src = Lanes(carla, args.source_xodr)
        self.lanes_dst = Lanes(carla, args.target_xodr)
        # Where the server puts each signal of the converted file, in UE cm; it ties actors to these spots.
        self.landmarks = defaultdict(list)
        for mark in self.lanes_dst.map.get_all_landmarks():
            self.landmarks[mark.id].append((str(mark.road_id), mark.transform.location.x * 100.0,
                                            mark.transform.location.y * 100.0))
        self.args = args
        self.actors = {a['name']: a for a in self.level['actors']}
        self.edits = {}
        self.deletes = []
        self.meshes = []
        self.report = defaultdict(list)
        self.flags = []
        self.host_maps = {}
        self.generate_routes = True
        self.light_mirrors = {}
        self.footprints = {}
        self.surface = None
        self.surface_read = False
        self.signal_moves = {}
        self.buried_stops = set()
        self.sign_maps = {}
        self.box_choices = {}
        self.dropped_signals = set()
        self.merged_lights = {}
        self.markings_out = []
        self.foreign_refs = []
        self.added_signals = {}
        if getattr(args, 'added_signals', None) and os.path.exists(args.added_signals):
            with open(args.added_signals, encoding='utf-8') as manifest:
                self.added_signals = {f"signal:{a['id']}": a['actor'] for a in json.load(manifest)['added']}
        self.roles = {a['name']: self.classify(a) for a in self.level['actors']}
        # Sign actors preconvert_signs.py moved into the OpenDRIVE file: deleted, the server spawns their signs.
        self.signs_to_xodr = []
        self.xodr_give_way = set()
        if getattr(args, 'deletions', None):
            with open(args.deletions, encoding='utf-8') as deletions:
                moved = json.load(deletions)
            self.signs_to_xodr = sorted(name for name in moved['delete'] if name in self.roles)
            # The stops and yields it wrote, which no actor carries: unplaced_give_way_to_nothing judges them.
            self.xodr_give_way = {f"signal:{sign['signal']}" for sign in moved['signs']
                                  if sign.get('action') in ('added', 'merged') and sign.get('type') in GIVE_WAY_TYPES}
            for name in self.signs_to_xodr:
                self.roles[name] = 'deleted'
            self.deletes += self.signs_to_xodr

    # -- helpers ---------------------------------------------------------------

    def classify(self, actor):
        """What an actor is to the plan, from its CARLA base class and the semantic labels of its meshes."""
        kind = actor.get('kind')
        if kind in ('light', 'spawn_point', 'route_planner', 'opendrive'):
            return kind
        meshes = [c for c in actor['components'] if c.get('mesh')]
        if kind == 'sign':
            # A sign with no mesh at all is a legacy stop trigger (speed signs hide theirs in the editor),
            # unless the server builds its boxes from its signal: then it goes with the signal like any sign.
            if meshes:
                return 'sign'
            key = self.tie(actor, self.signal_types(actor))
            return 'sign' if key is not None and self.box_choice(actor, key, False) == 'xodr' else 'stop_box'
        meshes = [c for c in meshes if c.get('visible', True)]
        if not meshes:
            return None
        if short_class(actor) in ('GroupActor', 'Actor'):
            return None
        labels = {semantic_label(c['mesh']) for c in meshes}
        if kind == 'vehicle' or labels & VEHICLES:
            return 'parked'
        # What the actor mostly is: the label of its biggest mesh (a street light can carry a name plate).
        biggest = max(meshes, key=lambda c: (c['box'][3] - c['box'][0]) + (c['box'][4] - c['box'][1])
                   + (c['box'][5] - c['box'][2]) if c.get('box') else 0)
        if semantic_label(biggest['mesh']) == 'TrafficSigns':
            return 'signage'
        if short_class(actor) == 'StaticMeshActor' and labels == {'RoadLines'} and self.is_arrow(actor):
            return 'arrow'
        return None

    def of_role(self, role):
        """The actors of a role."""
        return [a for a in self.level['actors'] if self.roles[a['name']] == role]

    def footprint_of(self, path, comp):
        """A mesh's local box (x0, y0, z0, x1, y1, z1) and its number of paint islands (None when unknown),
        from its vertices when the dump has them."""
        if path not in self.footprints:
            info = self.level['meshes'].get(path)
            if info:
                pos, tri, _ = read_mesh(info['file'])
                islands = len(np.unique(paint_islands(pos, tri))) if len(tri) else 0
                self.footprints[path] = (list(pos.min(0)) + list(pos.max(0)), islands)
            else:
                self.footprints[path] = (comp.get('local_box'), None)
        return self.footprints[path]

    def road_surface(self):
        """The road meshes of the level as one surface, or None when it has none."""
        if not self.surface_read:
            self.surface_read = True
            road_tris, owners, uv_maps, materials = [], [], [], []
            for path, info in self.level['meshes'].items():
                if info['kind'] != 'road':
                    continue
                for actor in self.level['actors']:
                    comp = next((c for c in actor['components'] if c.get('mesh') == path), None)
                    if comp is None:
                        continue
                    pos, tri, mat = read_mesh(info['file'])
                    rot, loc, scale = actor_matrix(actor)
                    world = (pos * scale) @ rot.T + loc
                    road_tris.append(world[tri])
                    owners.append(np.full(len(tri), len(uv_maps)))
                    uv_maps.append(planar_uv_map(info['file'], world))
                    slots = comp.get('materials') or []
                    materials += [slots[m] if 0 <= m < len(slots) else None for m in mat.tolist()]
            self.surface = RoadSurface(np.concatenate(road_tris), np.concatenate(owners), uv_maps, materials) \
                if road_tris else None
        return self.surface

    def on_road(self, x, y):
        """Whether a pole base at a point stands on a road mesh, the asphalt between kerbs."""
        surface = self.road_surface()
        if surface is None:
            return False
        r = self.recipes['lights']['base_radius']
        return any(surface.height(x + dx, y + dy) is not None
                   for dx, dy in ((0, 0), (r, 0), (-r, 0), (0, r), (0, -r)))

    def is_arrow(self, actor):
        """Whether a road-paint actor is a stencil on a driving lane: flat, a few metres along the lane, and
        not wider across it than along (which stop lines are) nor as thin as a lane line."""
        r = self.recipes['arrow_actors']
        comp = actor['components'][0]
        box, islands = self.footprint_of(comp['mesh'], comp)
        if not box or (islands is not None and islands != 1):
            return False
        sx, sy, sz = (abs(v) for v in actor['scale'])
        # A stamp is authored around its pivot; road paint baked in world coordinates is not.
        if math.hypot((box[0] + box[3]) / 2 * sx, (box[1] + box[4]) / 2 * sy) > r['pivot_offset']:
            return False
        if (box[5] - box[2]) * sz > r['max_height']:
            return False
        w = self.lanes_src.waypoint(actor['loc'][0], actor['loc'][1], any_type=True)
        if w is None or w.lane_type != self.lanes_src.carla.LaneType.Driving:
            return False
        rel = math.radians(actor['rot'][2] - w.transform.rotation.yaw)
        corners = [(x * sx, y * sy) for x in (box[0], box[3]) for y in (box[1], box[4])]
        along = [x * math.cos(rel) - y * math.sin(rel) for x, y in corners]
        across = [x * math.sin(rel) + y * math.cos(rel) for x, y in corners]
        along, across = max(along) - min(along), max(across) - min(across)
        return (r['along'][0] <= along <= r['along'][1] and r['across'][0] <= across <= r['across'][1]
                and across <= r['max_across_ratio'] * along)

    def signal_types(self, actor):
        """The OpenDRIVE signal types an actor can stand for, from the sign state it reports, or None for any."""
        state = (actor.get('sign_state') or '').split(':')[0]
        return next((v for k, v in self.recipes['signal_types'].items() if fnmatch.fnmatchcase(state, k)), None)

    def light_mirror(self, actor):
        """How to mirror a light's insides, read from its components: the Heads array, the arm (a mesh that
        reaches out to one side along local X) and every other part set off along X."""
        comps = {c['name']: c for c in actor['components']}
        root = actor['components'][0]['name']

        def on_root(c):
            # Attached to the root directly or through scene components that sit at its origin.
            parent = c.get('parent')
            while parent and parent != root:
                pc = comps.get(parent)
                if pc is None or pc['class'] != 'SceneComponent' or any(abs(v) > 0.5 for v in pc['rel_loc']) \
                        or abs(pc['rel_rot'][2]) > 0.5:
                    return False
                parent = pc.get('parent')
            return parent == root

        scale, offset = [], []
        for c in actor['components'][1:]:
            # Parts the construction script adds (NODE_...) are rebuilt from the Heads array.
            if 'rel_loc' not in c or c['name'].startswith('NODE_') or not on_root(c):
                continue
            if abs(c['rel_loc'][0]) > 1.0:
                offset.append(c['name'])
            if self.arm_span(c):
                scale.append(c['name'])
        return {'array_negate_x': {'Heads': 'Position'} if actor.get('heads') else {},
                'negate_scale_x': scale, 'negate_location_x': offset}

    def arm_span(self, c):
        """The span along the light's X of a component that reaches out to one side, the arm, or None."""
        box = c.get('local_box')
        if not c.get('mesh') or not box or not any(box):
            return None
        yaw = math.radians(c['rel_rot'][2])
        s = c['rel_scale']
        xs = [x * s[0] * math.cos(yaw) - y * s[1] * math.sin(yaw) for x in (box[0], box[3]) for y in (box[1], box[4])]
        low, high = min(xs), max(xs)
        if high - low > self.recipes['lights']['arm_length'] and (low > -0.25 * (high - low)
                                                                 or high < 0.25 * (high - low)):
            return low + c['rel_loc'][0], high + c['rel_loc'][0]
        return None

    def tie(self, actor, types):
        """The source signal nearest to an actor, of the given types, within 5 m, as the server ties them."""
        best = None
        for key, e in self.source.elements.items():
            # An object counts only when CARLA reads it as a signal of the types wanted.
            if not (key.startswith('signal:') or (types and key.startswith('object:'))) or \
                    (types and e['type'] not in types):
                continue
            d = math.hypot(e['x'] - actor['loc'][0], e['y'] - actor['loc'][1])
            if d < 500.0 and (best is None or d < best[0]):
                best = (d, key)
        return best[1] if best else None

    def opendrive_lanes(self, key):
        """How many driving lanes the server builds boxes on for an element of the converted file, and whether
        one of them is on a junction road. A reference with no validity gets every lane on the side its
        orientation names, as the server's map builder does."""
        sid, as_object = key.split(':', 1)[1], key.startswith('object:')
        tags = ('signal', 'signalReference') + (('object',) if as_object else ())
        count, junction = 0, False
        for road in self.target.conv.roads.values():
            for elem in road.elem.iter():
                if elem.tag not in tags or elem.get('id') != sid or elem.get('s') is None:
                    continue
                here = road.lanes_at(self.target.cx.attr_float(elem, 's'))
                spans = [(int(v.get('fromLane')), int(v.get('toLane'))) for v in elem.findall('validity')]
                if spans:
                    ids = {lane for a, b in spans for lane in range(min(a, b), max(a, b) + 1)}
                else:
                    side = elem.get('orientation', 'none')
                    ids = {lane for lane in here if (lane > 0 and side != '-') or (lane < 0 and side != '+')}
                driving = [lane for lane in ids if lane and lane in here and
                           (here[lane].get('type') or '').lower() in self.target.cx.DRIVING_TYPES]
                count += len(driving)
                junction |= bool(driving) and road.is_junction
        return count, junction

    def gives_way_to_something(self, actor, f):
        """Whether a stop or yield, moved the way its signal moved, still governs a lane that leads into a crossing
        or merging manoeuvre, judged at its stop box (the box nearest the actor) or at the actor itself."""
        boxes = [c for c in actor['components'] if c['class'] == 'BoxComponent' and 'loc' in c]
        box = min(boxes, key=lambda c: math.hypot(c['loc'][0] - actor['loc'][0], c['loc'][1] - actor['loc'][1]),
                  default=None)
        x, y = (box['loc'][0], box['loc'][1]) if box else (actor['loc'][0], actor['loc'][1])
        return self.lanes_dst.conflicts(*f(x, y))

    def landmark_of(self, key):
        """Where the server puts an element of the converted file, as a signal, or None. Its references are
        landmarks with the same id, on other roads."""
        target = self.target.elements.get(key)
        if target is None:
            return None
        spots = self.landmarks.get(key.split(':', 1)[1], [])
        own = [(x, y) for road, x, y in spots if road == target['road']]
        return own[0] if own else None

    def unbuild(self, actor, key, reason):
        """Turns an actor chosen for boxes built from its signal back to mirrored ones."""
        self.box_choices[actor['name']] = 'mirror'
        self.report['boxes'] = [entry for entry in self.report['boxes'] if entry[0] != actor['label']]
        self.report['boxes'].append((actor['label'], key, 'mirror', reason))
        if getattr(self.args, 'boxes', 'auto') == 'xodr':
            self.flags.append(f"{actor['label']}: --boxes xodr, but {reason}; its own boxes are mirrored")

    def box_choice(self, actor, key, is_light):
        """'xodr' when the server is to build the actor's trigger boxes from its signal, else 'mirror', by the
        --boxes mode: auto decides each actor, building them when its signal governs a driving lane (and, for
        a stop or yield, has a junction reference, which gives the check boxes)."""
        if actor['name'] in self.box_choices:
            return self.box_choices[actor['name']]
        mode = getattr(self.args, 'boxes', 'auto')
        kind = self.source.elements[key]['type']
        reason = None
        if mode == 'mirror':
            reason = 'mirror mode'
        elif not is_light and kind not in OPENDRIVE_BOX_TYPES:
            reason = f'the server builds no boxes for signal type {kind}'
        elif self.ops.kind(key) in (None, 'removed'):
            reason = 'its signal was removed' if self.ops.kind(key) == 'removed' else 'the conversion kept its signal'
        else:
            lanes, junction = self.opendrive_lanes(key)
            if not lanes:
                reason = 'its signal governs no driving lane'
            elif kind in ('205', '206') and not junction:
                reason = 'its signal has no junction reference, so it would get no check boxes'
        choice = 'mirror' if reason else 'xodr'
        if reason and mode == 'xodr' and kind in OPENDRIVE_BOX_TYPES + ('1000001',):
            self.flags.append(f"{actor['label']}: --boxes xodr, but {reason}; its own boxes are mirrored")
        self.box_choices[actor['name']] = choice
        # Plates with no sign state of their own (overlays, twins) carry no traffic rule to report.
        if is_light or self.signal_types(actor) is not None:
            self.report['boxes'].append((actor['label'], key, choice, reason))
        return choice

    def normal_axis(self, actor):
        """The local axis an actor's widest mesh faces along, judged from its widest component's bounds."""
        best = None
        for c in actor['components']:
            box = c.get('box')
            if not box or not c.get('mesh'):
                continue
            ex, ey = box[3] - box[0], box[4] - box[1]
            if best is None or max(ex, ey) > best[0]:
                best = (max(ex, ey), ex, ey)
        if best is None:
            return 'x'
        yaw = math.radians(actor['rot'][2])
        local_x = abs(best[1] * math.cos(yaw)) + abs(best[2] * math.sin(yaw))
        local_y = abs(best[1] * math.sin(yaw)) + abs(best[2] * math.cos(yaw))
        return 'x' if local_x < local_y else 'y'

    def set_pose(self, actor, x, y, yaw, **extra):
        """Records an actor's new location and yaw, keeping its height, roll and pitch."""
        loc = [round(x, 3), round(y, 3), actor['loc'][2]]
        rot = [actor['rot'][0], actor['rot'][1], round(wrap(yaw), 4)]
        self.edits[actor['name']] = dict(self.edits.get(actor['name'], {}), loc=loc, rot=rot, **extra)

    # -- signals ---------------------------------------------------------------

    def light_references(self, path, lanes, elements, types=('1000001',)):
        """The references of an OpenDRIVE file's signals of some types (lights by default), each with the entry
        lanes it starts on:
        [(light key, junction road id, s text, {(junction, entry road, entry lane)}, [entry points])]."""
        out = []
        root = ET.parse(path).getroot()
        for road in root.findall('road'):
            if road.get('junction', '-1') == '-1':
                continue
            for ref in road.iter('signalReference'):
                key = f"signal:{ref.get('id')}"
                if elements.get(key, {}).get('type') not in types:
                    continue
                found, spots = set(), []
                for v in ref.findall('validity'):
                    for lane in range(int(v.get('fromLane')), int(v.get('toLane')) + 1):
                        w = lane and lanes.map.get_waypoint_xodr(int(road.get('id')), lane, float(ref.get('s')))
                        steps = 0
                        while w and w.is_junction and steps < 400:
                            prev = w.previous(0.5)
                            w, steps = (prev[0] if prev else None), steps + 1
                        if w and not w.is_junction:
                            found.add((road.get('junction'), w.road_id, w.lane_id))
                            spots.append((w.transform.location.x * 100.0, w.transform.location.y * 100.0))
                out.append((key, road.get('id'), ref.get('s'), found, spots))
        return out

    def foreign_light_references(self):
        """References the rebuild hung on entries a light did not govern in the source (an old exit that now
        enters): the light keeps only those on its own entry roads. Returns [(junction road id, s, light id)]."""
        own = defaultdict(set)
        for key, _, _, found, _ in self.light_references(self.args.source_xodr, self.lanes_src, self.source.elements):
            own[key] |= {road for _, road, _ in found}
        refs = self.light_references(self.args.target_xodr, self.lanes_dst, self.target.elements)
        keeps = {key for key, _, _, found, _ in refs if {r for _, r, _ in found} & own.get(key, set())}
        # A light whose own entries all leave now (a merge turned into a split) keeps its references: the
        # one-light-per-entry rule deals with it.
        return [(road, s, key.split(':', 1)[1]) for key, road, s, found, _ in refs
                if key in keeps and found and not {r for _, r, _ in found} & own[key]]

    def unplaced_give_way_to_nothing(self):
        """Stop and yield signals no actor of the level carries (the server spawns their signs, as in Town12)
        whose junction references all start on lanes that lead to no crossing or merge: dropped from the file."""
        carried = {e.get('signal') for e in self.edits.values()} | set(self.added_signals)
        carried |= {self.tie(a, self.signal_types(a)) for a in self.level['actors'] if self.roles[a['name']] == 'sign'}
        refs = defaultdict(list)
        for key, _, _, found, spots in self.light_references(self.args.target_xodr, self.lanes_dst,
                                                             self.target.elements, GIVE_WAY_TYPES):
            refs[key] += spots
        out = set()
        for key, spots in refs.items():
            if key in carried or not spots:
                continue
            if not any(self.lanes_dst.conflicts(x, y) for x, y in spots):
                out.add(key)
                self.report['removed'].append(f"{self.target.elements[key]['name']} ({key}): no actor, and after "
                                              'the conversion its lanes lead to no crossing or merge')
        # A stop or yield preconvert_signs.py referenced on ordinary roads (away from a junction): dropped when it
        # gave way to something in the source and gives way to nothing after the conversion.
        before = self.road_reference_spots(self.args.source_xodr, self.lanes_src)
        after = self.road_reference_spots(self.args.target_xodr, self.lanes_dst)
        for key in sorted(self.xodr_give_way - set(refs) - out):
            if key not in after or key not in self.target.elements:
                continue
            if any(self.lanes_src.conflicts(x, y) for x, y in before.get(key, ())) and \
                    not any(self.lanes_dst.conflicts(x, y) for x, y in after[key]):
                out.add(key)
                self.report['removed'].append(f"{self.target.elements[key]['name']} ({key}): its lanes led to a "
                                              'crossing or merge, after the conversion to none')
        return out

    def road_reference_spots(self, path, lanes):
        """Where the references on ordinary roads of the signals preconvert_signs.py wrote stand, in UE cm, one point
        per lane: {signal key: [(x, y)]}."""
        out = defaultdict(list)
        for road in ET.parse(path).getroot().findall('road'):
            if road.get('junction', '-1') != '-1':
                continue
            for ref in road.iter('signalReference'):
                key = f"signal:{ref.get('id')}"
                if key not in self.xodr_give_way:
                    continue
                for v in ref.findall('validity'):
                    for lane in range(int(v.get('fromLane')), int(v.get('toLane')) + 1):
                        w = lane and lanes.map.get_waypoint_xodr(int(road.get('id')), lane, float(ref.get('s')))
                        if w:
                            out[key].append((w.transform.location.x * 100.0, w.transform.location.y * 100.0))
        return out

    def lights_sharing_an_entry(self):
        """Lights of a junction whose references now start on the same entry lanes (a merge turned into a
        split): one light per entry is kept, the one standing nearest it, and takes the others' references.
        Returns {dropped signal key: kept signal key}."""
        foreign = {(road, s, sid) for road, s, sid in self.foreign_refs}
        entries, spots = defaultdict(set), defaultdict(list)
        for key, road, s, found, pts in self.light_references(self.args.target_xodr, self.lanes_dst,
                                                              self.target.elements):
            if (road, s, key.split(':', 1)[1]) in foreign:
                continue
            entries[key] |= found
            spots[key] += pts
        merged, seen = {}, set()
        for key in sorted(entries):
            if key in seen:
                continue
            # Same entry: one light's lanes all among the other's. A lane or two in common is not it: the reference
            # rebuild can hang a new entry's lanes on several lights of an ordinary junction (Town03).
            group = [k for k in entries if k not in seen and
                     (entries[k] <= entries[key] or entries[key] <= entries[k])]
            seen.update(group)
            if len(group) < 2:
                continue
            ex, ey = np.mean([p for k in group for p in spots[k]], axis=0)
            kept = min(group, key=lambda k: math.hypot(self.target.elements[k]['x'] - ex,
                                                      self.target.elements[k]['y'] - ey))
            for k in group:
                if k != kept:
                    merged[k] = kept
        return merged

    def plan_signal_actors(self):
        """Moves each light and sign the way the conversion moved the OpenDRIVE signal it is tied to."""
        untied = []
        for actor in self.level['actors']:
            role = self.roles[actor['name']]
            if role not in ('light', 'sign'):
                continue
            is_light = role == 'light'
            key = self.tie(actor, self.signal_types(actor))
            label = actor['label']
            if key is None:
                untied.append((actor, is_light))
                continue
            kind = self.ops.kind(key)
            if kind is None:
                continue
            if kind == 'removed':
                self.deletes.append(actor['name'])
                self.report['removed'].append(f'{label} (signal {key}): its signal was removed by the conversion')
                continue
            if key in self.merged_lights:
                kept = self.merged_lights[key]
                self.deletes.append(actor['name'])
                self.report['removed'].append(f'{label} (signal {key}): after the conversion it governs the same '
                                              f'entry as {kept}, which now governs all of it')
                continue
            f = self.ops.mapper(key)
            x0, y0, yaw0 = actor['loc'][0], actor['loc'][1], actor['rot'][2]
            nx, ny = f(x0, y0)
            axis = 'y' if is_light else self.normal_axis(actor)
            yaw = mapped_yaw(f, x0, y0, yaw0, axis)
            fix = self.ops.correction(key)
            if fix:
                nx, ny = nx + fix[0], ny + fix[1]
            mirrored = is_light and self.ops.reflects(key)
            if not is_light and self.source.elements[key]['type'] in GIVE_WAY_TYPES and \
                    not self.gives_way_to_something(actor, f):
                self.deletes.append(actor['name'])
                self.dropped_signals.add(key)
                self.report['removed'].append(f'{label} (signal {key}): after the conversion its lane leads to no '
                                              'crossing or merge, nothing left to give way to')
                continue
            # From the signal, the server builds the boxes and the hand-placed ones are switched off; mirrored,
            # the hand-placed ones go with the actor.
            built = self.box_choice(actor, key, is_light) == 'xodr'
            boxes = {'tags': [OPENDRIVE_TRIGGERS], 'disable_boxes': True} if built else {}
            if is_light:
                fx, fy = self.fit_light(actor, key, nx, ny, yaw)
                if not built and (fx, fy) != (nx, ny):
                    boxes = {'world_components': self.pinned_boxes(actor, nx, ny, yaw, mirrored)}
                nx, ny = fx, fy
            else:
                # An invisible stop trigger stands on the road, at the stop.
                spot = self.landmark_of(key) if built else None
                if any(c.get('mesh') for c in actor['components']):
                    px, py = self.off_lanes(actor, nx, ny)
                    # Pushed off the road, a sign must stay tied to its signal or it loses the boxes built from it.
                    if spot and math.hypot(px - spot[0], py - spot[1]) > TIE_REACH >= \
                            math.hypot(nx - spot[0], ny - spot[1]):
                        self.flags.append(f'{label}: left on the road; off it, it would stand more than 5 m '
                                          f'from signal {key} and lose the boxes built from it')
                    else:
                        nx, ny = px, py
                if spot and math.hypot(nx - spot[0], ny - spot[1]) > TIE_REACH:
                    far = math.hypot(nx - spot[0], ny - spot[1]) / 100.0
                    self.unbuild(actor, key, f'it stands {far:.1f} m from where the server puts its signal, '
                                             'beyond the 5 m it ties signs at')
                    built, boxes = False, {}
                self.sign_maps[actor['name']] = (f, None)
                if not built:
                    boxes = self.mapped_boxes(actor, f, fix)
            if mirrored:
                self.light_mirrors[actor['name']] = self.light_mirror(actor)
            self.set_pose(actor, nx, ny, yaw, recipe=actor['name'] if mirrored else None, signal=key, **boxes)
            self.host_maps[actor['name']] = (actor, (nx, ny, yaw), mirrored)
            self.report['signals'].append((label, key, kind, x0, y0, nx, ny))
        for actor, is_light in untied:
            if is_light or self.signal_types(actor) is not None:
                self.report['boxes'].append((actor['label'], None, 'mirror', 'no OpenDRIVE signal within 5 m'))
            self.plan_untied_sign(actor, is_light)

    def divided_mirror(self, w):
        """For one carriageway of a divided road at a street waypoint, the reflection across the median: the
        traffic that used it now drives on the other carriageway. None for a plain one-way street."""
        carla = self.lanes_src.carla
        fwd, right = w.transform.get_forward_vector(), w.transform.get_right_vector()
        # Walk across from the street, outside any junction, and stop at a junction's lanes.
        px, py = w.transform.location.x, w.transform.location.y
        reach = self.recipes['signs']['median_reach']

        def scan(side):
            # The last lane of this direction and the first of the other, walking across from the point.
            own = None
            for step in range(int(reach * 4)):
                qx, qy = px + side * step * 0.25 * right.x, py + side * step * 0.25 * right.y
                c = self.lanes_src.map.get_waypoint(carla.Location(qx, qy, 0.0), project_to_road=False,
                                                    lane_type=carla.LaneType.Driving)
                if c is None:
                    continue
                if c.is_junction:
                    return None
                f = c.transform.get_forward_vector()
                dot = f.x * fwd.x + f.y * fwd.y
                if dot > 0.8:
                    own = (qx, qy)
                elif dot < -0.8:
                    return (own, (qx, qy), step) if own else None
            return None
        found = [r for r in (scan(1.0), scan(-1.0)) if r]
        if not found:
            return None
        own, pair, _ = min(found, key=lambda r: r[2])
        mx, my = (own[0] + pair[0]) * 50.0, (own[1] + pair[1]) * 50.0
        nx, ny = right.x, right.y

        def reflect(ux, uy):
            d = (ux - mx) * nx + (uy - my) * ny
            return ux - 2.0 * d * nx, uy - 2.0 * d * ny
        return reflect

    def street_waypoint(self, x, y, upstream=False):
        """The source driving waypoint beside a point, out of any junction: a sign stands by a street, and a
        junction connector would carry it to the far side of the junction. With upstream, only the street the
        lane comes from counts, as for a stop box at a junction entry."""
        w = self.lanes_src.waypoint(x, y)
        if w is None or not w.is_junction:
            return w
        best = None
        for step in range(1, 41):
            for c in w.previous(step * 2.0) + ([] if upstream else w.next(step * 2.0)):
                if not c.is_junction:
                    loc = c.transform.location
                    d = math.hypot(loc.x * 100.0 - x, loc.y * 100.0 - y)
                    if best is None or d < best[0]:
                        best = (d, c)
            if best:
                return best[1]
        return w

    def plan_untied_sign(self, actor, is_light):
        """Mirrors a sign with no OpenDRIVE signal across the road of its nearest driving lane."""
        label = actor['label']
        x0, y0 = actor['loc'][0], actor['loc'][1]
        # A duplicate standing on a tied sign goes with it.
        for twin, (tx, ty, tyaw), _ in list(self.host_maps.values()):
            if math.hypot(twin['loc'][0] - x0, twin['loc'][1] - y0) < 100.0:
                f = rigid_mapper({'x': twin['loc'][0], 'y': twin['loc'][1], 'yaw': twin['rot'][2]},
                                 {'x': tx, 'y': ty, 'yaw': tyaw})
                nx, ny = f(x0, y0)
                # Its boxes take the mirror of the sign it stands on: a rigid move cannot reflect them.
                host = self.sign_maps.get(twin['name'])
                self.set_pose(actor, nx, ny, actor['rot'][2] + tyaw - twin['rot'][2],
                              **(self.mapped_boxes(actor, host[0], road=host[1]) if host else {}))
                self.report['signals'].append((label, f"twin of {twin['label']}", 'twin', x0, y0, nx, ny))
                return
        w = None if is_light else self.street_waypoint(x0, y0)
        road = self.source.conv.roads.get(str(w.road_id)) if w is not None else None
        # Beside the road: on one of its lanes (a sidewalk counts) or close to its driving lanes.
        beside = self.lanes_src.waypoint(x0, y0, any_type=True) is not None or \
            self.lanes_src.clearance(x0, y0) <= self.recipes['signs']['road_reach']
        if road is None or not beside:
            if self.roles[actor['name']] != 'signage':
                self.flags.append(f'{label}: no OpenDRIVE signal within 5 m and no road beside it; left in place')
            return
        if not self.beside_street(road, x0, y0):
            self.flags.append(f'{label}: more than {self.recipes["signs"]["road_reach"] / 100:.0f} m beyond the kerb '
                              f'of road {road.id}, the street it would mirror across; left in place')
            return
        divided = None if self.two_way(w) else self.divided_mirror(w)
        if divided:
            f, kind = divided, 'divided road'
            yaw = mapped_yaw(f, x0, y0, actor['rot'][2], self.normal_axis(actor))
        elif self.two_way(w):
            f, kind = road_mirror(road), 'road'
            yaw = reflected_yaw(road, x0, y0, actor['rot'][2], self.normal_axis(actor))
        else:
            dyaw, kind = one_way_turn(road, x0, y0)[1], 'turn'
            # Along the road, so its boxes stay on the road where it bends.
            f, yaw = one_way_map(road), actor['rot'][2] + dyaw
        nx, ny = self.off_lanes(actor, *f(x0, y0))
        self.sign_maps[actor['name']] = (f, road if kind == 'road' else None)
        self.set_pose(actor, nx, ny, yaw, **self.mapped_boxes(actor, f, road=road if kind == 'road' else None))
        self.host_maps[actor['name']] = (actor, (nx, ny, yaw), False)
        self.report['signals'].append((label, f'road {road.id} (no signal)', kind, x0, y0, nx, ny))

    def beside_street(self, road, x, y):
        """Whether a point stands beside a road: within road_reach past its outermost lane, a vehicle's or not.
        A sign in a junction can belong to another road than the street its nearest lane leads to."""
        px, py = ue_to_od(x, y)
        s, t, _ = road.geometry.project(px, py)
        left, right = road.lane_boundaries(min(max(s, 0.0), road.length))
        edge = left[-1] if t >= left[0] else right[-1]
        return abs(t - edge) * 100.0 <= self.recipes['signs']['road_reach'] or \
            min(left[-1], right[-1]) <= t <= max(left[-1], right[-1])

    @staticmethod
    def mapped_boxes(actor, f, shift=None, road=None):
        """World spots and yaws of a sign's trigger boxes moved by the same mapping as the sign, as set_pose
        arguments: the boxes are saved components, and turning the sign cannot reflect them onto the other side
        of the road, nor follow a bend between the sign and a box far from it."""
        sx, sy = shift or (0.0, 0.0)
        spots, yaws = {}, {}
        for c in actor['components']:
            if c['class'] == 'BoxComponent' and 'loc' in c:
                bx, by = f(c['loc'][0], c['loc'][1])
                spots[c['name']] = [round(bx + sx, 3), round(by + sy, 3), c['loc'][2]]
                # Across a road, reflect exactly: measuring the mirror of a point beside a box on the centre line
                # turned boxes spanning both directions by 90 degrees.
                yaws[c['name']] = round(reflected_yaw(road, c['loc'][0], c['loc'][1], c['rot'][2], 'x', along=0.0)
                                        if road else mapped_yaw(f, c['loc'][0], c['loc'][1], c['rot'][2], 'x'), 3)
        return {'world_components': spots, 'world_yaws': yaws} if spots else {}

    def off_lanes(self, actor, x, y):
        """Pushes a sign that lands in a lane a vehicle can be in, or on the asphalt, out past the kerb,
        unless it stood there in the source level."""
        x0, y0 = actor['loc'][0], actor['loc'][1]
        lanes = not self.lanes_src.vehicle_lane(x0, y0)
        asphalt = not self.on_road(x0, y0)

        def blocked(qx, qy):
            # Never inside a junction, where its lanes of any kind are crossed by traffic, nor on the asphalt
            # beside one, as between merging lanes.
            if self.lanes_dst.in_junction(qx, qy):
                return True
            if self.on_road(qx, qy) and (asphalt or self.lanes_dst.waypoint(qx, qy).is_junction):
                return True
            return lanes and self.lanes_dst.vehicle_lane(qx, qy)
        if not blocked(x, y):
            return x, y
        ux, uy = self.lanes_dst.outward(x, y)
        margin = self.recipes['signs']['kerb_margin']
        for step in range(1, 61):
            d = step * 10.0
            if not blocked(x + d * ux, y + d * uy):
                d += margin
                self.report['fitted'].append(f"{actor['label']}: pushed {d / 100:.2f} m off the road")
                return x + d * ux, y + d * uy
        self.flags.append(f"{actor['label']}: stands on the road and no clear spot within 6 m; check it")
        return x, y

    def fit_light(self, actor, key, x, y, yaw):
        """Moves a light whose pole lands on the asphalt, at the lane edge or far back from the kerb to a spot
        off the road with the source kerb clearance; a pole on the road also slides along the lanes it faces."""
        r = self.recipes['lights']
        x0, y0 = actor['loc'][0], actor['loc'][1]
        want = self.lanes_src.clearance(x0, y0)
        have = self.lanes_dst.clearance(x, y)
        # Only a level whose source poles stand off its road meshes is held to that.
        off_road = not self.on_road(x0, y0)
        # Nor may a pole land in a lane a vehicle can be in, unless the source pole stood in one.
        in_lanes = not self.lanes_src.vehicle_lane(x0, y0)
        stray = (off_road and self.on_road(x, y)) or (in_lanes and self.lanes_dst.vehicle_lane(x, y))
        if not stray and r['min_clearance'] <= have <= want + r['max_extra_clearance']:
            return x, y
        sig = self.target.elements[key]
        a = math.radians(yaw)
        ux, uy, vx, vy = math.cos(a), math.sin(a), -math.sin(a), math.cos(a)
        a0 = math.radians(actor['rot'][2])
        reach = self.arm_reach(actor)
        # Which way the traffic under the arm runs along the light's Y axis in the source level.
        src = self.under_arm(self.lanes_src, x0, y0, math.cos(a0), math.sin(a0), -math.sin(a0), math.cos(a0),
                             reach)
        sign = 1 if src > 0 else -1 if src < 0 else 0

        def search(steps_u, steps_v, near_signal, arm_cost):
            best = None
            for du in steps_u:
                for dv in steps_v:
                    qx, qy = x + du * ux + dv * vx, y + du * uy + dv * vy
                    if near_signal and math.hypot(qx - sig['x'], qy - sig['y']) > r['signal_reach']:
                        continue
                    clr = self.lanes_dst.clearance(qx, qy)
                    if clr < r['min_clearance'] / 2 or (off_road and self.on_road(qx, qy)) or \
                            (in_lanes and self.lanes_dst.vehicle_lane(qx, qy)):
                        continue
                    # Sliding along the arm takes the heads off their lanes; toward the stop line beats deeper in.
                    cost = abs(clr - want) + arm_cost * abs(du) + (0.1 if dv * sign < 0 else 0.15) * abs(dv)
                    if best is None or cost < best[0]:
                        best = (cost, qx, qy, du, dv, clr)
            return best

        along = [step * 25.0 for step in range(-24, 25)]
        if stray:
            best = search(along, [step * 50.0 for step in range(-50, 51)], False, 0.3)
        else:
            best = search(along, [0.0], True, 0.05)
        label = actor['label']
        if best is None:
            self.flags.append(f'{label}: clearance {have / 100:.1f} m (source {want / 100:.1f} m)'
                              f"{', on the road' if stray else ''} and no better spot nearby; check it")
            return x, y
        _, qx, qy, du, dv, clr = best
        if not du and not dv:
            return x, y
        self.report['fitted'].append(f'{label}: moved {du / 100:+.2f} m along its arm and {dv / 100:+.2f} m across, '
                                     f"{'off the road, ' if stray else ''}kerb clearance {have / 100:.1f} -> "
                                     f'{clr / 100:.1f} m (source {want / 100:.1f} m)')
        if math.hypot(qx - sig['x'], qy - sig['y']) > r['signal_reach']:
            # The server ties a light to the signal within 5 m of it, so the signal goes with the pole.
            self.signal_moves[key] = (qx, qy)
            self.report['fitted'].append(f'{label}: signal {key} moved with it')
        return qx, qy

    @staticmethod
    def pinned_boxes(actor, x, y, yaw, mirrored):
        """World spots of a light's trigger boxes at its mirrored pose, before the kerb fit moved the pole:
        the boxes are saved components and would otherwise ride along with it, away from the stop line."""
        a0, a = math.radians(actor['rot'][2]), math.radians(yaw)
        out = {}
        for c in actor['components']:
            if c['class'] != 'BoxComponent' or 'loc' not in c:
                continue
            dx, dy = c['loc'][0] - actor['loc'][0], c['loc'][1] - actor['loc'][1]
            lx, ly = dx * math.cos(a0) + dy * math.sin(a0), -dx * math.sin(a0) + dy * math.cos(a0)
            lx = -lx if mirrored else lx
            out[c['name']] = [round(x + lx * math.cos(a) - ly * math.sin(a), 3),
                              round(y + lx * math.sin(a) + ly * math.cos(a), 3), c['loc'][2]]
        return out

    def arm_reach(self, actor):
        """Points along a light's X axis, in cm, out on its arm where the heads hang; empty without an arm."""
        span = None
        for c in actor['components'][1:]:
            if 'rel_loc' in c and not c['name'].startswith('NODE_'):
                sp = self.arm_span(c)
                if sp and (span is None or sp[1] - sp[0] > span[1] - span[0]):
                    span = sp
        if span is None:
            return []
        far = span[1] if abs(span[1]) > abs(span[0]) else span[0]
        return [far * f for f in (0.4, 0.7, 0.95)]

    @staticmethod
    def under_arm(lanes, x, y, ux, uy, vx, vy, reach):
        """Arm points over driving lanes running along the light's Y axis, counted +1 or -1 by direction."""
        count = 0
        for d in reach:
            f = lanes.direction(x + d * ux, y + d * uy)
            if f is not None and abs(f[0] * vx + f[1] * vy) >= 0.7:
                count += 1 if f[0] * vx + f[1] * vy > 0 else -1
        return count

    # -- things hanging on signals ---------------------------------------------

    def plan_plates(self):
        """Moves each plate with the light or sign it hangs on, mirrored with it."""
        r = self.recipes['plates']
        loose = []
        for actor in self.of_role('signage'):
            if actor['name'] in self.edits:
                continue
            px, py = actor['loc'][0], actor['loc'][1]
            # A tag naming a moved actor (as MUTCDOverlayOf:<label>) ties the plate to it outright.
            labels = {h['label']: name for name, (h, _, _) in self.host_maps.items()}
            host = next((labels[t.split(':', 1)[1]] for t in actor.get('tags', [])
                         if ':' in t and t.split(':', 1)[1] in labels), None)
            best = r['host_distance']
            for name, (h, _, _) in self.host_maps.items() if host is None else ():
                for c in h['components']:
                    if not c.get('mesh') or 'loc' not in c:
                        continue
                    d = math.hypot(c['loc'][0] - px, c['loc'][1] - py)
                    if d < best:
                        host, best = name, d
            if host is None:
                loose.append(actor)
                continue
            h, (hx, hy, hyaw), mirrored = self.host_maps[host]
            a0 = math.radians(h['rot'][2])
            dx, dy = px - h['loc'][0], py - h['loc'][1]
            lx, ly = dx * math.cos(a0) + dy * math.sin(a0), -dx * math.sin(a0) + dy * math.cos(a0)
            local_yaw = wrap(actor['rot'][2] - h['rot'][2])
            if mirrored:
                lx = -lx
                local_yaw = wrap(180.0 - local_yaw) if self.normal_axis(actor) == 'x' else wrap(-local_yaw)
            a1 = math.radians(hyaw)
            nx = hx + lx * math.cos(a1) - ly * math.sin(a1)
            ny = hy + lx * math.sin(a1) + ly * math.cos(a1)
            self.set_pose(actor, nx, ny, hyaw + local_yaw, host=host)
            self.report['plates'].append(f"{actor['label']} follows {self.actors[host]['label']}")
        # Signs on a post of their own, beside the road, move like a sign with no signal.
        for actor in loose:
            self.plan_untied_sign(actor, False)

    # -- legacy stop boxes -------------------------------------------------------

    def plan_stop_boxes(self):
        """Reflects each legacy stop actor and its check boxes onto the opposite lane of the street each box
        approaches the junction from; a box on a one-way street, whose traffic now leaves, is disabled."""
        for actor in self.of_role('stop_box'):
            x0, y0, yaw0 = actor['loc'][0], actor['loc'][1], actor['rot'][2]
            comps, off = {}, []
            boxes = [c for c in actor['components'] if c['class'] == 'BoxComponent' and 'loc' in c]
            # The stop box is the one nearest the actor, which stands at the stop. If its street now leaves the
            # junction the whole stop goes; else each box (a box watching the cross traffic too) is reflected
            # across its own street, or with the stop box where its own street is one-way, as in a roundabout.
            anchor = min(boxes, key=lambda c, x=x0, y=y0: math.hypot(c['loc'][0] - x, c['loc'][1] - y), default=None)
            shared = self.approach_mirror(anchor['loc'][0], anchor['loc'][1]) if anchor else None
            # A reflected stop must still give way to someone: its stop box's lane has to lead into manoeuvres
            # that cross or merge with another road's, else the stop now stands on plain lanes and is buried.
            # A box covering the whole junction (a four-way stop) serves every approach and is not judged.
            box = anchor['box'] if anchor else None
            whole = box and min(box[3] - box[0], box[4] - box[1]) > self.recipes['stop_boxes']['junction_box']
            if shared and not whole and not self.lanes_dst.conflicts(*shared(anchor['loc'][0], anchor['loc'][1])):
                shared = None
            # A box with no street of its own (in a junction, on a roundabout ring) keeps its place relative to
            # the stop, mirrored in the stop's lane frame: left becomes right and its angle to the lane flips.
            with_stop = shared and anchor and self.stop_frame_mirror(anchor['loc'], shared(anchor['loc'][0],
                                                                                         anchor['loc'][1]))
            yaws = {}
            for c in boxes:
                own = shared and c is not anchor and self.approach_mirror(c['loc'][0], c['loc'][1], near=True)
                f = shared and (shared if c is anchor else own or (with_stop and with_stop[0]) or shared)
                if f is None:
                    # Out of reach under the ground: blueprints restore a box's collision when they load.
                    off.append(c['name'])
                    comps[c['name']] = [c['loc'][0], c['loc'][1], -self.recipes['stop_boxes']['buried_depth']]
                    continue
                cx_, cy_ = f(c['loc'][0], c['loc'][1])
                comps[c['name']] = [round(cx_, 3), round(cy_, 3), c['loc'][2]]
                if with_stop and f is with_stop[0]:
                    yaws[c['name']] = round(with_stop[1](c['rot'][2]), 3)
                # A mirror assumes a symmetric junction; on a lopsided one the box can land where no lane runs.
                if c is not anchor and not self.box_on_lanes(c, cx_, cy_, yaws.get(c['name'], c['rot'][2])):
                    self.flags.append(f"WARNING {actor['label']}: its {c['name']} watches no driving lane after the "
                                      'mirror (junction not symmetric); give the stop an OpenDRIVE signal')
            # The actor itself has no mesh; it goes with its boxes, or stays.
            f = shared
            nx, ny, yaw = x0, y0, yaw0
            if f is not None:
                nx, ny = f(x0, y0)
                yaw = mapped_yaw(f, x0, y0, yaw0, 'x')
            if anchor is not None and anchor['name'] in off:
                # Nothing left to stop for: the whole trigger goes, so neither the level nor the API keeps it.
                self.buried_stops.add(actor['name'])
                self.deletes.append(actor['name'])
                self.report['stop_boxes'].append(f"{actor['label']}: deleted (nothing left to stop for)")
                continue
            extra = {'world_components': comps, **({'world_yaws': yaws} if yaws else {})} if comps else {}
            self.set_pose(actor, nx, ny, yaw, **extra)
            gone = f', {len(off)} buried (they watched lanes that no longer cross)' if off else ''
            self.report['stop_boxes'].append(f"{actor['label']}: {len(comps) - len(off)} boxes reflected{gone}")

    def box_on_lanes(self, comp, x, y, yaw):
        """Whether a box component placed at a UE point and yaw covers some driving lane of the converted map,
        sampled on a 5 x 5 grid over its footprint."""
        carla = self.lanes_dst.carla
        if not comp.get('extent') or not comp.get('rel_scale'):
            return True
        hx, hy = (comp['extent'][i] * abs(comp['rel_scale'][i]) for i in (0, 1))
        a = math.radians(yaw)
        for i in range(5):
            for j in range(5):
                u, v = hx * (i / 2.0 - 1.0), hy * (j / 2.0 - 1.0)
                px, py = x + u * math.cos(a) - v * math.sin(a), y + u * math.sin(a) + v * math.cos(a)
                if self.lanes_dst.map.get_waypoint(carla.Location(px / 100.0, py / 100.0, 0.0), project_to_road=False,
                                                   lane_type=carla.LaneType.Driving) is not None:
                    return True
        return False

    def lane_heading(self, lanes, x, y):
        """Direction of travel, in radians, of the driving lane at a UE point, as the chord over the last few
        metres before it: the lane at a stop can flare towards the junction."""
        w = lanes.waypoint(x, y)
        if w is None:
            return None
        back = self.recipes['stop_boxes']['heading_span'] / 100.0
        here, prev = w.transform.location, w.previous(back)
        if prev:
            there = prev[0].transform.location
            return math.atan2(here.y - there.y, here.x - there.x)
        ahead = w.next(back)
        if not ahead:
            return None
        there = ahead[0].transform.location
        return math.atan2(there.y - here.y, there.x - here.x)

    def stop_frame_mirror(self, src, dst):
        """Point and yaw maps that keep a box's place relative to a stop moved from src to dst, mirrored in the
        stop's lane frame (forward kept, left and right swapped); None when a lane heading is unknown."""
        a = self.lane_heading(self.lanes_src, src[0], src[1])
        b = self.lane_heading(self.lanes_dst, dst[0], dst[1])
        if a is None or b is None:
            return None

        def point(x, y):
            dx, dy = x - src[0], y - src[1]
            fwd, side = dx * math.cos(a) + dy * math.sin(a), dx * math.sin(a) - dy * math.cos(a)
            return dst[0] + fwd * math.cos(b) - side * math.sin(b), dst[1] + fwd * math.sin(b) + side * math.cos(b)

        def yaw(deg):
            return wrap(math.degrees(b) - (deg - math.degrees(a)))
        return point, yaw

    def approach_mirror(self, x, y, near=False):
        """The reflection across the street a point approaches a junction on, or across its median for one
        carriageway of a divided street; None on a plain one-way street, whose traffic now leaves, and, with
        near, when that street is farther than street_reach or is not two-way."""
        w = self.street_waypoint(x, y, upstream=True)
        if w is None:
            return None
        # With near, only a street next to the point counts, not one the lane reaches across a junction.
        loc = w.transform.location
        if near and math.hypot(loc.x * 100.0 - x, loc.y * 100.0 - y) > self.recipes['stop_boxes']['street_reach']:
            return None
        road = self.source.conv.roads.get(str(w.road_id))
        if road is None:
            return None
        if self.two_way(w):
            return road_mirror(road)
        # A box beside a one-way street (a roundabout ring) goes with its stop box, across the stop's approach.
        if near:
            return None
        # One carriageway of a divided approach: the traffic now enters on the other one.
        return self.divided_mirror(w)

    # -- spawn points and parked vehicles -----------------------------------------

    def plan_spawn_points(self):
        """Puts each spawn point on the lane at its place, facing the new direction of travel."""
        for actor in self.of_role('spawn_point'):
            w = self.lanes_dst.waypoint(actor['loc'][0], actor['loc'][1])
            loc = w.transform.location
            moved = math.hypot(loc.x * 100 - actor['loc'][0], loc.y * 100 - actor['loc'][1])
            if moved > 300.0:
                self.flags.append(f"spawn point {actor['label']}: nearest lane is {moved / 100:.1f} m away")
            self.set_pose(actor, loc.x * 100, loc.y * 100, w.transform.rotation.yaw)
            self.report['spawn_points'].append(moved)

    def plan_parked_vehicles(self):
        """Turns around the vehicles parked along shoulder and parking lanes."""
        r = self.recipes['parked_vehicles']
        for actor in self.of_role('parked'):
            boxes = [c['box'] for c in actor['components'] if c.get('box') and c.get('visible', True)]
            if not boxes:
                continue
            cx_ = 0.5 * (min(b[0] for b in boxes) + max(b[3] for b in boxes))
            cy_ = 0.5 * (min(b[1] for b in boxes) + max(b[4] for b in boxes))
            w = self.lanes_src.waypoint(cx_, cy_, any_type=True)
            if w is None or str(w.lane_type) not in r['lane_types']:
                continue
            off = abs(wrap(actor['rot'][2] - w.transform.rotation.yaw))
            if min(off, 180.0 - off) > r['max_angle']:
                continue
            self.set_pose(actor, 2 * cx_ - actor['loc'][0], 2 * cy_ - actor['loc'][1], actor['rot'][2] + 180.0)
            self.report['parked'].append(actor['label'])

    def plan_route_planners(self):
        """Deletes the route planners; the OpenDriveActor regenerates them from the new file."""
        self.generate_routes = bool(self.of_role('opendrive'))
        if not self.generate_routes:
            self.flags.append('no OpenDriveActor in the level: route planners kept as they are (only the legacy '
                              'autopilot reads them)')
            self.report['route_planners'] = 0
            return
        for actor in self.of_role('route_planner'):
            self.deletes.append(actor['name'])
        self.report['route_planners'] = len(self.of_role('route_planner'))

    # -- markings ----------------------------------------------------------------

    def plan_markings(self):
        """Moves, mirrors, repaints or removes the paint of each marking object in the marking meshes."""
        r = self.recipes['markings']
        surface = self.road_surface()
        skip = self.plan_arrow_actors()
        objects = {k: e for k, e in self.source.elements.items()
                   if k.startswith('object:') and matches(e['name'], r['objects']) and k not in skip}
        # Pass 1: the paint of each marking object, per mesh.
        meshes, pieces = {}, {}
        for path, info in self.level['meshes'].items():
            if info['kind'] != 'marking':
                continue
            users = [a for a in self.level['actors'] if any(c.get('mesh') == path for c in a['components'])]
            if users and all(self.roles[a['name']] == 'arrow' for a in users):
                continue
            if len(users) != 1:
                self.flags.append(f'{path}: used by {len(users)} actors; markings on it left unchanged')
                continue
            pos, tri, _ = read_mesh(info['file'])
            rot, loc, scale = actor_matrix(users[0])
            world = (pos * scale) @ rot.T + loc
            meshes[path] = {'actor': users[0], 'world': world, 'tri': tri, 'rot': rot, 'loc': loc, 'scale': scale,
                            'patch': [], 'groups': []}
            cent = world[tri][:, :, :2].mean(1)
            islands = paint_islands(world, tri)
            claims = defaultdict(list)
            partial = {}
            letters = defaultdict(set)
            for key, e in objects.items():
                seeds = self.footprint(e, cent, r)
                if not seeds.any():
                    continue
                # Whole paint islands only, and only those inside the object's reach: lane lines run out of it.
                near = self.footprint(e, cent, dict(r, outline_margin=r['outline_margin'] + 100.0,
                                                    box_margin=r['box_margin'] + 100.0))
                lines = len(e['outline']) >= 2
                text = matches(e['name'], r['translated'])
                for island in np.unique(islands[seeds]):
                    members = islands == island
                    if text:
                        if near[members].all() and self.letter_like(e, cent[members], r):
                            letters[island].add(key)
                    elif near[members].all() and (lines or self.centred(e, cent[members].mean(0), r)):
                        claims[island].append(key)
                    elif lines:
                        # Stop lines join the lane edges in one island; take just the part along the line.
                        partial[key] = partial.get(key, np.zeros(len(tri), bool)) | (members & seeds)
            # Text goes by whole words, each to the text object whose reference point is nearest the word's centre:
            # that point can sit at one end of the text, so single letters can be nearer a neighbour's.
            for word in self.words(list(letters), islands, cent):
                keys = set().union(*(letters[i] for i in word))
                wx, wy = cent[np.isin(islands, word)].mean(0)
                best = min(keys, key=lambda k, x=wx, y=wy: math.hypot(objects[k]['x'] - x, objects[k]['y'] - y))
                for i in word:
                    claims[i].append(best)
            # An island two objects reach goes to a stencil before a line (stop lines reach over the STOP
            # text), else to the object whose reference point is nearest.
            owner = {}
            for island, keys in claims.items():
                stencils = [k for k in keys if len(objects[k]['outline']) < 2] or keys
                cx_, cy_ = cent[islands == island].mean(0)
                owner[island] = min(stencils, key=lambda k, x=cx_, y=cy_: math.hypot(objects[k]['x'] - x,
                                                                                   objects[k]['y'] - y))
            sel_of = {}
            for island, best in owner.items():
                sel_of[best] = sel_of.get(best, np.zeros(len(tri), bool)) | (islands == island)
            taken = np.zeros(len(tri), bool)
            for key in objects:
                if key not in sel_of and key not in partial:
                    continue
                none = np.zeros(len(tri), bool)
                sel = sel_of.get(key, none) | partial.get(key, none)
                sel &= ~taken
                if sel.any():
                    taken |= sel
                    pieces.setdefault(key, []).append((path, np.nonzero(sel)[0]))
            meshes[path].update(islands=islands, taken=taken)
        self.stray_stencils(objects, meshes, pieces, r)
        for key, e in objects.items():
            if key not in pieces and self.ops.kind(key) is not None:
                self.flags.append(f"{e['name']} ({key}): no paint found under it in the marking meshes")
                self.markings_out.append({'kind': 'paint_missing', 'object': key, 'name': e['name'],
                                          'at': [round(e['x'], 1), round(e['y'], 1)]})
        # Arrow shapes by the turns they mark, to repaint an arrow whose lane turns differently now.
        arrows = self.arrow_turns()
        templates = {}
        for key in pieces:
            name = objects[key]['name']
            if name.startswith('Stencil_Arrow') and name in arrows:
                templates.setdefault(arrows[name], key)
        # One clean copy of the text is painted at every lane: the text whose paint has the most common size,
        # so a word cut by a mesh seam or a neighbour's letters is not copied.
        text = [k for k in pieces if matches(objects[k]['name'], r['translated'])]
        sizes = defaultdict(list)
        for k in text:
            sizes[sum(len(t) for _, t in pieces[k])].append(k)
        text_template = max(sizes.values(), key=len)[0] if sizes else None
        # The road has holes where paint was cut in; that paint stays, flush with it, so it counts as road.
        ground = RoadSurface(np.concatenate([surface.tri] + [m['world'][m['tri']] for m in meshes.values()])) \
            if surface is not None and meshes else surface
        # Pass 2: what happens to each piece.
        for key, parts in pieces.items():
            e = objects[key]
            kind = self.ops.kind(key)
            if kind is None:
                continue
            count = sum(len(tids) for _, tids in parts)
            for path, tids in parts:
                meshes[path]['patch'] += tids.tolist()
            if kind == 'removed':
                self.report['markings'].append(f"{e['name']} ({key}): removed with its object, {count} triangles")
                continue
            new = self.target.elements[key]
            # Stop paint belongs to its stop: a stop that was buried gets no new paint.
            owner = self.stop_of_paint(e)
            if owner in self.buried_stops:
                self.report['markings'].append(f"{e['name']} ({key}): not repainted, its stop "
                                               f"{self.actors[owner]['label']} was buried")
                continue
            src_key, how, marks = key, 'mirrored', None
            if kind == 'turn':
                f, flip, how = rigid_mapper(e, new), False, 'moved'
            elif matches(e['name'], r['translated']):
                # The template text, centred on the lane at the place this text's paint moves to and facing
                # the lane's traffic as the template faced its own.
                cx, cy = self.paint_centre(meshes, pieces[key])
                g = self.ops.mapper(key)
                rx, ry = g(e['x'], e['y'])
                mx, my = g(cx, cy)
                lane = self.lanes_dst.waypoint(mx + new['x'] - rx, my + new['y'] - ry)
                tx, ty = self.paint_centre(meshes, pieces[text_template])
                home = self.lanes_src.waypoint(tx, ty)
                old = {'x': tx, 'y': ty, 'yaw': home.transform.rotation.yaw}
                spot = {'x': lane.transform.location.x * 100.0, 'y': lane.transform.location.y * 100.0,
                        'yaw': lane.transform.rotation.yaw}
                src_key, f, flip, how = text_template, rigid_mapper(old, spot), False, 'repainted centred on its lane'
            else:
                f, flip = self.ops.mapper(key), True
            if e['name'].startswith('Stencil_Arrow'):
                # What it marks: the turns its own lane allowed in the source, swapped by a mirror; the map-wide
                # meaning of its shape only when that lane says nothing.
                own = self.lanes_src.turns(e['x'], e['y'])
                swap = {'left': 'right', 'right': 'left'}
                want = (tuple(sorted(swap.get(x, x) for x in own)) if flip else own) if own \
                    else arrows.get(new['name'])
                have = self.lanes_dst.turns(new['x'], new['y'])
                spot = self.lanes_dst.waypoint(new['x'], new['y'])
                if spot is not None and spot.is_junction:
                    # Mirrored into a junction, it no longer stands before one: nothing for it to mark.
                    self.report['markings'].append(f"{e['name']} ({key}): removed, its new place is in a junction")
                    continue
                if not have:
                    self.report['markings'].append(f"{e['name']} ({key}): removed, no junction ahead of its new place")
                    continue
                if want and set(want) != set(have):
                    # An arrow must mark exactly what its lane allows: repaint with a shape that does, else remove.
                    # A turn arrow is not turned into a straight one: on a lane that only goes on, it marks nothing.
                    template = templates.get(have) if set(have) != {'straight'} else None
                    if template is None:
                        self.report['markings'].append(f"{e['name']} ({key}): removed, marks {'+'.join(want)} but "
                                                       f"its lane allows {'+'.join(have)} and no arrow of the map "
                                                       'marks exactly that')
                        continue
                    src_key, flip = template, False
                    how = f"repainted with {objects[template]['name']} (lane allows {'+'.join(have)})"
                    f = rigid_mapper(objects[template], new)
                    marks = have
            if matches(e['name'], self.recipes['stop_boxes']['paint']) and not self.paint_needed(meshes, pieces[src_key], f):
                # Mirrored onto lanes that cross nothing: no stop there, so no paint.
                self.report['markings'].append(f"{e['name']} ({key}): removed, its new lanes give way to nothing")
                continue
            self.lay_paint(meshes, ground, pieces[src_key], f, flip)
            if e['name'].startswith('Stencil_Arrow') and marks is None:
                marks = want
            self.record_paint(meshes, pieces[src_key], f, key, e['name'], marks)
            self.report['markings'].append(f"{e['name']} ({key}): {how} as {new['name']}, {count} triangles in "
                                           f'{len(parts)} meshes')
        # The road meshes have holes cut where the paint was; old paint stays to fill them, as asphalt.
        road_material = next((m for a in self.level['actors'] for c in a['components']
                              if self.level['meshes'].get(c.get('mesh') or '', {}).get('kind') == 'road'
                              for m in c.get('materials') or [] if m), None)
        if road_material is None:
            self.flags.append('no road material found; old paint is deleted, which can leave holes in the road')
        for path, mesh in meshes.items():
            if not mesh['patch'] and not mesh['groups']:
                continue
            mesh_dir, mesh_file = path.rsplit('/', 1)
            base = mesh_file.split('.')[0]
            # One folder per new level, so levels converted from meshes in the same folder do not collide.
            folder = f"{os.path.dirname(mesh_dir)}/{os.path.basename(self.args.target_level)}"
            self.meshes.append({'actor': mesh['actor']['name'], 'source': path.split('.')[0],
                                'target': f'{folder}/{base}_{self.args.suffix}',
                                'patch_material': self.patch_material(mesh) or road_material,
                                'patch': sorted(set(mesh['patch'])), 'groups': mesh['groups'],
                                'patch_uvs': self.patch_uvs(mesh)})

    @staticmethod
    def lay_paint(meshes, ground, parts, f, flip):
        """Lays a copy of some paint, moved by f, back into the meshes it came from, on the road under it."""
        for src_path, src_tids in parts:
            src = meshes[src_path]
            positions = {}
            for v in np.unique(src['tri'][src_tids].ravel()):
                x, y, z = src['world'][v]
                nx, ny = f(x, y)
                if ground is not None:
                    z0, z1 = ground.height(x, y), ground.height(nx, ny)
                    if z1 is None:
                        z1 = ground.top(nx, ny, PAINT_REACH)
                    if z0 is not None and z1 is not None:
                        z = z1 + max(z - z0, 0.0) + PAINT_LIFT
                local = ((np.array([nx, ny, z]) - src['loc']) @ src['rot']) / src['scale']
                positions[int(v)] = local.round(4).tolist()
            src['groups'].append({'from': src_path.split('.')[0], 'flip': flip,
                                  'triangles': src_tids.tolist(), 'positions': positions})

    def paint_needed(self, meshes, parts, f):
        """Whether stop paint moved by f covers a lane that gives way to someone: sampled along the paint,
        some lane under it leads into a junction where it crosses or merges with another road."""
        pts = np.concatenate([meshes[p]['world'][meshes[p]['tri'][tids].ravel()][:, :2] for p, tids in parts])
        moved = np.array([f(x, y) for x, y in pts])
        centre = moved.mean(0)
        axis = np.linalg.svd(moved - centre)[2][0]
        span = (moved - centre) @ axis
        for k in np.linspace(span.min(), span.max(), 5):
            x, y = centre + k * axis
            if self.lanes_dst.waypoint(x, y) is not None and self.lanes_dst.conflicts(x, y):
                return True
        return False

    @staticmethod
    def paint_centre(meshes, parts):
        """The centre of the paint of a marking object, from its triangles' vertices in the world."""
        pts = np.concatenate([meshes[path]['world'][meshes[path]['tri'][tids].ravel()] for path, tids in parts])
        return float(pts[:, 0].mean()), float(pts[:, 1].mean())

    def patch_material(self, mesh):
        """The material of the road under a marking mesh's old paint: the most common among the road triangles
        nearest the patched triangles (the first road material of the level can be a sidewalk's)."""
        surface = self.road_surface()
        if surface is None or not mesh['patch']:
            return None
        votes = defaultdict(int)
        for t in set(mesh['patch']):
            m = surface.material_at(*mesh['world'][mesh['tri'][t]][:, :2].mean(0))
            if m:
                votes[m] += 1
        return max(votes, key=votes.get) if votes else None

    def patch_uvs(self, mesh):
        """For each patched triangle, the road's texture UVs at its corners, so the asphalt laid on old paint
        lines up with the road around it; empty when the road UVs are not a planar projection."""
        surface = self.road_surface()
        out = []
        for t in sorted(set(mesh['patch'])):
            corners = [surface.uv_at(*mesh['world'][v][:2]) if surface else None for v in mesh['tri'][t]]
            if all(corners):
                out.append([int(t), corners])
        return out

    def words(self, ids, islands, cent):
        """Groups paint islands into words: islands closer than word_gap to each other belong together."""
        gap = self.recipes['markings']['word_gap']
        pts = {i: cent[islands == i] for i in ids}
        parent = {i: i for i in ids}

        def root(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i
        for a_i, a in enumerate(ids):
            for b in ids[a_i + 1:]:
                pa, pb = pts[a], pts[b]
                if np.hypot(*(pa[:, None, :] - pb[None, :, :]).transpose(2, 0, 1)).min() < gap:
                    parent[root(b)] = root(a)
        groups = defaultdict(list)
        for i in ids:
            groups[root(i)].append(i)
        return list(groups.values())

    @staticmethod
    def centred(e, point, r):
        """Whether a point lies within half an object's width of its axis: lane lines run beside stencils."""
        h = math.radians(e['yaw'])
        d = np.asarray(point) - np.array([e['x'], e['y']])
        return abs(-d[0] * math.sin(h) + d[1] * math.cos(h)) <= e['width'] / 2 + r['box_margin']

    def letter_like(self, e, points, r):
        """Whether a paint island is part of a stencil's text rather than a lane line: no longer than the
        stencil, and not a thin strip lying along a lane boundary (road text is stretched, so a letter can be
        thin too, and near junctions the boundary is not reliable alone)."""
        h = math.radians(e['yaw'])
        d = points - points.mean(0)
        along = d[:, 0] * math.cos(h) + d[:, 1] * math.sin(h)
        across = -d[:, 0] * math.sin(h) + d[:, 1] * math.cos(h)
        long_side, short_side = sorted((np.ptp(along), np.ptp(across)), reverse=True)
        if long_side > max(e['length'], e['width']) + r['box_margin']:
            return False
        if long_side <= r['letter_aspect'] * max(short_side, 1.0):
            return True
        x, y = points.mean(0)
        w = self.lanes_src.waypoint(x, y, any_type=True)
        if w is None:
            return True
        loc, right = w.transform.location, w.transform.get_right_vector()
        offset = abs((x / 100.0 - loc.x) * right.x + (y / 100.0 - loc.y) * right.y)
        return offset < w.lane_width / 2 - r['boundary_margin'] / 100.0

    def stray_stencils(self, objects, meshes, pieces, r):
        """Stencils with no paint under them: an unclaimed paint island of the object's size along its axis,
        within stray_reach, is taken as theirs (the OpenDRIVE object can stand metres from its paint)."""
        tol = r['stray_size_tolerance']
        for key, e in objects.items():
            if key in pieces or len(e['outline']) >= 2 or matches(e['name'], r['translated']) \
                    or not e['length'] or not e['width']:
                continue
            h = math.radians(e['yaw'])
            u, v = np.array([math.cos(h), math.sin(h)]), np.array([-math.sin(h), math.cos(h)])
            best = None
            for path, m in meshes.items():
                cent = m['world'][m['tri']][:, :, :2].mean(1)
                d = cent - np.array([e['x'], e['y']])
                near = (np.abs(d @ u) < r['stray_reach']) & (np.abs(d @ v) < e['width']) & ~m['taken']
                for island in np.unique(m['islands'][near]):
                    members = (m['islands'] == island)
                    if (members & m['taken']).any():
                        continue
                    pts = m['world'][np.unique(m['tri'][members].ravel())][:, :2] - np.array([e['x'], e['y']])
                    along, across = np.ptp(pts @ u), np.ptp(pts @ v)
                    if abs(along - e['length']) > tol * e['length'] or abs(across - e['width']) > tol * e['width']:
                        continue
                    gap = abs(float(((cent[members] - [e['x'], e['y']]) @ u).mean()))
                    if best is None or gap < best[0]:
                        best = (gap, path, members)
            if best:
                _, path, members = best
                meshes[path]['taken'] |= members
                pieces[key] = [(path, np.nonzero(members)[0])]
                self.flags.append(f"{e['name']} ({key}): paint found {best[0] / 100:.1f} m along from the object")

    @staticmethod
    def footprint(e, cent, r):
        """The marking triangles whose centroids lie in an object's outline, or near it for line outlines."""
        if len(e['outline']) >= 2:
            pts = np.array(e['outline'])
            if len(pts) >= 3 and np.ptp(pts, axis=0).min() > 50.0:
                from matplotlib.path import Path
                return Path(pts).contains_points(cent, radius=r['box_margin'])
            dmin = np.full(len(cent), np.inf)
            for a, b in zip(pts[:-1], pts[1:]):
                ab = b - a
                f = np.clip(((cent - a) @ ab) / max(ab @ ab, 1e-9), 0, 1)
                dmin = np.minimum(dmin, np.linalg.norm(cent - (a + f[:, None] * ab), axis=1))
            return dmin < r['outline_margin']
        # The reference point of painted stencils can sit at either end, so reach the full size both ways.
        h = math.radians(e['yaw'])
        u, v = np.array([math.cos(h), math.sin(h)]), np.array([-math.sin(h), math.cos(h)])
        d = cent - np.array([e['x'], e['y']])
        return (np.abs(d @ u) < e['length'] + r['box_margin']) & (np.abs(d @ v) < e['width'] + r['box_margin'])

    def stop_of_paint(self, e):
        """The legacy stop actor a piece of stop paint (STOP text, stop line) belongs to in the source level:
        the one with a box nearest it on the street the paint lies on, within paint_reach; None otherwise."""
        r = self.recipes['stop_boxes']
        if not matches(e['name'], r['paint']):
            return None
        w = self.street_waypoint(e['x'], e['y'], upstream=True)
        best = None
        for actor in self.of_role('stop_box'):
            for c in actor['components']:
                if c['class'] != 'BoxComponent' or 'loc' not in c:
                    continue
                d = math.hypot(c['loc'][0] - e['x'], c['loc'][1] - e['y'])
                if d > r['paint_reach'] or (best and d >= best[0]):
                    continue
                b = self.street_waypoint(c['loc'][0], c['loc'][1], upstream=True)
                if w is None or b is None or (b.road_id, b.lane_id) == (w.road_id, w.lane_id):
                    best = (d, actor['name'])
        return best[1] if best else None

    def plan_arrow_actors(self):
        """Mirrors arrows that are actors of their own to their new lane, swapping the arrow when the lane turns
        differently; returns the marking objects they stand for, whose paint is then not looked for."""
        r = self.recipes['arrow_actors']
        arrows = self.of_role('arrow')
        # What each arrow marks, by mesh and handedness, learnt from the source lanes.
        seen = defaultdict(lambda: defaultdict(int))
        for a in arrows:
            turns = self.lanes_src.turns(a['loc'][0], a['loc'][1])
            if turns:
                seen[(a['components'][0]['mesh'], a['scale'][0] < 0)][turns] += 1
        swap = {'left': 'right', 'right': 'left'}
        marks = {}
        for (mesh, neg), counts in seen.items():
            marks[(mesh, neg)] = max(counts, key=counts.get)
        for (mesh, neg), turns in list(marks.items()):
            marks.setdefault((mesh, not neg), tuple(sorted(swap.get(x, x) for x in turns)))
        stencils = {k: e for k, e in self.source.elements.items()
                    if k.startswith('object:') and e['name'].startswith('Stencil_Arrow')}
        used = set()
        for a in arrows:
            x, y, yaw0 = a['loc'][0], a['loc'][1], a['rot'][2]
            mesh, neg = a['components'][0]['mesh'], a['scale'][0] < 0
            key = next((k for k, e in stencils.items() if math.hypot(e['x'] - x, e['y'] - y) < r['object_reach']), None)
            if key:
                used.add(key)
            w0 = self.lanes_src.waypoint(x, y)
            if w0 is None:
                continue
            if key and self.ops.kind(key) == 'removed':
                self.deletes.append(a['name'])
                self.report['markings'].append(f"{a['label']}: removed with its object {key}")
                continue
            dyaw = None
            if key and self.ops.kind(key):
                f, mirrored = self.ops.mapper(key), self.ops.reflects(key)
            elif self.two_way(w0):
                f, mirrored = road_mirror(self.source.conv.roads[str(w0.road_id)]), True
            else:
                # The road is reversed: the arrow goes before the junction at its other end.
                (f, dyaw), mirrored = one_way_turn(self.source.conv.roads[str(w0.road_id)], x, y), False
            nx, ny = f(x, y)
            w1 = self.lanes_dst.waypoint(nx, ny)
            if w1 is None:
                self.flags.append(f"{a['label']}: no driving lane at its new place ({nx / 100:.1f}, {ny / 100:.1f}) m")
                continue
            if w1.is_junction:
                # Mirrored into a junction, it no longer stands before one: nothing for it to mark.
                self.deletes.append(a['name'])
                self.report['markings'].append(f"{a['label']}: removed, its new place is in a junction")
                continue
            if dyaw is None:
                dyaw = w1.transform.rotation.yaw - w0.transform.rotation.yaw
            yaw = yaw0 + dyaw
            neg ^= mirrored
            allows = self.lanes_dst.turns(nx, ny)
            if not allows:
                self.deletes.append(a['name'])
                self.report['markings'].append(f"{a['label']}: removed, no junction ahead of its new place")
                continue
            have = marks.get((mesh, neg))
            how = 'mirrored' if mirrored else 'turned around'
            if allows and have and set(have) != set(allows):
                # An arrow must mark exactly what its lane allows: swap to a shape that does, else remove.
                pick = next((v for v, m in marks.items() if set(m) == set(allows)), None) \
                    if set(allows) != {'straight'} else None
                if pick is None:
                    self.deletes.append(a['name'])
                    self.report['markings'].append(f"{a['label']}: removed, marks {have} but its lane allows {allows}")
                    continue
                mesh, neg = pick
                how = f'repainted ({have} -> {marks[pick]}, lane allows {allows})'
            s = a['scale']
            scale = [round(abs(s[0]) * (-1 if neg else 1), 4), s[1], s[2]]
            extra = {'scale': scale}
            if mesh != a['components'][0]['mesh']:
                extra['mesh'] = mesh
            nx, ny = self.centre_on_lane(a, mesh, scale, nx, ny, yaw)
            self.set_pose(a, nx, ny, yaw, **extra)
            self.markings_out.append({'kind': 'arrow_actor', 'name': a['name'], 'label': a['label'],
                                      'paint': self.actor_paint_centre(a, mesh, scale, nx, ny, yaw),
                                      'marks': sorted(marks.get((mesh, neg)) or [])})
            self.report['markings'].append(f"{a['label']}: {how}")
        return used

    def record_paint(self, meshes, parts, f, key, name, marks):
        """Notes where a piece of paint now lies, for the evaluator: its centre, its long axis's ends and, for
        an arrow, the turns it marks."""
        pts = np.concatenate([meshes[p]['world'][meshes[p]['tri'][tids].ravel()][:, :2] for p, tids in parts])
        moved = np.array([f(x, y) for x, y in pts])
        centre = moved.mean(0)
        axis = np.linalg.svd(moved - centre)[2][0]
        span = (moved - centre) @ axis
        ends = [(centre + span.min() * axis).round(1).tolist(), (centre + span.max() * axis).round(1).tolist()]
        kind = 'arrow' if name.startswith('Stencil_Arrow') else 'stop_line' if matches(name, ['StopLine*']) \
            else 'stop_text' if matches(name, ['Stencil_STOP*']) else 'other'
        self.markings_out.append({'kind': kind, 'object': key, 'name': name, 'centre': centre.round(1).tolist(),
                                  'ends': ends, 'marks': sorted(marks) if marks else None})

    def actor_paint_centre(self, actor, mesh, scale, x, y, yaw):
        """Where an arrow actor's paint centre lies in the world, from its mesh's local box."""
        box, _ = self.footprint_of(mesh, actor['components'][0])
        if not box:
            return [round(x, 1), round(y, 1)]
        a = math.radians(yaw)
        lx, ly = (box[0] + box[3]) / 2.0 * scale[0], (box[1] + box[4]) / 2.0 * scale[1]
        return [round(x + lx * math.cos(a) - ly * math.sin(a), 1), round(y + lx * math.sin(a) + ly * math.cos(a), 1)]

    def centre_on_lane(self, actor, mesh, scale, x, y, yaw):
        """Slides an arrow actor across its lane so its paint, not its pivot, sits on the lane's centre line:
        arrow meshes are not centred on their pivots, and a flip or a swapped mesh moves the paint."""
        box, _ = self.footprint_of(mesh, actor['components'][0])
        w = self.lanes_dst.waypoint(x, y)
        if not box or w is None:
            return x, y
        a = math.radians(yaw)
        lx, ly = (box[0] + box[3]) / 2.0 * scale[0], (box[1] + box[4]) / 2.0 * scale[1]
        px, py = x + lx * math.cos(a) - ly * math.sin(a), y + lx * math.sin(a) + ly * math.cos(a)
        r = w.transform.get_right_vector()
        loc = w.transform.location
        off = (px - loc.x * 100.0) * r.x + (py - loc.y * 100.0) * r.y
        return x - off * r.x, y - off * r.y

    @staticmethod
    def across(road, x, y):
        """How the conversion moves a point of a road: mirrored across it, or turned around on a one-way road;
        returns the mapper and, for the turn, the change of yaw."""
        s = road.geometry.project(*ue_to_od(x, y))[0]
        if road.driving_band(s, 1) is not None and road.driving_band(s, -1) is not None:
            return road_mirror(road), None
        return one_way_turn(road, x, y)

    def two_way(self, w):
        """Whether a waypoint's road has driving lanes both ways at that point."""
        road = self.source.conv.roads[str(w.road_id)]
        return road.driving_band(w.s, 1) is not None and road.driving_band(w.s, -1) is not None

    def arrow_turns(self):
        """The turns each arrow type marks, learnt from the source map's arrows on lanes before a junction."""
        seen = defaultdict(lambda: defaultdict(int))
        for e in self.source.elements.values():
            if e['name'].startswith('Stencil_Arrow'):
                seen[e['name']][self.lanes_src.turns(e['x'], e['y'])] += 1
        swap = {'left': 'right', 'right': 'left'}
        out = {}
        for name, counts in seen.items():
            out[name] = max(counts, key=counts.get)
            mirror = name[:-1] + ('L' if name.endswith('R') else 'R')
            out.setdefault(mirror, tuple(sorted(swap.get(t, t) for t in out[name])))
        return out

    # -- checks ------------------------------------------------------------------

    def check_spots(self):
        """Flags signal actors on a driving lane, too far from their signal, or against a pole."""
        ignore = ('Terrain', 'Decal', 'Road', '0_Tools', 'Foliage', 'Landscape')
        lights_signs = [n for n, e in self.edits.items() if e.get('signal')]
        for name in lights_signs:
            e = self.edits[name]
            actor = self.actors[name]
            x, y = e['loc'][0], e['loc'][1]
            clr = self.lanes_dst.clearance(x, y)
            if clr < 0:
                self.flags.append(f"{actor['label']}: stands on a driving lane at ({x / 100:.1f}, {y / 100:.1f}) m")
            sig = self.target.elements.get(e['signal'])
            sx, sy = self.signal_moves.get(e['signal'], (sig['x'], sig['y']) if sig else (x, y))
            if math.hypot(sx - x, sy - y) > self.recipes['lights']['signal_reach']:
                self.flags.append(f"{actor['label']}: {math.hypot(sx - x, sy - y) / 100:.1f} m from "
                                  f"its signal {e['signal']}; the server ties actors within 5 m")
            hits = []
            for other in self.level['actors']:
                if other['name'] == name or other['name'] in self.edits or other['name'] in self.deletes:
                    continue
                if any(k in other['folder'] for k in ignore) or short_class(other) in ('Actor', 'GroupActor'):
                    continue
                for c in other['components']:
                    box = c.get('box')
                    # Poles, trunks and street furniture only: bounds of arms and canopies cover empty air.
                    if not box or not c.get('mesh') or box[3] - box[0] > 150 or box[4] - box[1] > 150:
                        continue
                    if box[0] - 20 <= x <= box[3] + 20 and box[1] - 20 <= y <= box[4] + 20 and \
                            box[5] > actor['loc'][2] and box[2] < actor['loc'][2] + 300:
                        hits.append(other['label'])
                        break
            if hits:
                self.flags.append(f"{actor['label']}: its pole meets {', '.join(sorted(set(hits)))}; move one by hand")

    def sublevels(self):
        """The streamed sublevels holding an actor the plan touches, each with the path of its copy."""
        touched = set(self.edits) | set(self.deletes) | {m['actor'] for m in self.meshes}
        persistent = self.level['level']
        folder = os.path.dirname(persistent) + '/Sublevels/' + os.path.basename(self.args.target_level)
        levels = {self.actors[n].get('level') for n in touched if n in self.actors}
        # Same file names in a folder of their own, so CARLA's map layers still find them by name.
        return {lv: f'{folder}/{os.path.basename(lv)}' for lv in sorted(levels - {persistent, None})}

    def run(self):
        """Plans every kind of actor and returns the plan."""
        self.foreign_refs = self.foreign_light_references()
        self.merged_lights = self.lights_sharing_an_entry()
        self.plan_signal_actors()
        self.dropped_signals |= self.unplaced_give_way_to_nothing()
        self.plan_plates()
        self.plan_stop_boxes()
        self.plan_spawn_points()
        self.plan_parked_vehicles()
        self.plan_route_planners()
        self.plan_markings()
        self.check_spots()
        return {
            'source_level': self.level['level'], 'target_level': self.args.target_level,
            'sublevels': self.sublevels(),
            'edits': self.edits, 'delete': sorted(set(self.deletes)), 'meshes': self.meshes,
            'recipes': self.light_mirrors, 'light_groups': self.recipes.get('light_groups'),
            'generate_routes': self.generate_routes,
            # A World Partition copy loads only these actors: the ones the dump kept.
            'world_partition': bool(self.level.get('world_partition')),
            'load': [a['name'] for a in self.level['actors']] if self.level.get('world_partition') else []}

    def orphan_added_signals(self):
        """Signals the preprocess added whose actor ends up without them: deleted, mirrored, or a legacy stop
        trigger reflected or buried. Left in the file, the server would spawn a sign of its own at each."""
        out = set()
        for key, name in self.added_signals.items():
            edit = self.edits.get(name, {})
            if name in self.deletes or edit.get('signal') != key or OPENDRIVE_TRIGGERS not in (edit.get('tags') or []):
                out.add(key)
        return out

    def write_target_xodr(self, path):
        """Writes the target OpenDRIVE file with the signals that moved with their light, without the signals
        dropped by the plan."""
        with open(self.args.target_xodr, encoding='utf-8') as xodr:
            text = xodr.read()
        dropped = self.dropped_signals | self.orphan_added_signals()
        for road, s, sid in self.foreign_refs:
            # A light's reference on an entry it did not govern in the source: dropped, inside its own road only.
            block = re.search(rf'<road\b[^>]*\bid="{re.escape(road)}"[^>]*>.*?</road>', text, flags=re.S)
            if block:
                body = re.sub(rf'[ \t]*<signalReference\b(?=[^>]*\bid="{re.escape(sid)}")(?=[^>]*\bs="{re.escape(s)}")'
                              rf'[^>]*?(/>|>.*?</signalReference>)[ \t]*\n?', '', block.group(0), count=1, flags=re.S)
                text = text[:block.start()] + body + text[block.end():]
        self.report['foreign_refs'] = [f'light {sid}: reference on junction road {road} dropped (an entry it did '
                                       'not govern)' for road, s, sid in self.foreign_refs]
        for key, kept in self.merged_lights.items():
            sig_id, kept_id = re.escape(key.split(':', 1)[1]), kept.split(':', 1)[1]
            # The kept light takes the dropped one's references; the dropped signal and its control entries go.
            text = re.sub(rf'(<signalReference\b[^>]*\bid=")({sig_id})(")', rf'\g<1>{kept_id}\3', text)
            text = re.sub(rf'[ \t]*<signal\b[^>]*\bid="{sig_id}"[^>]*?(/>|>.*?</signal>)[ \t]*\n?', '', text, flags=re.S)
            text = re.sub(rf'[ \t]*<control\b[^>]*\bsignalId="{sig_id}"[^>]*/>[ \t]*\n?', '', text)
        for key in sorted(dropped):
            sig_id = re.escape(key.split(':', 1)[1])
            # The signal and every reference to it, written either self-closing or with a body.
            text = re.sub(rf'[ \t]*<(signal|signalReference)\b[^>]*\bid="{sig_id}"[^>]*?(/>|>.*?</\1>)[ \t]*\n?',
                          '', text, flags=re.S)
            # And the controller entries that name it: the server's parser does not survive a dangling one.
            text = re.sub(rf'[ \t]*<control\b[^>]*\bsignalId="{sig_id}"[^>]*/>[ \t]*\n?', '', text)
        # A controller left with no signal goes, with the junctions' references to it.
        for empty in re.finditer(r'[ \t]*<controller\b[^>]*\bid="([^"]+)"[^>]*>\s*</controller>[ \t]*\n?', text):
            ctrl = re.escape(empty.group(1))
            text = text.replace(empty.group(0), '')
            text = re.sub(rf'[ \t]*<controller\b[^>]*\bid="{ctrl}"[^>]*/>[ \t]*\n?', '', text)
        self.report['dropped_signals'] = sorted(dropped)
        for key, (x, y) in self.signal_moves.items():
            sig_id = key.split(':', 1)[1]
            road = self.target.conv.roads[self.target.elements[key]['road']]
            s, t, _ = road.geometry.project(*ue_to_od(x, y))
            s = min(max(s, 0.0), road.length)
            # Edit the tag as text so the rest of the file keeps the converter's formatting.
            tag = re.search(rf'<signal\b[^>]*\bid="{re.escape(sig_id)}"[^>]*>', text)
            new = re.sub(r'\bs="[^"]*"', f's="{s:.6f}"', tag.group(0), count=1)
            new = re.sub(r'\bt="[^"]*"', f't="{t:.6f}"', new, count=1)
            text = text[:tag.start()] + new + text[tag.end():]
        with open(path, 'w', encoding='utf-8') as out:
            out.write(text)

    def write_report(self, path):
        """Writes the human-readable report of the plan."""
        rep = self.report
        lines = [f"# {self.level['level']} -> {self.args.target_level}", '']
        lines.append(f"- signal actors moved: {len(rep['signals'])}")
        lines.append(f"- plates moved with their host: {len(rep['plates'])}")
        lines.append(f"- legacy stop actors reflected: {len(rep['stop_boxes'])}")
        if self.signs_to_xodr:
            lines.append('- sign actors deleted, their signs now come from the OpenDRIVE file: '
                         f'{len(self.signs_to_xodr)}')
        if rep['spawn_points']:
            lines.append(f"- spawn points snapped to the new lanes: {len(rep['spawn_points'])} "
                         f"(largest move {max(rep['spawn_points']):.0f} cm)")
        lines.append(f"- parked vehicles turned around: {len(rep['parked'])}")
        lines.append(f"- route planners deleted and regenerated: {rep['route_planners']}")
        lines.append(f"- marking meshes rebuilt: {len(self.meshes)}")
        lines += ['', '## Flags (check these)', ''] + [f'- {f}' for f in self.flags or ['none']]
        lines += ['', '## Lights fitted to the kerb', ''] + [f'- {f}' for f in rep['fitted'] or ['none']]
        lines += ['', '## Light references dropped', ''] + [f'- {f}' for f in rep.get('foreign_refs') or ['none']]
        lines += ['', '## Signals dropped from the converted file', '',
                  'Signals whose rule no actor carries any more (an added signal whose actor was mirrored, reflected or '
                  'buried, or a stop or yield left with nothing to give way to); left in the file, the server would '
                  'spawn a sign of its own at each.', ''] + [f'- {k}' for k in rep['dropped_signals'] or ['none']]
        built = sorted(label for label, _, choice, _ in rep['boxes'] if choice == 'xodr')
        mirrored = sorted((label, reason) for label, _, choice, reason in rep['boxes'] if choice == 'mirror')
        lines += ['', f"## Trigger boxes ({getattr(self.args, 'boxes', 'auto')})", '',
                  f'{len(built)} built by the server from their signal, {len(mirrored)} mirrored.', '']
        if getattr(self.args, 'boxes', 'auto') != 'mirror':
            lines += [f'- {label}: mirrored, {reason}' for label, reason in mirrored]
        lines += ['', '## Signal actors', '', '| actor | signal | operation | moved (m) |', '| --- | --- | --- | --- |']
        for label, key, kind, x0, y0, nx, ny in rep['signals']:
            lines.append(f'| {label} | {key} | {kind} | {math.hypot(nx - x0, ny - y0) / 100:.1f} |')
        lines += ['', '## Legacy stop actors', ''] + [f'- {m}' for m in rep['stop_boxes'] or ['none']]
        lines += ['', '## Markings', ''] + [f'- {m}' for m in rep['markings']]
        lines += ['', '## Removed', ''] + [f'- {m}' for m in rep['removed'] or ['none']]
        with open(path, 'w', encoding='utf-8') as out:
            out.write('\n'.join(lines) + '\n')


def main():
    """Parses the arguments, plans and writes plan.json and report.md."""
    parser = argparse.ArgumentParser(description=__doc__.split('\n', maxsplit=1)[0])
    parser.add_argument('--dump', required=True, help='directory dump_level.py wrote')
    parser.add_argument('--source-xodr', required=True)
    parser.add_argument('--target-xodr', required=True)
    parser.add_argument('--ops', required=True, help='the --ops file of convert_xodr_traffic_side.py')
    parser.add_argument('--target-level', required=True, help='package path of the new level')
    parser.add_argument('--suffix', default='LHT', help='suffix of the new marking meshes and their folder')
    parser.add_argument('--out', required=True)
    parser.add_argument('--recipes', help='recipes file (default: references/recipes.json)')
    parser.add_argument('--added-signals', help='manifest of the signals the preprocess added (add_missing_signals.py)')
    parser.add_argument('--deletions', help='deletions.json of preconvert_signs.py: sign actors to delete, their '
                                            'signs having moved into --source-xodr')
    parser.add_argument('--boxes', choices=('auto', 'xodr', 'mirror'), default='auto',
                        help='trigger boxes of lights, stops, yields and speed limits: built by the server from '
                             'their signal (xodr), the hand-placed ones mirrored (mirror), or per actor (auto)')
    parser.add_argument('--carla-root', default=os.environ.get('CARLA_UE58_ROOT', ''))
    args = parser.parse_args()
    # LHT_CONVERTER points at another copy of the OpenDRIVE converter, to test a changed one.
    converter = os.environ.get('LHT_CONVERTER')
    sys.path.insert(0, os.path.dirname(converter) if converter else os.path.join(args.carla_root, 'PythonAPI', 'util'))
    import carla
    import convert_xodr_traffic_side as cx
    os.makedirs(args.out, exist_ok=True)
    planner = Planner(args, cx, carla)
    plan = planner.run()
    with open(os.path.join(args.out, 'plan.json'), 'w', encoding='utf-8') as out:
        json.dump(plan, out)
    planner.write_target_xodr(os.path.join(args.out, 'target.xodr'))
    planner.write_report(os.path.join(args.out, 'report.md'))
    with open(os.path.join(args.out, 'markings.json'), 'w', encoding='utf-8') as out:
        json.dump(planner.markings_out, out, indent=1)
    print(f"plan: {len(plan['edits'])} actors to move, {len(plan['delete'])} to delete, "
          f"{len(plan['meshes'])} marking meshes; {len(planner.flags)} flags")
    for flag in planner.flags:
        if flag.startswith('WARNING'):
            print(flag)
    print(f"written {os.path.join(args.out, 'plan.json')}, report.md and target.xodr")


if __name__ == '__main__':
    main()
