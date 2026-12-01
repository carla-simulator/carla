# GNSS satellites

`sensor.other.gnss` with `gnss_model=satellites` is a measurement-level GNSS
receiver: it loses satellites behind buildings, under bridges and in tunnels,
and solves its position from simulated pseudoranges. See the
[GNSS sensor](../../../Docs/ref_sensors.md#gnss-sensor) reference. This folder
has:

* `gnss_receiver.py`: drives a vehicle with that sensor and logs its fixes;
* `gnss_skyplot.py` and `gnss_orbit.py`: a client-side sky plot tool (the
  prototype the sensor came from), which computes the satellite positions in
  Python, casts one `World.cast_ray` per satellite and draws a polar sky plot;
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

## The sky plot tool

`gnss_skyplot.py` works out which satellites the scene would hide, entirely
from the Python client, and plots them. Unlike the sensor, it traces
`World.cast_ray`, which uses simple collision.

1. **Satellite positions.** These come from one or more sources, which can be
   combined (see [Satellite sources](#satellite-sources)):
   * a **RINEX 3/4 navigation file**, loaded in one go. `gnss_orbit.py`
     computes ECEF positions for GPS, Galileo, QZSS and BeiDou (BeiDou GEO
     included) as they move along their broadcast orbits;
   * **satellites placed directly**, by ECEF position or by azimuth and
     elevation, for deterministic test cases ("one satellite low in the east,
     behind that building") and what-if constellations.
2. **Where the antenna is on Earth.** The map's OpenDRIVE geo-reference gives
   the antenna's latitude, longitude and height through
   `Map.transform_to_geolocation`. The local east/north axes are measured
   numerically from that projection, so any projection and its grid
   convergence are handled.
3. **Occlusion.** For each satellite, one `World.cast_ray` runs from the
   antenna towards the satellite. The labels of the hits classify it:

   | Status | What the ray hit |
   |---|---|
   | `LOS` | nothing, or only the sky dome or road decals |
   | `ATTENUATED` | only vegetation, poles, signs or traffic lights |
   | `BLOCKED` | a building, wall, terrain, bridge or another vehicle (NLOS) |

   Vehicle hits within `--self-clearance` (3 m) of the antenna are taken to be
   the vehicle carrying it.

### Run

```bash
pip install numpy matplotlib
```

Put the antenna on the vehicle with `role_name=hero` and draw the rays in the
simulator:

```bash
python gnss_skyplot.py --role-name hero --draw-rays --output sky.png --json sky.json
```

Follow the vehicle, with GNSS time advancing with the simulation clock:

```bash
python gnss_skyplot.py --role-name hero --watch --period 1.0 --draw-rays
```

Use a fixed map location and a chosen UTC time:

```bash
python gnss_skyplot.py --location 10,-20,2 --time 2026-03-31T13:30:00Z
```

Run the orbit part only, with no server and no occlusion:

```bash
python gnss_skyplot.py --offline 35.681,139.767,40 --output tokyo.png
```

`--watch` follows the server clock with `wait_for_tick`. In synchronous mode,
another client has to tick the world.

### Satellite sources

From Python, both sources have the same interface. `visible_satellites` takes
one source or a list. When two sources hold the same id, the later one wins, so
a hand-placed `G24` replaces the broadcast one:

```python
import gnss_orbit

nav = gnss_orbit.NavData.from_files('data/BRDC00WRD_S_20260901200_01H_MN.rnx')

custom = gnss_orbit.SatelliteSet()
reference = (35.681, 139.767, 40.0)            # lat, lon, height
custom.set_azimuth_elevation('X01', azimuth=90.0, elevation=15.0, reference=reference)
custom.set_ecef('X02', [-14657587.6, 18534937.6, 11217467.7])

utc = gnss_orbit.parse_utc('2026-03-31T14:00:00Z')
for sat in gnss_orbit.visible_satellites([nav, custom], reference, utc, elevation_mask=5.0):
    print(sat.sat, round(sat.azimuth, 1), round(sat.elevation, 1))
```

From the command line, `--satellites` reads the same thing from JSON
([`satellites_example.json`](satellites_example.json)). Add `--no-nav` to use
only those satellites:

```json
{"satellites": [
  {"id": "X01", "azimuth": 90.0, "elevation": 15.0},
  {"id": "G99", "ecef": [-14657587.6, 18534937.6, 11217467.7]}
]}
```

With a server, azimuth and elevation are relative to the map's geo-reference,
the geolocation of `(0, 0, 0)`. With `--offline`, they are relative to the
given position. The satellite is placed 20,200 km away in that direction, so 1
km across a map changes the direction by less than 0.01°. Directly placed
satellites do not move with time.

## Tests

The sensor's RINEX reader, satellite positions, reflection geometry and
receiver are tested in LibCarla (`LibCarla/source/test/common/test_gnss.cpp`,
`libcarla_test_server --gtest_filter='gnss.*'`). Its satellite positions,
computed by RTKLIB, match `gnss_orbit.py` to a centimetre.

The sky plot tool's tests need no CARLA server. The occlusion test replaces
`carla` with a fake world that holds one box-shaped building:

```bash
python -m unittest discover -s PythonAPI/examples/gnss -p 'test_*.py'
```

The satellite positions were checked against `gnss_lib_py` 1.0.3
(`find_sv_states`) on the same records. GPS agrees to 5 mm and QZSS to 8 cm.
Galileo drifts about 1 m per hour, which is exactly what `gnss_lib_py` using
the GPS value of GM for Galileo produces. BeiDou GEO satellites, which
`gnss_lib_py` does not model, land on their nominal orbital slots.

## Ephemeris data

`data/BRDC00WRD_S_20260901200_01H_MN.rnx` is a one-hour, multi-GNSS broadcast
ephemeris from 2026-03-31, with epochs from 11:40 to 14:00. It is merged by BKG from the
IGS real-time streams (`BCEP00BKG0`). IGS data is distributed under CC BY 4.0.
With no `--time`, the sky plot is computed at the last epoch in the file;
`gnss_receiver.py` uses 12:30 UTC by default.

For another date, download a daily merged file such as
`BRDC00WRD_R_<yyyy><ddd>0000_01D_MN.rnx` from an IGS data centre (CDDIS, BKG
or IGN) and pass it with `--nav`. CDDIS requires a free Earthdata login.

## Limitations

Of the sensor:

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

Of the sky plot tool:

* Directly placed satellites are static. Moving them means setting them
  again, which a script can do every tick.
* Occlusion uses the scene's **simple collision**, which `cast_ray` traces
  against. Building collision in the shipped towns is often a coarse hull.
* One `cast_ray` RPC per satellite per update, about 40.
