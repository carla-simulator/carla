# GNSS satellites

`sensor.other.gnss` with `gnss_model=satellites` is a measurement-level GNSS
receiver: it loses satellites behind buildings, under bridges and in tunnels,
and solves its position from simulated pseudoranges. See the
[GNSS sensor](../../../Docs/ref_sensors.md#gnss-sensor) reference. This folder
has:

* `gnss_receiver.py`: drives a vehicle with that sensor and logs its fixes;
* `data/`: a one-hour multi-GNSS broadcast ephemeris (see
  [Ephemeris data](#ephemeris-data)).

## The satellite receiver

```bash
python gnss_receiver.py --csv fixes.csv --draw-rays
```

It loads the bundled ephemeris into the episode
(`world.load_gnss_ephemeris()`), sets the UTC of the current simulation time
(`world.set_gnss_epoch()`), spawns a vehicle on autopilot (or takes the one
with `--role-name`), mounts the receiver on its roof and prints per tick:

```
frame  12345  FIX    LOS 21  att  3  refl  4  blk 12  used 27  err E   1.35 N  -2.10 m  hdop  0.62
```

`--draw-rays` draws one line per satellite in the simulator, coloured by how
its signal arrives: green line of sight, orange attenuated, purple reflected,
red blocked. `--nlos-model drop` loses blocked satellites instead of looking
for a reflection. `--satellites satellites_example.json` adds hand-placed
satellites, and `--no-nav` keeps only those.

In Python the measurement carries everything:

```python
def on_gnss(measurement):
    if measurement.fix_status == carla.GnssFixStatus.NoFix:
        return  # latitude/longitude/altitude are NaN
    print(measurement.latitude, measurement.longitude, measurement.hdop)
    for sat in measurement.satellites:
        print(sat.id, sat.azimuth, sat.elevation, sat.status, sat.pseudorange, sat.used)
```

### Hand-placed satellites

`--satellites` reads satellites from JSON
([`satellites_example.json`](satellites_example.json)), by azimuth and
elevation or by ECEF position; `--no-nav` uses only those:

```json
{"satellites": [
  {"id": "X01", "azimuth": 90.0, "elevation": 15.0},
  {"id": "G99", "ecef": [-14657587.6, 18534937.6, 11217467.7]}
]}
```

Azimuth and elevation are relative to the map's geo-reference, the
geolocation of `(0, 0, 0)`. The satellite is placed 20,200 km away in that
direction, so 1 km across a map changes the direction by less than 0.01°.
Hand-placed satellites do not move with time, and one with the id of a
broadcast satellite replaces it.

## Tests

The sensor's RINEX reader, satellite positions, reflection geometry and
receiver are tested in LibCarla (`LibCarla/source/test/common/test_gnss.cpp`,
`libcarla_test_server --gtest_filter='gnss.*'`). The satellite positions it
expects, computed by RTKLIB, were checked against an independent
implementation of the broadcast orbits, itself within 5 mm of `gnss_lib_py`
1.0.3 for GPS. The smoke test `PythonAPI/test/smoke/test_gnss_satellites.py`
runs the sensor in a server.

## Ephemeris data

`data/BRDC00WRD_S_20260901200_01H_MN.rnx` is a one-hour, multi-GNSS broadcast
ephemeris from 2026-03-31, with epochs from 11:40 to 14:00. It is merged by BKG from the
IGS real-time streams (`BCEP00BKG0`). IGS data is distributed under CC BY 4.0.
`gnss_receiver.py` uses 12:30 UTC by default.

For another date, download a daily merged file such as
`BRDC00WRD_R_<yyyy><ddd>0000_01D_MN.rnx` from an IGS data centre (CDDIS, BKG
or IGN) and pass it with `--nav`. CDDIS requires a free Earthdata login.

## Limitations

* GLONASS and SBAS records are skipped, because they broadcast state vectors
  that need numerical integration.
* The position solution is RTKLIB's `pntpos`. In the version used, its
  chi-square test only warns, and fault exclusion runs only when the
  geometry check fails, so reflected signals stay in the fix and bias it
  (as in most receivers). Attenuated signals get more noise but are not
  down-weighted.
* One reflection at most, specular, on a surface found by probing around the
  antenna; diffraction at building edges, multi-bounce paths, multipath
  mixed with a line-of-sight signal, and C/N0 are not modelled. Code noise is
  white; the orbit/clock, ionosphere and troposphere residuals drift.
* The map ends at its edges, so satellites low over the edge of a town see
  open sky. Use an elevation mask.
* The satellites belong to the episode: loading a map clears them. In
  Multi-GPU mode, a GNSS sensor routed to a secondary server does not receive
  them yet.
