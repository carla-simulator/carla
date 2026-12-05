# Flying-vehicle policy example

This example evaluates a Python driving policy on a continuous `Town03_Opt`
route that combines ground driving, obstacle avoidance, yielding, a lane change,
car following, a scripted fly-over, and a wall-side pass.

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

Use a CARLA UE 5.8 server with `Town03_Opt` and a matching Python API. For a
packaged server, install its matching AdditionalMaps content pack first and
confirm that `client.get_available_maps()` includes `Town03_Opt`.

The runner uses synchronous simulation at 25 Hz (headless by default), restores
the world settings, and destroys its actors on exit. Keep other clients from
ticking the server during a run.

```bash
python PythonAPI/examples/flying_vehicle/run.py \
  --output runs/journey-reference
```

Pass `--render` to turn off CARLA's no-rendering mode and follow the ego with
the server spectator. It does not open a client window or override the
server's `-nullrhi` or `-RenderOffScreen` options.

The reference episode takes about 60 seconds of simulation time, travels
approximately 125 m, and writes `trajectory.csv` and `summary.json` to the
output directory. If the reference episode fails its route or clearance checks,
the runner saves `summary.json` with `"reference_validated": false` and exits
with an error.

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

Run it with the example directory and your policy module on `PYTHONPATH`:

```bash
PYTHONPATH="PythonAPI/examples/flying_vehicle:$PWD" \
  python PythonAPI/examples/flying_vehicle/run.py \
  --policy my_policy:act --max-seconds 5 --output runs/policy-test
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

## Files

- `policy.py` — public `Observation`, `RoadObject`, `Maneuver`, and `Policy`
  contract.
- `maneuvers.py` — route coordinate frame, ground-tracking helpers,
  `FlightController`, and `WallPassController`.
- `run.py` — `ReferencePolicy`, `Town03_Opt` scenario runner, and CLI.
