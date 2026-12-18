# a five-arm junction whose arms are all different.
#   a_main   (0°)   : 2+2 lanes with sidewalks
#   b_oneway (72°)  : one-way INTO the junction, 2 lanes
#   c_bike   (150°) : 1+1 lanes with bike lanes and sidewalks
#   d_curvy  (215°) : 1+1 lanes, curves away from the junction
#   e_out    (290°) : one-way OUT of the junction, 1 lane + shoulder
# Arms start/end at radius 16 m; the junction lists their ports. U-turns are excluded
# automatically and no movement enters a one-way arm the wrong way.

L = Layout("five_way")
C = (0.0, 0.0)
a = L.road("a_main", start=radial(*C, 0, 16), geometry=[line(90)], profile=two_way(2, 3.5, sidewalk=2.0))
b = L.road("b_oneway", start=radial(*C, 72, 100, facing="in"), geometry=[line(84)],
           profile=one_way(2, 3.5, shoulder_right=1.0))
c = L.road("c_bike", start=radial(*C, 150, 16), geometry=[line(80)],
           profile=Profile(left="driving 3.25, biking 1.8, sidewalk 2", right="driving 3.25, biking 1.8, sidewalk 2"))
d = L.road("d_curvy", start=radial(*C, 215, 16), geometry=[line(10), turn(40, -60), line(40)],
           profile=two_way(1, 3.5, shoulder=1.0))
e = L.road("e_out", start=radial(*C, 290, 16), geometry=[line(80)], profile=one_way(1, 3.75, shoulder_right=1.5))

L.junction("star", [a.start, b.end, c.start, d.start, e.start])

net = L.compile()
