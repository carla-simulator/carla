#!/usr/bin/env python3
"""Traffic and vehicle controllers for the flying-vehicle policy example."""

import math

from flying_vehicle import dot, limit, wrapped_degrees

import carla


DT = 0.04
WAIT = 2.0
TOWN = 'Town03_Opt'
# Select the same road even if the map's spawn-point ordering changes.
ROUTE_ANCHOR = carla.Location(x=176.07, y=-2.40, z=.28)
EGO = 'vehicle.tesla.model3'
CAR = 'vehicle.lincoln.mkz'


class Road:
    """Road-aligned coordinate frame based on a Town03 spawn point."""

    def __init__(self, world):
        """Create a local road frame from the configured route spawn."""
        spawn = min(world.get_map().get_spawn_points(),
                    key=lambda pose: pose.location.distance(ROUTE_ANCHOR), default=None)
        if spawn is None or spawn.location.distance(ROUTE_ANCHOR) > 1.0:
            raise RuntimeError('The Town03 route spawn is unavailable')
        self.origin = spawn.location
        self.rotation = carla.Rotation(yaw=spawn.rotation.yaw)
        self.forward = self.rotation.get_forward_vector()
        self.right = self.rotation.get_right_vector()

    def place(self, s, y=0.0, z=0.0):
        """Convert route coordinates to a CARLA world location."""
        loc = self.origin + self.forward * s + self.right * y + carla.Vector3D(z=z)
        return carla.Location(loc.x, loc.y, loc.z)

    def project(self, location):
        """Project a world location onto the route's forward and right axes."""
        return dot(location - self.origin, self.forward), dot(location - self.origin, self.right)


# Scene state is populated as actors and sensors are spawned.
# pylint: disable=too-many-instance-attributes,attribute-defined-outside-init
class TrafficScene:
    """Spawn scenario traffic and provide ground and flight control helpers."""
    landing_margin_m = 5.0

    def __init__(self, client, world):
        """Initialize a route scene and its actor tracking state."""
        self.client, self.world = client, world
        self.road = Road(world)
        self.actors, self.sensors, self.collisions = [], [], []
        self.case_blockers, self.neighbors = [], []
        self.parked_since = None
        self.phase = 'FOLLOW'
        self.transitions = []
        self.nearest_gap = math.inf
        self.target_s = self.start_s = None
        self.stop_wait_s = None
        self.lead_speed = None

    # pylint: disable=too-many-arguments,too-many-positional-arguments
    def spawn(self, name, s, y=0.0, lift=0.0, color=None, rotation=None):
        """Spawn an actor at the requested route-relative pose."""
        bp = self.world.get_blueprint_library().find(name)
        if color is not None and bp.has_attribute('color'):
            bp.set_attribute('color', color)
        actor = self.world.spawn_actor(bp, carla.Transform(
            self.road.place(s, y, lift), rotation or self.road.rotation))
        self.actors.append(actor)
        return actor

    def switch(self, now, phase):
        """Record a phase transition at simulation time ``now``."""
        if phase != self.phase:
            self.transitions.append((round(now, 3), phase))
            self.phase = phase

    def box(self, actor):
        """Return an actor's route-aligned bounding-box interval."""
        pose = actor.get_transform()
        vertices = actor.bounding_box.get_world_vertices(pose)
        longitudinal, lateral = zip(*(self.road.project(v) for v in vertices))
        return min(longitudinal), max(longitudinal), min(lateral), max(lateral), max(v.z for v in vertices)

    def path(self):
        """Return the front, landing target, roof, and landing clearance."""
        front = self.box(self.lead)[0]
        end = max(self.box(actor)[1] for actor in self.case_blockers)
        roof = max(self.box(actor)[-1] for actor in self.case_blockers)
        target = end + self.ego.bounding_box.extent.x + self.landing_margin_m
        if self.landing_car:
            landing = self.box(self.landing_car)
            if landing[0] < target + self.ego.bounding_box.extent.x + 3.0:
                return front, target, roof, False
        return front, target, roof, True

    def ground_control(self, target_v, pose, lateral, velocity):
        """Return a steering and throttle command for road driving."""
        error = target_v - velocity
        yaw_error = wrapped_degrees(pose.rotation.yaw - self.road.rotation.yaw)
        steer = limit(-0.18 * lateral - 0.025 * yaw_error, -.25, .25)
        if target_v == 0.0 and velocity < .27:
            return carla.VehicleControl(brake=0.75, hand_brake=True)
        return carla.VehicleControl(throttle=limit(.24 * error, 0, .58), steer=steer,
                                    brake=limit(-.32 * error, 0, .80))

    def begin_flight(self, now, s, target, roof):
        """Set the flight target and record the maneuver start."""
        self.stop_wait_s = now - self.parked_since
        self.start_s, self.target_s = s, target
        self.cruise_height = max(2.30, roof - self.base_z + 0.9)
        self.switch(now, 'LIFT')

    def decide(self, now, ego_pose, velocity, angular):  # pylint: disable=too-many-locals,too-many-branches
        """Choose ordinary driving or advance the fly-over controller."""
        s, y = self.road.project(ego_pose.location)
        speed = dot(velocity, self.road.forward)
        front, target, roof, landing_clear = self.path()
        self.nearest_gap = front - s - self.ego.bounding_box.extent.x
        zero = carla.Vector3D()
        drive = carla.VehicleControl()
        if self.phase in ('FOLLOW', 'WAIT_STOP', 'GROUND_HOLD', 'WAIT_CLEAR'):
            # The ego observes bumper gap and signed lead motion from snapshots.
            lead_s, _ = self.road.project(self.lead.get_location())
            lead_speed = 0.0 if self.last_lead_s is None else (lead_s - self.last_lead_s) / DT
            self.last_lead_s = lead_s
            self.lead_speed = lead_speed
            target_v = limit(0.85 * (self.nearest_gap - 4.6) + max(0.0, lead_speed), 0, 5.5)
            if self.nearest_gap < 5.0 and lead_speed < .15:
                target_v = 0.0
            drive = self.ground_control(target_v, ego_pose, y, speed)
            waiting = abs(speed) < .26 and lead_speed < .15 and 3.1 < self.nearest_gap < 5.5
            if not waiting:
                self.parked_since = None
            else:
                if self.parked_since is None:
                    self.parked_since = now
                if self.phase == 'FOLLOW':
                    self.switch(now, 'WAIT_STOP')
                if now - self.parked_since >= WAIT:
                    # The right lane is occupied. The double yellow line
                    # rules out the opposing lane.
                    side_blocked = any(s - 5.0 <= self.road.project(a.get_location())[0] <= target
                                       for a in self.neighbors)
                    if not side_blocked:
                        self.switch(now, 'GROUND_HOLD')
                    elif not landing_clear:
                        self.switch(now, 'WAIT_CLEAR')
                    else:
                        self.begin_flight(now, s, target, roof)
            if self.phase != 'LIFT':
                return drive, zero, zero

        if self.phase == 'RESUME':
            if s > self.target_s + 4.0:
                return self.ground_control(0.0, ego_pose, y, speed), zero, zero
            return self.ground_control(3.0, ego_pose, y, speed), zero, zero
        return self.fly(now, ego_pose, velocity, angular)

    def fly(self, now, ego_pose, velocity, angular):  # pylint: disable=too-many-locals
        """Return drive, force, and torque commands for the active hop."""
        s, y = self.road.project(ego_pose.location)
        speed = dot(velocity, self.road.forward)
        height = ego_pose.location.z - self.base_z
        if self.phase == 'LIFT' and height > self.cruise_height - .13 and abs(velocity.z) < .45:
            self.switch(now, 'FLY_OVER')
        if self.phase == 'FLY_OVER' and abs(s - self.target_s) < .28 and abs(speed) < .38:
            self.switch(now, 'LAND')
        if self.phase == 'LAND' and height < .075 and abs(velocity.z) < .38:
            self.switch(now, 'RESUME')
            return self.ground_control(3.0, ego_pose, y, speed), carla.Vector3D(), carla.Vector3D()

        dest = self.start_s if self.phase == 'LIFT' else self.target_s
        dx = dest - s
        desired_x = math.copysign(min(7.0, 1.65 * abs(dx), math.sqrt(2 * 3.1 * abs(dx))), dx)
        desired_height = -.20 if self.phase == 'LAND' else self.cruise_height
        desired_z = limit(2.15 * (desired_height - height), -.9 if self.phase == 'LAND' else -2.25, 3.1)
        ax = limit(3.3 * (desired_x - speed), -5.0, 5.0)
        ay = limit(-4.0 * y - 3.2 * dot(velocity, self.road.right), -3.5, 3.5)
        az = limit(9.81 + 5.0 * (desired_z - velocity.z), 0.0, 27.0)
        if self.phase == 'LAND' and height < .17:
            az = min(az, 4.0)
        force = (self.road.forward * ax + self.road.right * ay + carla.Vector3D(z=az)) * self.mass
        yaw = wrapped_degrees(ego_pose.rotation.yaw - self.road.rotation.yaw)
        roll_torque = limit(870 * ego_pose.rotation.roll - 155 * dot(angular, self.road.forward), -5500, 5500)
        pitch_torque = limit(870 * ego_pose.rotation.pitch - 155 * dot(angular, self.road.right), -5500, 5500)
        yaw_torque = limit(-870 * yaw - 155 * angular.z, -5500, 5500)
        torque = (self.road.forward * roll_torque + self.road.right * pitch_torque
                  + carla.Vector3D(z=yaw_torque))
        return carla.VehicleControl(), force, torque

    def close(self):
        """Stop sensors and destroy actors created by the scene."""
        for sensor in self.sensors:
            sensor.stop()
        if self.actors:
            self.client.apply_batch_sync([carla.command.DestroyActor(a.id) for a in reversed(self.actors)], False)
            self.world.tick()
