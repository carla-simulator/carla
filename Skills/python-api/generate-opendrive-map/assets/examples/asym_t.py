# a T-junction built from three independent primitives.
#   west  : straight 2+2 lanes, 3.5 m, sidewalks on both sides
#   east  : curvy beginning (spiral-arc-spiral), 2+2 lanes of 3.25 m with shoulders,
#           tapering to 1+1 lanes near its far end
#   stem  : leaves the junction at -63 deg, asymmetric (1+1 lanes of 3.0 m, shoulder
#           on its right side only)
# The junction only names the three ports; the compiler builds the through road and
# the turning connectors and reports any continuity problem by name.

L = Layout("asym_t")
west_p = two_way(2, 3.5, sidewalk=2.0)
east_p = Profile(left="driving 3.25 x2, shoulder 1.5", right="driving 3.25 x2, shoulder 1.5")
east_narrow = Profile(left="driving 3.25, shoulder 1.5", right="driving 3.25, shoulder 1.5")
stem_p = Profile(left="driving 3.0", right="driving 3.0, shoulder 1.5")

west = L.road("west", start=(-120, 0, 0), geometry=[line(108)], profile=west_p)
east = L.road("east", start=(12, 0, 0),
              geometry=[spiral(20, None, 60), arc(30, 60), spiral(20, 60, None), line(60)],
              profile=[at(0, east_p), at(-40, east_narrow, 30)])
stem = L.road("stem", start=radial(0, 0, -63, 14, facing="out"), geometry=[line(80)], profile=stem_p)

L.junction("J", [west.end, east.start, stem.start])

net = L.compile()
