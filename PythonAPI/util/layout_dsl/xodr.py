"""OpenDRIVE 1.6 writer for a compiled layout."""
from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING
from xml.dom import minidom
import xml.etree.ElementTree as ET

from .profiles import _TRAFFIC
from .roads import CLane, CRoad, _cubic

if TYPE_CHECKING:
    from .compiler import CompiledLayout


def to_xodr(net: "CompiledLayout") -> str:
    """The compiled map as OpenDRIVE 1.6 text."""
    roads = list(net.croads.values())
    for i, r in enumerate(roads):
        r.xid = i + 1
    jids = {j["name"]: 1000 + i for i, j in enumerate(net.layout.junctions)}
    xs, ys = [], []
    for r in roads:
        for s in r.ref.samples(10.0):
            x, y = r.ref.point(s, 0)
            xs.append(x)
            ys.append(y)
    root = ET.Element("OpenDRIVE")
    hdr = ET.SubElement(root, "header", revMajor="1", revMinor="6", name=net.name, version="1.00",
                        date=datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%S"),
                        north=f"{max(ys):.4f}", south=f"{min(ys):.4f}",
                        east=f"{max(xs):.4f}", west=f"{min(xs):.4f}",
                        vendor="layout_dsl")
    ET.SubElement(hdr, "geoReference").text = (
        "+proj=tmerc +lat_0=0 +lon_0=0 +k=1 +x_0=0 +y_0=0 +datum=WGS84 +units=m +no_defs")
    for r in roads:
        root.append(_road_xml(net, r, jids))
    for j in net.layout.junctions:
        je = ET.SubElement(root, "junction", id=str(jids[j["name"]]), name=j["name"], type="default")
        for ci, (inc, con, contact, links, _w) in enumerate(net.jconn[j["name"]]):
            ce = ET.SubElement(je, "connection", id=str(ci), incomingRoad=str(net.croads[inc].xid),
                               connectingRoad=str(net.croads[con].xid), contactPoint=contact)
            for fl, tl in links:
                ET.SubElement(ce, "laneLink", **{"from": str(fl), "to": str(tl)})
    raw = ET.tostring(root, encoding="unicode")
    text = minidom.parseString(raw).toprettyxml(indent="  ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + "\n".join(text.splitlines()[1:])


def _road_xml(net: "CompiledLayout", r: CRoad, jids) -> ET.Element:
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
            ET.SubElement(lk, tag, elementType="road", elementId=str(net.croads[ln[1]].xid), contactPoint=ln[2])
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
                _lane_xml(le, r, k, nsec, l, sec.left)
        ce = ET.SubElement(ls, "center")
        c0 = ET.SubElement(ce, "lane", id="0", type="none", level="false")
        if r.junction is None:
            ET.SubElement(c0, "roadMark", sOffset="0", type="solid",
                          color="yellow" if both else "white", width="0.12", laneChange="none")
        if sec.right:
            rl = ET.SubElement(ls, "right")
            for l in sec.right:
                _lane_xml(rl, r, k, nsec, l, sec.right)
    ET.SubElement(re_, "objects")
    ET.SubElement(re_, "signals")
    return re_

def _lane_xml(parent, r: CRoad, k, nsec, l: CLane, side):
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
