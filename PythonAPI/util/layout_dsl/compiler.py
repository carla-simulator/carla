"""CompiledLayout: builds joints, junction roads and the lane graph, and checks the map."""
# The modules of this package are one compiler split by role, so they read
# each other's private state.
# pylint: disable=protected-access
from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Sequence, Tuple

from .diagnostics import Diagnostics
from .geometry import RefLine, _deg, _fit, _wrap
from .profiles import LaneDef, _TRAFFIC
from .render import render_to_file
from .roads import (
    CLane,
    CRoad,
    CSection,
    GRADE_ERROR,
    MIN_CLEARANCE,
    PortLane,
    _cubic,
    _ev,
    _fallback_neighbour,
    _match,
    _port_z,
    _union,
)
from .xodr import to_xodr

if TYPE_CHECKING:
    from .layout import Layout


class CompiledLayout:
    def __init__(self, layout: "Layout"):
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
        zs = [_port_z(p) for p in ports]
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
        cr = self._new_jroad(jname, rname, start, end, [sec], _port_z(pp), _port_z(qp))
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
                             _port_z(pp), _port_z(qp))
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

    # ── OpenDRIVE and rendering ──────────────────────────────────────────
    def to_xodr(self) -> str:
        """The map as OpenDRIVE 1.6 text."""
        return to_xodr(self)

    def export_xodr(self, path: str) -> str:
        """Write the map to an OpenDRIVE file and return its text."""
        text = self.to_xodr()
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return text

    def render_to_file(self, path: str, dpi: int = 110, highlight: Sequence[str] = ()) -> str:
        """Draw the map to an image file (needs matplotlib) and return its path."""
        return render_to_file(self, path, dpi=dpi, highlight=highlight)
