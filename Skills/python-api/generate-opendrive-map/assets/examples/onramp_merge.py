# motorway on-ramp as primitives + one merge junction.
#   hw_in  : 2 lanes + 2.5 m right shoulder + 1 m left (median) shoulder
#   hw_out : 3 lanes (acceleration lane) that drops back to 2 over 80 m
#   ramp   : 1 lane + shoulders, a curve fitted from its start pose to the merge
#   hw_far : continues out of hw_out's end (inherits its profile) and bends
# The merge junction names three ports. Every movement is within 35°, so the
# compiler carries shoulders through it and lands the ramp on the outermost lane.

L = Layout("onramp_merge")
hw2 = one_way(2, 3.5, shoulder_right=2.5, shoulder_left=1.0)
hw3 = one_way(3, 3.5, shoulder_right=2.5, shoulder_left=1.0)

hw_in = L.road("hw_in", start=(0, 0, 0), geometry=[line(150)], profile=hw2, road_type="motorway")
hw_out = L.road("hw_out", start=(210, 0, 0), geometry=[line(220)],
                profile=[at(0, hw3), at(-60, hw2, 80)], road_type="motorway")
ramp = L.road("ramp", start=(40, -60, 0), end=(150, -14, 5),
              profile=one_way(1, 3.75, shoulder_right=2.0, shoulder_left=1.0))
L.junction("merge", [hw_in.end, hw_out.start, ramp.end])
hw_far = L.road("hw_far", start=hw_out.end, geometry=[turn(300, 20), line(80)], road_type="motorway")

net = L.compile()
