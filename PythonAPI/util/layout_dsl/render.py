"""Top-down picture of a compiled layout, drawn with matplotlib."""
# The modules of this package are one compiler split by role, so they read
# each other's private state.
# pylint: disable=protected-access
from __future__ import annotations

import math
import re
from typing import TYPE_CHECKING, Sequence

from .profiles import _TRAFFIC

if TYPE_CHECKING:
    from .compiler import CompiledLayout


def render_to_file(net: "CompiledLayout", path: str, dpi: int = 110, highlight: Sequence[str] = ()) -> str:
    """Draw the compiled map to an image file and return its path."""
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
                          for r in net.croads.values()}
    order = sorted(net.croads.values(), key=lambda r: (round(mean_z[r.name], 1), r.junction is None))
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
    used = net.layout._port_use
    for rs in net.layout.roads.values():
        for p in (rs.start, rs.end):
            x, y, _h = p.pose
            if p.label in used:
                continue
            ax.plot([x], [y], "o", ms=5, mfc="none", mec="#d62728", mew=1.2)
    for j in net.layout.junctions:
        px = [p.pose[0] for p in j["ports"]]
        py = [p.pose[1] for p in j["ports"]]
        ax.text(sum(px) / len(px), sum(py) / len(py), j["name"],
                color="#1f4e8c", fontsize=9, ha="center", weight="bold")
    for d in net.errors:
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
        f"{net.name}: {len(net.errors)} error(s), {len(net.warnings)} warning(s) — red circles are open "
        f"ports; blue lines are junction movements", fontsize=9)
    fig.savefig(path, dpi=dpi, bbox_inches="tight")
    plt.close(fig)
    return path
