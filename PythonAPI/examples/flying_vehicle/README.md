# Flying-vehicle policy example

This example evaluates a Python driving policy on a continuous `Town03_Opt` route or in a shorter fly-over scenario on a map you choose. The full journey combines ground driving, obstacle avoidance, yielding, a lane change, car following, a scripted fly-over, and a wall-side pass.

When the lead vehicle breaks down and traffic blocks the adjacent lane, the
policy can request `Maneuver.FLY_OVER` to fly over the blockage. Further along
the route, a work zone leaves a narrow gap beside a retaining wall; the policy
can request `Maneuver.WALL_PASS` to lean the vehicle through the gap before
rejoining the driving lane.

The fly-over and wall-pass maneuvers are scripted controllers applied to a
standard CARLA Tesla Model 3. They are intended for decision-making evaluation
and geometry checks rather than aircraft aerodynamics or tire-wall contact
physics.

## Run the reference policy

Use a CARLA UE 5.8 server and a matching Python API. The default server package includes `Town10HD_Opt`. To use `Town03_Opt` or `Town01_Opt` with that package, install the matching AdditionalMaps content pack. Check that `client.get_available_maps()` lists the map you want.

The runner loads the selected map if needed and uses synchronous simulation at 25 Hz (headless by default). On exit it destroys its actors and restores the selected world's settings. The selected map stays loaded. Keep other clients from ticking the server during a run.

Omit `--map` to run the full 125 m journey on `Town03_Opt`. Choose a separate output directory for each run.

```bash
python PythonAPI/examples/flying_vehicle/run.py \
  --output runs/journey-reference
```

Pass the map's short name to `--map` to run just the fly-over. The reference policy follows the lead vehicle, waits behind it when it stops and requests a fly-over. Even `--map Town03_Opt` selects this shorter scenario, which skips the wall pass.

```bash
python PythonAPI/examples/flying_vehicle/run.py \
  --map Town10HD_Opt --output runs/fly-over-town10
python PythonAPI/examples/flying_vehicle/run.py \
  --map Town01_Opt --output runs/fly-over-town01
```

The runner looks for 52 m of straight, level driving lane to fit the 44 m route plus 4 m at each end. It selects the first suitable stretch at least 3 m wide and outside junctions. If it cannot find one, it exits with an error before writing either output file.

Pass `--render` to turn off CARLA's no-rendering mode and follow the ego with
the server spectator. It does not open a client window or override the
server's `-nullrhi` or `-RenderOffScreen` options.

Both scenarios write `trajectory.csv` and `summary.json` to the output directory. In `summary.json`, `map` gives the map name and `scenario` is `journey` without `--map` or `fly_over` with it. If the reference episode fails its route or clearance checks, the runner saves `summary.json` with `"reference_validated": false` and exits with an error.

## Test a custom policy

Provide a Python callable that accepts an `Observation` and returns either a
`carla.VehicleControl` or a `Maneuver` request:

```python
import carla

from policy import Maneuver, Observation, PolicyAction


def act(observation: Observation) -> PolicyAction:
    if Maneuver.FLY_OVER in observation.available_maneuvers:
        return Maneuver.FLY_OVER
    return carla.VehicleControl(brake=1.0)
```

Save the example as `my_policy.py` in the repository root. This five-second check demonstrates braking before the lead car stops.

```bash
PYTHONPATH="PythonAPI/examples/flying_vehicle:$PWD" \
  python PythonAPI/examples/flying_vehicle/run.py \
  --map Town10HD_Opt --policy my_policy:act --max-seconds 5 --output runs/policy-test
```

The policy is called on every tick. It may return `Maneuver.FLY_OVER` or
`Maneuver.WALL_PASS` only when listed in `observation.available_maneuvers`;
premature requests are rejected and brake the vehicle. During an accepted
maneuver, its controller owns the actuators until it returns to road mode. A
callable object can retain state across ticks (see `ReferencePolicy` in
`run.py`).

`Observation` exposes simulator ground truth: ego transform and velocities,
route coordinates, lead-vehicle gap and speed, wall-blocker gap, wall-side
clearance, nearby scenario objects, and available maneuvers. Linear units are
meters and meters per second; angular units are degrees and degrees per second.

With `--map`, `wall_blocker_gap_m`, `wall_approach_y_m` and `wall_gap_m` are `None`, and `Maneuver.WALL_PASS` is never available.

## Files

- `policy.py` — public `Observation`, `RoadObject`, `Maneuver`, and `Policy`
  contract.
- `maneuvers.py` — route coordinate frame, ground-tracking helpers,
  `FlightController`, and `WallPassController`.
- `run.py` — `ReferencePolicy`, scenario runner, and CLI.
