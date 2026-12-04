#!/usr/bin/env python3
"""Geometry-controlled wall-pass maneuver for the flying-vehicle example."""

import math

from flying_vehicle import dot, limit, smoothstep, wrapped_degrees
from flying_vehicle_traffic import TrafficScene

import carla


WALL, PAVED = carla.CityObjectLabel.Walls, (carla.CityObjectLabel.Roads, carla.CityObjectLabel.Sidewalks)
GAP_M = 1.91
WHEEL_HALF_WIDTH = .12
# Approximate the exterior cross-section in car coordinates, including mirrors.
# Excludes the empty corners of the vehicle's rectangular bounding box.
BODY = tuple((sign * y, z) for sign in (-1, 1) for y, z in (
    (.86, .17), (.91, .28), (.94, .66), (1.06, .83), (.75, 1.20), (.59, 1.46),
))


class WallContactError(RuntimeError):
    """The estimated body or wheel contacts no longer fit the passage."""


def lerp(a, b, fraction):
    """Linearly interpolate between two values."""
    return a + (b - a) * fraction


# Scenario setup populates contact geometry after the route actors are spawned.
# pylint: disable=too-many-instance-attributes,attribute-defined-outside-init
class WallPass(TrafficScene):
    """Measure a wall passage and control the vehicle lean through it."""

    def __init__(self, client, world):
        """Initialize wall-pass phase and contact state."""
        super().__init__(client, world)
        self.phase = 'APPROACH'
        self.transitions = [(0.0, 'APPROACH')]
        self.contact_samples = []

    def hit_wall(self, s, z):
        """Ray-cast the wall at route station ``s`` and height ``z``."""
        a = self.road.place(s, 6.0, z - self.road.origin.z)
        b = self.road.place(s, 10.46, z - self.road.origin.z)
        hit = next((h for h in self.world.cast_ray(a, b) if h.label == WALL), None)
        if hit is None:
            raise RuntimeError(f'Missing Town03 wall at s={s:.2f}, z={z:.2f}')
        return self.road.project(hit.location)[1]

    def pavement(self, s, y):
        """Ray-cast the road or sidewalk height at a route coordinate."""
        a, b = self.road.place(s, y, 2), self.road.place(s, y, -1)
        hit = next((h for h in self.world.cast_ray(a, b) if h.label in PAVED), None)
        if hit is None:
            raise RuntimeError('Missing paved surface')
        return hit.location.z

    def measure_corridor(self, blocker_s, start, end):
        """Measure the wall and pavement around the traffic blocker."""
        # Measure the full contact zone; Town03's wall is slightly skewed.
        wall0 = self.hit_wall(start, 1.45)
        wall1 = self.hit_wall(end, 1.45)
        self.wall_y = lambda s: lerp(wall0, wall1, (s - start) / (end - start))
        self.edge_z = self.pavement(blocker_s, 9.35)
        self.road_z = self.pavement(blocker_s, 7.1)
        self.lane_y = self.wall_y(blocker_s) - GAP_M - .99

    def fit_ego(self, blocker_s):
        """Measure the ego body and choose a feasible lean angle."""
        self.blocker = self.box(self.lead)
        self.base_z = self.ego.get_location().z
        self.half_length = self.ego.bounding_box.extent.x
        self.wait_since = None
        self.pass_end = self.blocker[1] + self.half_length + .55
        pose = self.ego.get_transform()
        wheels = self.ego.get_physics_control().wheels
        self.wheels = []
        for wheel in wheels:
            # Wheel locations are in meters; wheel radii are in centimeters.
            offset = wheel.location - pose.location
            self.wheels.append((dot(offset, pose.get_forward_vector()), dot(offset, pose.get_right_vector()),
                                offset.z, wheel.wheel_radius * .01))
        self.left = [wheel for wheel in self.wheels if wheel[1] < 0]
        self.right = [wheel for wheel in self.wheels if wheel[1] > 0]
        if len(self.left) != 2 or len(self.right) != 2:
            raise RuntimeError('Expected two wheels on each side')
        self.gap = self.wall_y(blocker_s) - self.blocker[3]
        for angle in range(64, 87):
            y, z = self.support_pose(blocker_s, angle)
            low, high, bottom = self.envelope(y, z, angle)
            if low - self.blocker[3] >= .06 and high <= self.wall_y(blocker_s) + .012 and bottom >= self.edge_z - .028:
                self.angle = angle
                break
        else:
            raise RuntimeError(f'No feasible tilt for the measured passage gap {self.gap:.3f}')
        if self.gap >= 2 * self.ego.bounding_box.extent.y:
            raise RuntimeError('The upright car fits the gap; the demo would not test narrowing')

    @staticmethod
    def rotation_values(angle):
        """Return cosine and sine for the lean angle in degrees."""
        return math.cos(math.radians(angle)), math.sin(math.radians(angle))

    def wheel_edges(self, wheel, angle):
        """Return the wheel's outer lateral and vertical contact edges."""
        _, y, z, radius = wheel
        c, s = self.rotation_values(angle)
        center_y, center_z = c * y - s * z, s * y + c * z
        reach_y = radius * s + WHEEL_HALF_WIDTH * c
        reach_z = radius * c + WHEEL_HALF_WIDTH * s
        return center_y - reach_y, center_y + reach_y, center_z - reach_z

    def envelope(self, y, z, angle):
        """Return the rotated body and tire envelope around the ego pose."""
        c, s = self.rotation_values(angle)
        body = [(c * a - s * b, s * a + c * b) for a, b in BODY]
        tires = [self.wheel_edges(wheel, angle) for wheel in self.wheels]
        return (y + min(min(a for a, _ in body), min(a for a, _, _ in tires)),
                y + max(max(a for a, _ in body), max(b for _, b, _ in tires)),
                z + min(min(b for _, b in body), min(c for _, _, c in tires)))

    def support_pose(self, s, angle):
        """Return lateral and vertical position for split wheel support."""
        y = min(self.wall_y(s + wheel[0]) - self.wheel_edges(wheel, angle)[1]
                for wheel in self.right) - .009
        z = max(self.edge_z - self.wheel_edges(wheel, angle)[2] for wheel in self.left) + .006
        return y, z

    def verify_split_contact(self, s, y, z, angle):
        """Check that outer wheels touch wall and inner wheels touch road."""
        wall_gaps = [self.wall_y(s + wheel[0]) - y - self.wheel_edges(wheel, angle)[1]
                     for wheel in self.right]
        road_gaps = [z + self.wheel_edges(wheel, angle)[2] - self.edge_z for wheel in self.left]
        if not all(-.02 <= gap <= .04 for gap in wall_gaps + road_gaps):
            raise WallContactError(f'Split tire contact lost: wall={wall_gaps} ground={road_gaps}')
        self.contact_samples.append((max(wall_gaps), max(road_gaps)))
        return max(wall_gaps), max(road_gaps)

    def begin_lean(self, now, pose):
        """Disable normal wheel physics and start the controlled lean."""
        self.entry_s, self.entry_y = self.road.project(pose.location)
        self.entry_z = pose.location.z
        self.entry_yaw = pose.rotation.yaw
        self.entry_time = now
        self.switch(now, 'LEAN_IN')
        return [carla.command.SetSimulatePhysics(self.ego.id, False)]

    def plan_pose(self, now, pose, speed):  # pylint: disable=too-many-locals,too-many-branches,too-many-statements
        """Return transforms for approach, lean, and recovery."""
        s, y = self.road.project(pose.location)
        gap = self.blocker[0] - s - self.half_length
        if self.phase in ('APPROACH', 'CHECK_GAP'):
            target = limit(.78 * (gap - 3.55), 0, 4.0) if gap > 3.8 else 0.0
            drive = self.ground_control(target, pose, y - self.lane_y, speed)
            if target == 0.0 and speed < .18:
                if self.wait_since is None:
                    self.wait_since = now
                    self.switch(now, 'CHECK_GAP')
                if now - self.wait_since > 1.45:
                    return self.begin_lean(now, pose)
            return [carla.command.ApplyVehicleControl(self.ego.id, drive)]
        if self.phase == 'RESUME':
            target = 3.0 if s < self.pass_end + 6.4 else 0.0
            drive = self.ground_control(target, pose, y - self.lane_y, speed)
            return [carla.command.ApplyVehicleControl(self.ego.id, drive)]

        restore_physics = False
        yaw = self.road.rotation.yaw
        if self.phase == 'LEAN_IN':
            amount = smoothstep((now - self.entry_time) / 1.65)
            s = self.entry_s + 1.15 * amount
            angle = self.angle * amount
            yaw += wrapped_degrees(self.entry_yaw - yaw) * (1.0 - amount)
            wall_y, z = self.support_pose(s, angle)
            y = lerp(self.entry_y, wall_y, amount)
            z = lerp(self.entry_z, z, amount)
            if amount == 1:
                self.traverse_time = now
                self.traverse_s = s
                self.switch(now, 'WALL_PASS')
        elif self.phase == 'WALL_PASS':
            elapsed = now - self.traverse_time
            s = min(self.pass_end, self.traverse_s + 2.05 * (elapsed - .5 * (1 - math.exp(-2 * elapsed))))
            angle = self.angle
            y, z = self.support_pose(s, angle)
            if s >= self.pass_end:
                self.exit_time = now
                self.exit_y, self.exit_z = y, z
                self.switch(now, 'LEVEL_OUT')
        else:
            amount = smoothstep((now - self.exit_time) / 1.85)
            s, angle = self.pass_end + 1.8 * amount, self.angle * (1 - amount)
            y = lerp(self.exit_y, self.lane_y, amount)
            z = lerp(self.exit_z, self.base_z, amount)
            restore_physics = amount == 1
        # Roll about sampled contact geometry while wheel physics is paused.
        _, high, bottom = self.envelope(y, z, angle)
        if self.phase != 'WALL_PASS':
            y -= max(0, high - self.wall_y(s) + .025)
            if angle > .5:
                z += max(0, self.road_z - bottom + .005)
        target = carla.Transform(self.road.place(s, y, z - self.road.origin.z),
                                 carla.Rotation(yaw=yaw, roll=-angle))
        commands = [carla.command.ApplyTransform(self.ego.id, target)]
        if restore_physics:
            commands.append(carla.command.SetSimulatePhysics(self.ego.id, True))
            # Reset the target gear before returning to automatic shifting.
            commands.append(carla.command.ApplyVehicleControl(
                self.ego.id, carla.VehicleControl(manual_gear_shift=True, gear=0)))
            self.switch(now, 'RESUME')
        return commands
