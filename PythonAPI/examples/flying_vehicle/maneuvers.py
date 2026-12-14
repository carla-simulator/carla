# This work is licensed under the terms of the MIT license.
# For a copy, see <https://opensource.org/licenses/MIT>.

"""Route coordinates, ground tracking, fly-over, and wall-pass controllers."""

import math

import carla


DT = 0.04
WAIT_S = 2.0
TOWN = 'Town03_Opt'
# Select the same road even if the map's spawn-point ordering changes.
ROUTE_ANCHOR = carla.Location(x=176.07, y=-2.40, z=0.28)
EGO_MODEL = 'vehicle.tesla.model3'
CAR_MODEL = 'vehicle.lincoln.mkz'

GAP_M = 1.91
WHEEL_HALF_WIDTH = 0.12
# Convert N m to the cm/deg units expected by Unreal's ApplyTorque RPC.
TORQUE_RPC_PER_NM = 10000.0 * 180.0 / math.pi

WALL_LABEL = carla.CityObjectLabel.Walls
PAVED_LABELS = (carla.CityObjectLabel.Roads, carla.CityObjectLabel.Sidewalks)
# Exterior cross-section in car coordinates (including mirrors), excluding
# the empty corners of the rectangular bounding box.
EGO_BODY_PROFILE = tuple(
    (sign * y, z) for sign in (-1, 1) for y, z in (
        (0.86, 0.17), (0.91, 0.28), (0.94, 0.66), (1.06, 0.83), (0.75, 1.20), (0.59, 1.46),
    )
)


class WallContactError(RuntimeError):
    """Raised when the vehicle body or wheels lose wall-passage clearance."""


def limit(value, low, high):
    """Clamp a value to an inclusive range."""
    return min(high, max(low, value))


def lerp(start, end, fraction):
    """Linearly interpolate between two values."""
    return start + (end - start) * fraction


def smoothstep(fraction):
    """Return a smooth C1 interpolation fraction in [0, 1]."""
    x = limit(fraction, 0.0, 1.0)
    return x * x * (3.0 - 2.0 * x)


def dot(vec_a, vec_b):
    """Return the dot product of two CARLA vectors."""
    return vec_a.x * vec_b.x + vec_a.y * vec_b.y + vec_a.z * vec_b.z


def wrapped_degrees(angle):
    """Wrap an angle in degrees to [-180, 180)."""
    return (angle + 180.0) % 360.0 - 180.0


def ground_control(route_yaw_deg, pose, lateral_error, speed, target_speed):
    """Return gentle lane-keeping VehicleControl for steady following."""
    if target_speed == 0.0 and speed < 0.27:
        return carla.VehicleControl(brake=0.75, hand_brake=True)
    speed_error = target_speed - speed
    yaw_error = wrapped_degrees(pose.rotation.yaw - route_yaw_deg)
    steer = limit(-0.18 * lateral_error - 0.025 * yaw_error, -0.25, 0.25)
    return carla.VehicleControl(
        throttle=limit(0.24 * speed_error, 0.0, 0.58),
        steer=steer,
        brake=limit(-0.32 * speed_error, 0.0, 0.80),
    )


def steer_control(route_yaw_deg, pose, lateral_error, speed, target_speed):
    """Return stronger lateral-tracking VehicleControl for lane changes."""
    drive = ground_control(route_yaw_deg, pose, lateral_error, speed, target_speed)
    if not drive.hand_brake:
        yaw_error = wrapped_degrees(pose.rotation.yaw - route_yaw_deg)
        drive.steer = limit(-0.50 * lateral_error - 0.025 * yaw_error, -0.5, 0.5)
    return drive


class Road:
    """Local coordinates along and across a straight road."""

    def __init__(self, origin, rotation):
        self.origin = origin
        self.rotation = rotation
        self.forward = rotation.get_forward_vector()
        self.right = rotation.get_right_vector()

    @classmethod
    def from_world(cls, world, start_offset=0.0):
        """Locate the Town03 route spawn and build a Road frame."""
        spawn = min(world.get_map().get_spawn_points(),
                    key=lambda p: p.location.distance(ROUTE_ANCHOR), default=None)
        if spawn is None or spawn.location.distance(ROUTE_ANCHOR) > 1.0:
            raise RuntimeError('The Town03 route spawn is unavailable')
        road = cls(spawn.location, carla.Rotation(yaw=spawn.rotation.yaw))
        return road.shifted(s=start_offset) if start_offset else road

    @classmethod
    def find_straight_lane(cls, road_map, length):
        """Find a level driving lane with room for the car at both ends."""
        margin = 4
        waypoints = sorted(road_map.generate_waypoints(5.0), key=lambda w: (w.road_id, w.lane_id, w.s))
        for start in waypoints:
            if start.is_junction or start.lane_width < 3.0:
                continue
            pose = start.transform
            road = cls(pose.location, carla.Rotation(yaw=pose.rotation.yaw))
            # The controller tracks a horizontal line, including during landing.
            for distance in range(2, length + 2 * margin + 1, 2):
                choices = start.next(distance)
                if len(choices) != 1:
                    break
                point = choices[0]
                if (point.is_junction or point.lane_type != carla.LaneType.Driving or point.lane_width < 3.0
                        or point.transform.location.distance(road.place(distance)) > 0.10):
                    break
            else:
                return cls(road.place(margin, z=0.3), road.rotation)
        raise RuntimeError(f'No straight, level {length + 2 * margin} m driving lane found on {road_map.name}')

    def shifted(self, s=0.0, y=0.0):
        """Return a parallel Road frame with a shifted origin."""
        return Road(self.place(s, y), self.rotation)

    def place(self, s, y=0.0, z=0.0):
        """Convert route coordinates (s, y, z) to a CARLA world Location."""
        loc = self.origin + self.forward * s + self.right * y + carla.Vector3D(z=z)
        return carla.Location(loc.x, loc.y, loc.z)

    def project(self, location):
        """Project a world Location onto the route's forward and right axes."""
        offset = location - self.origin
        return dot(offset, self.forward), dot(offset, self.right)

    def box(self, actor):
        """Return an actor's route-aligned bounding interval and roof height."""
        vertices = actor.bounding_box.get_world_vertices(actor.get_transform())
        longitudinal, lateral = zip(*(self.project(v) for v in vertices))
        return (min(longitudinal), max(longitudinal),
                min(lateral), max(lateral), max(v.z for v in vertices))


class FlightController:
    """Force-and-torque controller for the scripted fly-over maneuver."""

    def __init__(self, road, ego, base_z, mass):
        self.road = road
        self.ego = ego
        self.base_z = base_z
        self.mass = mass
        self.phase = 'IDLE'
        self._targets = (0.0, 0.0, 0.0, base_z)
        self.stop_wait_s = None

    def begin(self, start_s, target_s, roof_z, wait_s):
        """Start the fly-over from the current station to ``target_s``."""
        # Preserve the settled ride height even when the road rises slightly.
        road_map = self.ego.get_world().get_map()
        origin = road_map.get_waypoint(self.road.origin)
        landing = road_map.get_waypoint(self.road.place(target_s))
        landing_z = self.base_z + landing.transform.location.z - origin.transform.location.z
        self.stop_wait_s = wait_s
        self._targets = (start_s, target_s, max(2.30, roof_z - self.base_z + 0.9), landing_z)
        self.phase = 'LIFT'

    def _flight_force(self, pose, velocity, height):
        """Compute world-frame thrust vector for the active flight phase."""
        s, y = self.road.project(pose.location)
        dx = (self._targets[0] if self.phase == 'LIFT' else self._targets[1]) - s
        desired_x = math.copysign(min(7.0, 1.65 * abs(dx), math.sqrt(6.2 * abs(dx))), dx)
        landing = self.phase == 'LAND'
        desired_z = limit(2.15 * ((-0.20 if landing else self._targets[2]) - height),
                          -0.9 if landing else -2.25, 3.1)
        ax = limit(3.3 * (desired_x - dot(velocity, self.road.forward)), -5.0, 5.0)
        ay = limit(-4.0 * y - 3.2 * dot(velocity, self.road.right), -3.5, 3.5)
        az = limit(9.81 + 5.0 * (desired_z - velocity.z), 0.0, 27.0)
        if landing and height < 0.17:
            az = min(az, 4.0)
        return (self.road.forward * ax + self.road.right * ay + carla.Vector3D(z=az)) * self.mass

    def _flight_torque(self, pose, angular):
        """Compute world-frame stabilizing torque in N m."""
        yaw = wrapped_degrees(pose.rotation.yaw - self.road.rotation.yaw)
        roll_t = limit(870.0 * pose.rotation.roll - 155.0 * dot(angular, self.road.forward), -5500.0, 5500.0)
        pitch_t = limit(870.0 * pose.rotation.pitch - 155.0 * dot(angular, self.road.right), -5500.0, 5500.0)
        yaw_t = limit(-870.0 * yaw - 155.0 * angular.z, -5500.0, 5500.0)
        return self.road.forward * roll_t + self.road.right * pitch_t + carla.Vector3D(z=yaw_t)

    def step(self, pose, velocity, angular):
        """Advance one flight tick and return simulator commands and phase."""
        _, target_s, cruise_height, landing_z = self._targets
        s, y = self.road.project(pose.location)
        speed = dot(velocity, self.road.forward)
        height = pose.location.z - self.base_z

        if self.phase == 'LIFT' and height > cruise_height - 0.13 and abs(velocity.z) < 0.45:
            self.phase = 'FLY_OVER'
        if self.phase == 'FLY_OVER' and abs(s - target_s) < 0.28 and abs(speed) < 0.38:
            self.phase = 'LAND'
        if self.phase == 'LAND':
            height = pose.location.z - landing_z
            if height < 0.075 and abs(velocity.z) < 0.38:
                self.phase = 'DONE'
                drive = ground_control(self.road.rotation.yaw, pose, y, speed, 3.0)
                return [carla.command.ApplyVehicleControl(self.ego.id, drive)], self.phase

        force = self._flight_force(pose, velocity, height)
        torque = self._flight_torque(pose, angular)
        commands = [carla.command.ApplyVehicleControl(self.ego.id, carla.VehicleControl())]
        if force.length() > 0.0:
            commands.extend([
                carla.command.ApplyForce(self.ego.id, force),
                carla.command.ApplyTorque(self.ego.id, torque * TORQUE_RPC_PER_NM),
            ])
        return commands, self.phase


class WallPassController:  # pylint: disable=too-many-instance-attributes
    """Geometry-controlled lean controller for passing a narrow wall gap."""

    def __init__(self, world, road):
        self.world = world
        self.road = road
        self.wall_y = lambda s: 0.0
        self.edge_z = self.road_z = self.lane_y = 0.0
        self.ego = None
        self.blocker = None
        self.gap = 0.0
        self.angle = 0
        self.phase = 'IDLE'
        self.contact_samples = []
        self._fit = {}
        self._lean = {}

    def _hit_wall(self, s, z):
        start = self.road.place(s, 6.0, z - self.road.origin.z)
        end = self.road.place(s, 10.46, z - self.road.origin.z)
        hit = next((h for h in self.world.cast_ray(start, end) if h.label == WALL_LABEL), None)
        if hit is None:
            raise RuntimeError(f'Missing Town03 wall at s={s:.2f}, z={z:.2f}')
        return self.road.project(hit.location)[1]

    def _pavement_z(self, s, y):
        hit = next((h for h in self.world.cast_ray(self.road.place(s, y, 2.0), self.road.place(s, y, -1.0))
                    if h.label in PAVED_LABELS), None)
        if hit is None:
            raise RuntimeError('Missing paved surface')
        return hit.location.z

    def measure_corridor(self, blocker_s, start_s, end_s):
        """Measure the slightly skewed Town03 wall and pavement elevations."""
        wall0, wall1 = self._hit_wall(start_s, 1.45), self._hit_wall(end_s, 1.45)
        self.wall_y = lambda s: lerp(wall0, wall1, (s - start_s) / (end_s - start_s))
        self.edge_z = self._pavement_z(blocker_s, 9.35)
        self.road_z = self._pavement_z(blocker_s, 7.1)
        self.lane_y = self.wall_y(blocker_s) - GAP_M - 0.99

    def fit_ego(self, ego, blocker_actor, blocker_s):
        """Measure the ego wheels and solve for a feasible lean angle."""
        self.ego = ego
        self.blocker = self.road.box(blocker_actor)
        pose = ego.get_transform()
        wheels = []
        for wheel in ego.get_physics_control().wheels:
            # Wheel locations are in meters; wheel radii are in centimeters.
            offset = wheel.location - pose.location
            wheels.append((dot(offset, pose.get_forward_vector()), dot(offset, pose.get_right_vector()),
                           offset.z, wheel.wheel_radius * 0.01))
        left = [w for w in wheels if w[1] < 0.0]
        right = [w for w in wheels if w[1] > 0.0]
        if len(left) != 2 or len(right) != 2:
            raise RuntimeError('Expected two wheels on each side')
        self._fit = {
            'base_z': ego.get_location().z,
            'pass_end': self.blocker[1] + ego.bounding_box.extent.x + 0.55,
            'wheels': wheels,
            'left': left,
            'right': right,
        }
        self.gap = self.wall_y(blocker_s) - self.blocker[3]
        self.angle = self._solve_lean_angle(blocker_s)
        if self.gap >= 2.0 * ego.bounding_box.extent.y:
            raise RuntimeError('The upright car fits the gap; the demo would not test narrowing')

    def _solve_lean_angle(self, blocker_s):
        wall_at_blocker = self.wall_y(blocker_s)
        for angle in range(64, 87):
            y, z = self.support_pose(blocker_s, angle)
            low, high, bottom = self.envelope(y, z, angle)
            if low - self.blocker[3] >= 0.06 and high <= wall_at_blocker + 0.012 and bottom >= self.edge_z - 0.028:
                return angle
        raise RuntimeError(f'No feasible tilt for the measured passage gap {self.gap:.3f}')

    @staticmethod
    def _wheel_edges(wheel, angle):
        _, y, z, radius = wheel
        cos_a, sin_a = math.cos(math.radians(angle)), math.sin(math.radians(angle))
        center_y, center_z = cos_a * y - sin_a * z, sin_a * y + cos_a * z
        reach_y = radius * sin_a + WHEEL_HALF_WIDTH * cos_a
        reach_z = radius * cos_a + WHEEL_HALF_WIDTH * sin_a
        return center_y - reach_y, center_y + reach_y, center_z - reach_z

    def envelope(self, y, z, angle):
        """Return (min_y, max_y, min_z) of the tilted body and tires."""
        cos_a, sin_a = math.cos(math.radians(angle)), math.sin(math.radians(angle))
        body = [(cos_a * by - sin_a * bz, sin_a * by + cos_a * bz) for by, bz in EGO_BODY_PROFILE]
        tires = [self._wheel_edges(wheel, angle) for wheel in self._fit['wheels']]
        return (y + min(min(by for by, _ in body), min(t[0] for t in tires)),
                y + max(max(by for by, _ in body), max(t[1] for t in tires)),
                z + min(min(bz for _, bz in body), min(t[2] for t in tires)))

    def support_pose(self, s, angle):
        """Return lateral and vertical position for split wall/road support."""
        y = min(self.wall_y(s + w[0]) - self._wheel_edges(w, angle)[1] for w in self._fit['right']) - 0.009
        z = max(self.edge_z - self._wheel_edges(w, angle)[2] for w in self._fit['left']) + 0.006
        return y, z

    def verify_split_contact(self, s, y, z, angle):
        """Raise if outer wheels lose wall contact or inner wheels lose road."""
        wall_gaps = [self.wall_y(s + w[0]) - y - self._wheel_edges(w, angle)[1] for w in self._fit['right']]
        road_gaps = [z + self._wheel_edges(w, angle)[2] - self.edge_z for w in self._fit['left']]
        if not all(-0.02 <= gap <= 0.04 for gap in wall_gaps + road_gaps):
            raise WallContactError(f'Split tire contact lost: wall={wall_gaps} ground={road_gaps}')
        self.contact_samples.append((max(wall_gaps), max(road_gaps)))

    def begin(self, now, pose):
        """Pause wheel physics and begin leaning the vehicle toward the wall."""
        entry_s, entry_y = self.road.project(pose.location)
        self._lean = {'entry_s': entry_s, 'entry_y': entry_y, 'entry_z': pose.location.z,
                      'entry_yaw': pose.rotation.yaw, 'entry_time': now}
        self.phase = 'LEAN_IN'
        return [carla.command.SetSimulatePhysics(self.ego.id, False)]

    def _lean_pose(self, now):
        yaw = self.road.rotation.yaw
        pass_end = self._fit['pass_end']
        if self.phase == 'LEAN_IN':
            amount = smoothstep((now - self._lean['entry_time']) / 1.65)
            s = self._lean['entry_s'] + 1.15 * amount
            angle = self.angle * amount
            yaw += wrapped_degrees(self._lean['entry_yaw'] - yaw) * (1.0 - amount)
            wall_y, support_z = self.support_pose(s, angle)
            y, z = lerp(self._lean['entry_y'], wall_y, amount), lerp(self._lean['entry_z'], support_z, amount)
            if amount == 1.0:
                self._lean.update(traverse_time=now, traverse_s=s)
                self.phase = 'WALL_PASS'
            return s, y, z, yaw, angle, False
        if self.phase == 'WALL_PASS':
            elapsed = now - self._lean['traverse_time']
            s = min(pass_end, self._lean['traverse_s'] + 2.05 * (elapsed - 0.5 * (1.0 - math.exp(-2.0 * elapsed))))
            y, z = self.support_pose(s, self.angle)
            if s >= pass_end:
                self._lean.update(exit_time=now, exit_y=y, exit_z=z)
                self.phase = 'LEVEL_OUT'
            return s, y, z, yaw, self.angle, False
        amount = smoothstep((now - self._lean['exit_time']) / 1.85)
        s, angle = pass_end + 1.8 * amount, self.angle * (1.0 - amount)
        y = lerp(self._lean['exit_y'], self.lane_y, amount)
        z = lerp(self._lean['exit_z'], self._fit['base_z'], amount)
        return s, y, z, yaw, angle, amount == 1.0

    def step(self, now):
        """Advance one wall-pass tick and return simulator commands and phase."""
        s, y, z, yaw, angle, restore_physics = self._lean_pose(now)
        # Clamp lean/recovery poses against measured wall and pavement bounds.
        if self.phase != 'WALL_PASS':
            _, high, bottom = self.envelope(y, z, angle)
            y -= max(0.0, high - self.wall_y(s) + 0.025)
            if angle > 0.5:
                z += max(0.0, self.road_z - bottom + 0.005)
        target = carla.Transform(self.road.place(s, y, z - self.road.origin.z),
                                 carla.Rotation(yaw=yaw, roll=-angle))
        commands = [carla.command.ApplyTransform(self.ego.id, target)]
        if restore_physics:
            commands.append(carla.command.SetSimulatePhysics(self.ego.id, True))
            # Reset the target gear before returning to automatic shifting.
            commands.append(carla.command.ApplyVehicleControl(
                self.ego.id, carla.VehicleControl(manual_gear_shift=True, gear=0)))
            self.phase = 'DONE'
        return commands, self.phase
