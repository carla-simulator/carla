# layout_dsl reference

Everything below is already imported in a program run by `scripts/compile_layout.py`. Do not import `layout_dsl` yourself; other standard modules such as `math` can be imported as usual.

Frame: x east, y north, lengths in metres, headings in degrees counter-clockwise from +x (0 = east, 90 = north).

## Cross-sections

```python
Profile(left="...", right="...", offset=0.0)
two_way(lanes=1, width=3.5, lanes_left=None, shoulder=0, sidewalk=0, median=0)
one_way(lanes=1, width=3.5, shoulder_right=0, shoulder_left=0, sidewalk_right=0, sidewalk_left=0)
at(s, profile, taper=0)
```

- `Profile` lists lanes from the centre line **outward**: `"driving 3.5 x2, shoulder 2.5 @tag"`. Right lanes carry traffic along the road, left lanes against it (right-hand traffic).
- Lane types: `driving shoulder sidewalk biking parking median border restricted bidirectional`.
- `offset` shifts the whole cross-section left of the reference line, in metres.
- `one_way`: the reference line is the carriageway's **left** edge.
- `at(s, profile, taper)` changes the profile along a road: `profile` holds from `s` on, reached over `taper` metres before `s`. A negative `s` counts from the road end. Lanes pair by type, inner lanes first, or by `@tag`. An unpaired lane widens from 0 or narrows to 0 over the taper.

## Geometry pieces

```python
line(length)
arc(length, radius)
turn(radius, angle_deg)
spiral(length, start_radius, end_radius)
pose(x, y, heading)
offset_pose(pose_or_port, ahead=0, left=0, turn_deg=0)
radial(cx, cy, bearing_deg, distance, facing="out")
```

- A radius above 0 bends left, below 0 bends right. `None` means straight, so `spiral(20, None, 60)` eases into a 60 m curve.
- `radial` gives a pose on a circle round `(cx, cy)`. `facing="out"` heads away from the centre, for a road **starting** at a junction. `facing="in"` heads toward the centre, for a road **ending** at a junction.

## Layout

```python
L = Layout("name")
r = L.road(name, start, geometry=None, end=None, profile=None,
           road_type="town", speed=None, z=None, join=True)
L.join(port_a, port_b, lanes=None)
L.junction(name, ports, through="auto", movements="auto", forbid=(),
           turn_lanes=1, carry_edges="auto", allow_uturns=False)
net = L.compile()        # always end the program with this
```

### `L.road`

- `start`: a pose or a port. Starting at a port continues out of it, joins it and inherits its cross-section.
- `geometry`: a list of pieces. Without `geometry`, give `end=` (a pose or a port): a smooth curve is fitted and, for a port, joined. The heading of an `end` pose is the **arriving** heading.
- `road_type`: `town`, `rural` or `motorway`. It sets the speed limit unless `speed` is given.
- `z`: elevation in metres. A number, `(z_start, z_end)`, or knots `[(s, z), ...]`, where a negative `s` counts from the end and `"end"` is the road end. Height eases between knots and is **level at every knot**: `z=[(0, 0), (70, 6), (-70, 6), ("end", 0)]` is a flat-topped bridge. The default is the height of the port the road starts at or runs into, so chained roads stay level with each other.
- `r.start` and `r.end` are ports. `port.pose` is `(x, y, heading pointing out of the road)`. A port also has `port.profile` and `port.lanes()`.

### `L.join`

A 1:1 continuation. The positions must coincide within 5 cm, the headings must continue straight, and every lane must meet a lane of the same type at the same lateral place. Otherwise an error names the lane. `lanes={a_lane_id: b_lane_id}` forces a pairing.

### `L.junction`

Two or more ports that meet. The compiler builds every connecting road:

- `through`: a two-way road for each mutually opposite port pair (`"auto"`), carrying all lanes.
- One connecting road per remaining movement `(from_port, to_port)`. Left turns use the innermost lanes and right turns the outermost. Near-straight merges and diverges land on the side they come from.
- `movements`: `"auto"` is every movement except U-turns and those in `forbid`. Or list them: `[(from_port, to_port), (from_port, to_port, n_lanes)]`.
- `carry_edges`: shoulders and sidewalks continue through the junction. `"auto"` does so only when no movement turns more than 35°, which is the case for merges and diverges.

### The compiled map

```python
net.report()     net.errors     net.warnings
net.describe(name)                      # ports, lanes and geometry of a road or junction
net.route(road, lane, road2, lane2)     # road names along a route, or None
net.lane_point(road, s_frac, lane)      # (x, y, heading) on a lane
net.export_xodr(path)     net.render_to_file(path)
```

Lane ids: right lanes are -1, -2, ... from the inside out, and left lanes are 1, 2, ...

## Modelling rules

1. **Decompose first.** Write a comment block at the top of the program:
    - `PROFILES`: every distinct cross-section.
    - `ROADS`: each road, where it starts, its geometry, its profile at each end and where it changes.
    - `CONNECTIONS`: each joint (`port~port`) and each junction (its ports, restricted movements, one-way arms).
2. **A port meets at most one joint or junction.** Unconnected ports are map edges.
3. **Junction arms.** Put the arm ports on a circle round the junction centre with `radial()`. The radius must clear the arms' half-widths so the arms do not overlap: roughly the widest arm width plus 4 m, and 10 to 25 m is typical. Arms at shallow angles to each other need a larger radius.
4. **A joint needs identical cross-sections at both ports.** Change profiles inside a road with `at(...)`, or start the next road at the port so that it inherits the profile.
5. **One-way roads.** The lanes point in the road direction, so a one-way road ending at a junction is inbound and one starting there is outbound.
6. **Ramps.** A merge or diverge is a junction of three ports: mainline in, mainline out, ramp. Give the downstream mainline an extra lane as the acceleration lane and drop it later with `at(-s, profile, taper)`.
7. **Read every error and warning.** Fix the geometry or the profiles instead of forcing lanes.
8. **Heights.** Roads that cross without a junction must be at least 4.5 m apart vertically where they overlap. The peak grade of an eased climb is 1.5 × rise ÷ run: keep it at or below 8% (warning above, error above 15%), so a 6.5 m rise needs about 125 m. Junctions are level: every port of a junction must be at the same height, so a ramp climbs on its own road before the junction. The picture draws higher roads on top with a bold outline and labels them `z start→end (max)`.

## Examples

Five complete programs are in [`assets/examples/`](../assets/examples):

| File | Shows |
|---|---|
| `asym_t.py` | A T-junction of three different roads, one with a curve and a lane drop, one leaving at 63° |
| `5way_mixed.py` | A five-arm junction that mixes two-way roads, a one-way road and a bike lane |
| `onramp_merge.py` | A motorway on-ramp with an acceleration lane that tapers away |
| `asym_corridor.py` | One road whose cross-section changes several times, built from joined pieces |
| `overpass.py` | A road that climbs over another on a bridge, with no junction |
