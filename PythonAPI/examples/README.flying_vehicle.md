# Flying vehicle policy example

This example runs a Python driving policy through a continuous Town03 route. It
starts with ordinary driving, obstacle avoidance, a lane change and car
following. When the lead vehicle breaks down and traffic blocks the road, the
reference policy flies over it. A later work zone leaves a narrow gap beside a
retaining wall; the policy leans the vehicle through the gap before rejoining
the lane.

The flight and wall-pass maneuvers are scripted controls applied to a standard
CARLA vehicle. They are intended for policy evaluation and geometry checks;
they do not model aircraft aerodynamics or tire forces against a wall.

## Run the reference policy

Use a CARLA UE 5.8 server with `Town03_Opt` and a matching Python API. For a
packaged server, install its matching AdditionalMaps content pack first. Check
that `client.get_available_maps()` includes `Town03_Opt`. The runner uses
synchronous simulation at 25 Hz with rendering disabled, restores the world
settings and removes its actors when it exits. Keep other clients from ticking
the server during a run.

```bash
python PythonAPI/examples/flying_vehicle_journey.py \
  --output runs/journey-reference
```

The reference episode takes about 60 seconds of simulation time and travels
approximately 125 m. It writes `trajectory.csv` and `summary.json` to the
output directory. Simulation time advances with server ticks, independently
of capture or inference speed.

If the reference episode fails its route or clearance checks, the runner saves
the results with `reference_validated: false` and exits with an error.

## Test a policy

Provide a Python callable that accepts an `Observation` and returns either a
`carla.VehicleControl` or a maneuver request. Save a policy module beside the
command's working directory:

```python
import carla

from flying_vehicle_policy import Observation, PolicyAction


def act(observation: Observation) -> PolicyAction:
    return carla.VehicleControl(brake=1.0)
```

Run it with the example directory on `PYTHONPATH`:

```bash
PYTHONPATH="PythonAPI/examples:$PWD" \
  python PythonAPI/examples/flying_vehicle_journey.py \
  --policy my_policy:act --max-seconds 5 --output runs/policy-test
```

The policy is called every tick. It can return `Maneuver.FLY_OVER` or
`Maneuver.WALL_PASS` only when that request appears in
`observation.available_maneuvers`. During an accepted maneuver, its controller
owns the actuators until it returns to road mode. A callable object can retain
state across ticks.

The observation contains the ego transform and velocities, route position,
lead-vehicle gap and speed, wall-blocker gap, wall-side clearance, nearby
scenario objects and available maneuvers. It exposes simulator ground truth,
which is useful for testing decision logic before adding a perception stack.
Distances and linear speeds use meters and meters per second; rotations and
angular velocities use degrees and degrees per second.

## Implementation

- `flying_vehicle_policy.py` defines the observation and policy contract.
- `flying_vehicle_journey.py` builds the route and traffic, runs the selected
  policy and writes episode results.
- `flying_vehicle_traffic.py` handles ordinary driving and the fly-over.
- `flying_vehicle_wall_pass.py` measures the wall passage and controls the
  vehicle lean while it passes the blocker.
- `flying_vehicle.py` contains shared control and geometry helpers.
