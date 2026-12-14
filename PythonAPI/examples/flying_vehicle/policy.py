# This work is licensed under the terms of the MIT license.
# For a copy, see <https://opensource.org/licenses/MIT>.

"""Public policy contract for the flying-vehicle example."""

from enum import Enum
from typing import Callable, NamedTuple, Optional, Tuple, Union

import carla


class Maneuver(Enum):
    """High-level maneuvers executed by the built-in maneuver controllers."""

    FLY_OVER = 'fly_over'
    WALL_PASS = 'wall_pass'


class RoadObject(NamedTuple):
    """A scenario actor's bounding interval in route coordinates."""

    actor_id: int
    type_id: str
    rear_s_m: float
    front_s_m: float
    left_y_m: float
    right_y_m: float


class Observation(NamedTuple):
    """Ground-truth state sampled just before the next synchronous tick."""

    frame: int
    time_s: float
    dt_s: float
    ego: carla.Transform
    velocity: carla.Vector3D
    angular_velocity: carla.Vector3D
    s_m: float
    y_m: float
    forward_speed_mps: float
    route_yaw_deg: float
    right_lane_y_m: float
    lead_gap_m: float
    lead_speed_mps: float
    wall_blocker_gap_m: Optional[float]
    wall_approach_y_m: Optional[float]
    wall_gap_m: Optional[float]
    available_maneuvers: Tuple[Maneuver, ...]
    active_maneuver: Optional[Maneuver]
    objects: Tuple[RoadObject, ...]


PolicyAction = Union[carla.VehicleControl, Maneuver]
Policy = Callable[[Observation], PolicyAction]
