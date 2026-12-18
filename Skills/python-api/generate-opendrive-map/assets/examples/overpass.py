# a two-way road crossing over another on a bridge (grade separation).
#   PROFILES  low: 2+2 lanes with shoulders;  bridge: 1+1 lanes with shoulders
#   ROADS     low   : straight east-west at z = 0, continued by low_e (joint)
#             over  : north-south, climbs to 7 m over 140 m, level across the low road, descends; continued by over_n
#   CONNECTIONS joints low.end~low_e.start and over.end~over_n.start (a road linked to nothing at either end
#               is invisible to CARLA's route planner). The two roads cross at different heights: no junction.

L = Layout("overpass")
low = L.road("low", start=(-200, 0, 0), geometry=[line(400)], profile=two_way(2, 3.5, shoulder=2.0))
low_e = L.road("low_e", start=low.end, geometry=[line(100)])
over = L.road("over", start=(0, -200, 90), geometry=[line(400)], profile=two_way(1, 3.5, shoulder=1.5),
              z=[(0, 0), (140, 7.0), (-140, 7.0), ("end", 0)])
over_n = L.road("over_n", start=over.end, geometry=[line(100)])

net = L.compile()
