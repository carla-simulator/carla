# a corridor of joints (1:1 continuations) with asymmetric cross-sections.
#   r1 : 2 lanes eastbound / 1 lane westbound; eastbound side has a shoulder, the
#        westbound side a sidewalk; the eastbound side gains a parking lane midway
#   r2 : continues out of r1 (inherits its end profile), bends left with a clothoid
#        entry, and loses the parking lane and one eastbound lane over a taper
#   r3 : fitted curve from r2's end into an explicitly placed final road r4, whose
#        start profile must match what arrives (checked at the joint)

L = Layout("asym_corridor")
p1 = Profile(left="driving 3.5, sidewalk 2.5", right="driving 3.5 x2, shoulder 1.5")
p1b = Profile(left="driving 3.5, sidewalk 2.5", right="driving 3.5 x2, parking 2.5, shoulder 1.5")
p2 = Profile(left="driving 3.5, sidewalk 2.5", right="driving 3.5, shoulder 1.5")

r1 = L.road("r1", start=(0, 0, 0), geometry=[line(120)], profile=[at(0, p1), at(70, p1b, 25)])
r2 = L.road("r2", start=r1.end, geometry=[line(20), spiral(25, None, 70), arc(40, 70), spiral(25, 70, None), line(30)],
            profile=[at(0, p1b), at(-30, p2, 50)])
r4 = L.road("r4", start=(230, 190, 90), geometry=[line(80)], profile=p2)
r3 = L.road("r3", start=r2.end, end=r4.start)

net = L.compile()
