#!/usr/bin/env python3
"""Drive one CARLA actor through a lane change, a fly-over and a wall pass in one episode."""

import argparse
import copy
import csv
import json
import math
from importlib import import_module
from pathlib import Path
from typing import Optional

import carla

from flying_vehicle import TORQUE_RPC_PER_NM, dot, limit, smoothstep, wrapped_degrees
from flying_vehicle_policy import Maneuver, Observation, Policy, RoadObject
from flying_vehicle_traffic import CAR, DT, EGO, TOWN, WAIT, Road, TrafficScene
from flying_vehicle_wall_pass import WallContactError, WallPass


RIGHT_LANE = 3.5
START_OFFSET = -6.0
WALL_S = 74.0
END_S = 125.0
LEAD_START, LEAD_SPEED, BRAKE_AT, BRAKE_TIME = 10.8, 2.25, 18.4, 1.5
STOP_S = LEAD_START + LEAD_SPEED * (BRAKE_AT + BRAKE_TIME / 2)
# Scenario setup populates route state incrementally after actors are spawned.
# pylint: disable=too-many-instance-attributes,attribute-defined-outside-init
class Journey(TrafficScene):
    """Run a continuous road, flight, and wall-pass policy scenario."""
    mode = 'journey'
    wall_station = WALL_S
    lead_stop_station = STOP_S
    route_reference = None

    def __init__(self, client, world, warning, policy: Optional[Policy] = None):
        """Initialize the route, maneuver controllers, and policy state."""
        super().__init__(client, world)
        self.road.origin = self.road.place(START_OFFSET)
        self.route_reference = Road(world)
        self.route_reference.origin = carla.Location(self.road.origin.x, self.road.origin.y, self.road.origin.z)
        self.flight = TrafficScene(client, world)
        self.flight.landing_margin_m = 1.35
        self.wall = WallPass(client, world)
        self.wall.road = self.road
        self.policy = policy
        self.phase = 'ROAD' if policy is not None else 'AVOID_DEBRIS'
        self.stage = 'ground'
        self.transitions = [(0.0, self.phase)]
        self.active_maneuver = None
        self.rejected_requests = {maneuver.value: 0 for maneuver in Maneuver}
        self.completed_maneuvers = []
        self.warning_enabled = warning
        self.warning_actor = None
        self.hazards = False
        self.lead_braking = False
        self.lane_clearance = math.inf
        self.wall_clearance = math.inf
        self.roof_clearance = {}
        self.followed_seconds = 0.0
        self.yield_frames = 0
        self.max_roll = self.max_height = 0.0

    def setup(self):  # pylint: disable=too-many-locals,too-many-statements
        """Spawn the ego, scripted traffic, blockers, and collision sensor."""
        self.ego = self.spawn(EGO, 0, .29, color='230,15,208')
        self.obstacle = self.spawn('vehicle.mercedes.sprinter', 17.0, 0.0, color='211,167,98')
        self.lead = self.spawn(CAR, LEAD_START, RIGHT_LANE, color='230,145,30')
        self.passing = self.spawn('vehicle.audi.etron', -6.9, RIGHT_LANE, color='28,95,176')
        self.wall.measure_corridor(WALL_S, WALL_S - 12, WALL_S + 7)
        angle = carla.Rotation(yaw=self.road.rotation.yaw + 54.0)
        self.wall_van = self.spawn('vehicle.mercedes.sprinter', WALL_S, 5.0,
                                   color='224,155,38', rotation=angle)
        lights = carla.VehicleLightState
        self.wall_van.set_light_state(lights(lights.LeftBlinker | lights.RightBlinker))
        self.queue = []
        for start, stop, speed, color in ((24., 47., 2.35, '217,219,224'), (33., 54., 2.5, '59,92,124'),
                                          (44., 61., 2.7, '204,215,224'), (57., 68., 3.0, '67,104,126')):
            actor = self.spawn(CAR, start, color=color)
            self.queue.append((actor, start, stop, speed))
            self.neighbors.append(actor)
        self.neighbors.append(self.passing)
        self.oncoming = self.setup_oncoming()
        for actor in self.actors:
            if isinstance(actor, carla.Vehicle):
                actor.apply_control(carla.VehicleControl(hand_brake=True))
        for _ in range(32):
            self.world.tick()
        # Use the settled van's outer corner to set the clearance.
        pose = self.wall_van.get_transform()
        adjustment = self.wall.wall_y(WALL_S) - 1.91 - self.box(self.wall_van)[3]
        loc = pose.location + self.road.right * adjustment
        self.wall_van.set_simulate_physics(False)
        self.wall_van.set_transform(carla.Transform(carla.Location(loc.x, loc.y, loc.z), pose.rotation))
        self.world.tick()
        self.base_z = self.ego.get_location().z
        self.mass = self.ego.get_physics_control().mass
        self.half_length = self.ego.bounding_box.extent.x
        self.obstacle_box = self.box(self.obstacle)
        self.flight.road = copy.copy(self.road)
        self.flight.road.origin = self.road.place(0, RIGHT_LANE)
        self.flight.ego, self.flight.lead = self.ego, self.lead
        self.flight.base_z, self.flight.mass = self.base_z, self.mass
        self.flight.case_blockers = [self.lead]
        self.flight.neighbors, self.flight.landing_car, self.flight.last_lead_s = self.neighbors, None, None
        self.wall.ego, self.wall.lead = self.ego, self.wall_van
        self.wall.fit_ego(WALL_S)
        travel_lane = self.world.get_map().get_waypoint(self.road.place(WALL_S, RIGHT_LANE), False)
        if travel_lane is None or not self.wall.blocker[2] < RIGHT_LANE < self.wall.blocker[3]:
            raise RuntimeError('The diagonal van must block the actual driving lane')
        self.vehicle_lifts = {actor.id: actor.get_location().z - self.road.origin.z
                              for actor in self.actors if isinstance(actor, carla.Vehicle)}
        for actor in self.actors:
            if actor.id != self.ego.id and isinstance(actor, carla.Vehicle):
                actor.set_simulate_physics(False)
        for s, y in ((3.65, -1.01), (12.5, -.75), (13.7, -1.42), (16.1, -1.65), (18.1, -1.65)):
            self.spawn('static.prop.trafficcone01', s, y, lift=-.245)
        self.setup_closure()
        bp = self.world.get_blueprint_library().find('sensor.other.collision')
        sensor = self.world.spawn_actor(bp, carla.Transform(), attach_to=self.ego)
        self.actors.append(sensor)
        self.sensors.append(sensor)
        sensor.listen(lambda e: self.collisions.append((e.frame, e.other_actor.id, e.other_actor.type_id)))
        print(f'Route: lead stop {STOP_S:.1f} m, wall van {WALL_S:.1f} m, '
              f'wall gap {self.wall.gap:.2f} m, lean {self.wall.angle} deg', flush=True)

    def setup_closure(self):
        """Add work-zone barriers and warning props."""
        across = carla.Rotation(yaw=self.road.rotation.yaw + 90)
        self.spawn('static.prop.streetbarrier', WALL_S - 1.2, -.6, lift=-.24, rotation=across)
        self.spawn('static.prop.streetbarrier', WALL_S - 1.2, .95, lift=-.24, rotation=across)
        self.spawn('static.prop.warningconstruction', WALL_S - 14.5, -1.45, lift=-.23)
        for s, y in ((58.8, 1.5), (62.2, 1.35), (66.8, 1.4), (71.5, 1.4), (75.6, 1.42), (78., 1.42)):
            self.spawn('static.prop.trafficcone01', s, y, lift=-.245)

    def setup_oncoming(self):
        """Spawn opposing traffic along a traced one-way route."""
        # Trace the opposing lane through the junction to its approach.
        route_start = carla.Location(self.route_reference.origin.x, self.route_reference.origin.y,
                                     self.route_reference.origin.z)
        waypoint = self.world.get_map().get_waypoint(self.road.place(150., -6.9))
        self.oncoming_route = [waypoint.transform]
        for _ in range(365):
            choices = waypoint.previous(2.0)
            if not choices:
                break
            expected_s = self.route_reference.project(waypoint.transform.location)[0] - 2.0
            waypoint = min(choices, key=lambda choice, target_s=expected_s: abs(
                self.route_reference.project(choice.transform.location)[0] - target_s))
            self.oncoming_route.append(waypoint.transform)
        if len(self.oncoming_route) < 341:
            raise RuntimeError('Opposing route is too short for continuous traffic')
        actors = []
        models = (('vehicle.audi.etron', '191,201,213'), (CAR, '45,88,142'),
                  ('vehicle.nissan.patrol', '224,230,232'), ('vehicle.audi.tt', '81,104,118'),
                  ('vehicle.dodge.charger_2020', '145,53,46'))
        for index, step in enumerate(range(3, 131, 8)):
            pose = self.oncoming_route[step]
            s, y = self.route_reference.project(pose.location)
            model, color = models[index % len(models)]
            lift = pose.location.z - route_start.z + .34
            actors.append((self.spawn(model, s, y, lift, color, pose.rotation), step * 2.0))
        return actors

    @staticmethod
    def queue_position(now, start, stop, speed):
        """Return a queued vehicle's route position while it brakes and holds."""
        travel = max(0, now) * speed
        brake = stop - start - 3.5
        if travel > brake:
            progress = limit((travel - brake) / 7.0, 0, 1)
            travel = brake + 3.5 * (2 * progress - progress * progress)
        return start + travel

    def moving_traffic(self, now):  # pylint: disable=too-many-locals
        """Return transforms for scripted traffic at this simulation time."""
        ratio = limit((now - BRAKE_AT) / BRAKE_TIME, 0, 1)
        lead_s = LEAD_START + LEAD_SPEED * (min(now, BRAKE_AT) + BRAKE_TIME * (ratio - .5 * ratio * ratio))
        if 0 < ratio < 1 and not self.lead_braking:
            self.lead_braking = True
            self.lead.set_light_state(carla.VehicleLightState.Brake)
        if ratio >= 1 and not self.hazards:
            self.hazards = True
            lights = carla.VehicleLightState
            self.lead.set_light_state(lights(lights.LeftBlinker | lights.RightBlinker))
        if ratio >= 1 and self.warning_enabled and self.warning_actor is None and now >= BRAKE_AT + BRAKE_TIME + 1.1:
            rotation = carla.Rotation(yaw=self.road.rotation.yaw + 180)
            self.warning_actor = self.spawn('static.prop.warningaccident', STOP_S - 3.35, RIGHT_LANE + .35,
                                            lift=-.23, rotation=rotation)
            self.flight.case_blockers.append(self.warning_actor)
        merge_done_at = (30.0 + 6.7 - LEAD_START) / LEAD_SPEED
        passing_s = (min(-6.9 + 6.8 * now, lead_s - 6.7) if now < merge_done_at
                     else self.queue_position(now - merge_done_at, 30., 40., LEAD_SPEED))
        passing_y = RIGHT_LANE * (1 - smoothstep((passing_s - 22.4) / 7.3))
        same_direction = [(self.lead, lead_s, RIGHT_LANE), (self.passing, passing_s, passing_y)]
        same_direction.extend((actor, self.queue_position(now, start, stop, speed), 0.)
                              for actor, start, stop, speed in self.queue)
        commands = []
        for actor, s, y in same_direction:
            pose = carla.Transform(self.road.place(s, y, self.vehicle_lifts[actor.id]), self.road.rotation)
            commands.append(carla.command.ApplyTransform(actor.id, pose))
        route_start_z = self.route_reference.origin.z
        for actor, start in self.oncoming:
            index = min(start + 3.05 * now, len(self.oncoming_route) - 1.001)
            lower = int(index)
            blend = index - lower
            a, b = self.oncoming_route[lower:lower + 2]
            location = a.location + (b.location - a.location) * blend
            origin_height = self.oncoming_route[round(start / 2)].location.z
            location.z += self.vehicle_lifts[actor.id] + route_start_z - origin_height
            rotation = carla.Rotation(pitch=a.rotation.pitch + (b.rotation.pitch - a.rotation.pitch) * blend,
                                      yaw=a.rotation.yaw + wrapped_degrees(b.rotation.yaw - a.rotation.yaw) * blend)
            pose = carla.Transform(carla.Location(location.x, location.y, location.z), rotation)
            commands.append(carla.command.ApplyTransform(actor.id, pose))
        return commands

    # pylint: disable=too-many-arguments,too-many-positional-arguments
    def steer_to(self, pose, y, target_y, speed, target_v):
        """Steer toward a lane position while tracking target speed."""
        drive = self.ground_control(target_v, pose, y - target_y, speed)
        yaw_error = wrapped_degrees(pose.rotation.yaw - self.road.rotation.yaw)
        drive.steer = limit(-.29 * (y - target_y) - .013 * yaw_error, -.27, .27)
        return drive

    # pylint: disable=too-many-arguments,too-many-positional-arguments
    def ground_stage(self, now, pose, s, y, speed):
        """Select obstacle avoidance, yielding, lane change, or following."""
        target_y, target_v = 0.0, 4.0
        gap = self.obstacle_box[0] - (s + self.half_length)
        if self.phase == 'AVOID_DEBRIS':
            target_y, target_v = .58, 2.75
        if self.phase == 'AVOID_DEBRIS' and s > 2.15:
            self.switch(now, 'YIELD')
        if self.phase == 'YIELD':
            target_y = .58
            target_v = 1.35 if gap > 4.65 else 0.0
            other_s, other_y = self.road.project(self.passing.get_location())
            if self.yield_frames >= 13 and (other_s - s > 7.0 or other_y < 1.1):
                self.merge_s = s
                self.switch(now, 'CHANGE_RIGHT')
                self.ego.set_light_state(carla.VehicleLightState.RightBlinker)
            else:
                self.yield_frames += 1
        if self.phase in ('CHANGE_RIGHT', 'PASS_OBSTACLE'):
            target_y = .58 + (RIGHT_LANE - .58) * smoothstep((s - self.merge_s + 2.1) / 7.9)
            target_v = 2.85
            if y > 3.10 and self.phase == 'CHANGE_RIGHT':
                self.switch(now, 'PASS_OBSTACLE')
            if s - self.half_length > self.obstacle_box[1] + .35 and abs(y - RIGHT_LANE) < .42:
                self.stage = 'flight'
                self.switch(now, 'FOLLOW')
                self.ego.set_light_state(carla.VehicleLightState.NONE)
        return self.steer_to(pose, y, target_y, speed, target_v)

    def reference_control(self, now, state):  # pylint: disable=too-many-locals,too-many-branches
        """Return built-in policy commands for the current route phase."""
        pose, velocity = state.get_transform(), state.get_velocity()
        s, y = self.road.project(pose.location)
        speed = dot(velocity, self.road.forward)
        force, torque = carla.Vector3D(), carla.Vector3D()
        if self.stage == 'ground':
            drive = self.ground_stage(now, pose, s, y, speed)
        elif self.stage == 'flight':
            drive, force, torque = self.flight.decide(now, pose, velocity, state.get_angular_velocity())
            following = (self.flight.phase == 'FOLLOW' and self.flight.lead_speed > .5
                         and speed > .7 and self.flight.nearest_gap < 16)
            if following:
                self.followed_seconds += DT
            if self.flight.phase == 'RESUME':
                self.link_s, self.landed_at = s, now
                self.stage = 'link'
                self.switch(now, 'TOUCHDOWN')
            elif now >= BRAKE_AT and self.flight.phase == 'FOLLOW':
                self.switch(now, 'BREAKDOWN')
            else:
                self.switch(now, self.flight.phase)
        elif self.stage == 'link':
            since_landing = now - self.landed_at
            if since_landing > 2.05:
                self.switch(now, 'WALL_APPROACH')
            elif since_landing > .65:
                self.switch(now, 'NEXT_BLOCKAGE')
            gap = self.wall.blocker[0] - s - self.half_length
            merge = smoothstep((s - self.link_s + 3.4) / 6.25) if since_landing > .65 else 0
            target = RIGHT_LANE + (self.wall.lane_y - RIGHT_LANE) * merge
            drive = self.steer_to(pose, y, target, speed, limit(.85 * (gap - 2.75), 0, 2.8))
            if y > 5.4 and gap < 6.5:
                self.stage = 'wall'
                self.switch(now, 'WALL_APPROACH')
        elif self.stage == 'wall':
            wall_commands = self.wall.plan_pose(now, pose, max(0, speed))
            phase = {'APPROACH': 'WALL_APPROACH', 'RESUME': 'DEPART'}.get(self.wall.phase, self.wall.phase)
            self.switch(now, phase)
            if phase == 'DEPART':
                self.stage = 'depart'
                self.depart_s = s
            return wall_commands, .85 if phase in ('LEAN_IN', 'WALL_PASS') else 0
        else:
            merge = smoothstep((s - self.depart_s) / 8.0)
            target = self.wall.lane_y + (RIGHT_LANE - self.wall.lane_y) * merge
            drive = self.steer_to(pose, y, target, speed, 2.7 + 1.7 * merge)
            if merge == 1 and abs(y - RIGHT_LANE) < .3:
                self.switch(now, 'CRUISE')
        return self.drive_commands(drive, force, torque)

    def drive_commands(self, drive, force=None, torque=None):
        """Build simulator commands for control, force, and torque."""
        batch = [carla.command.ApplyVehicleControl(self.ego.id, drive)]
        if force is None:
            return batch, 0.0
        if force.length() > 0:
            batch.extend([carla.command.ApplyForce(self.ego.id, force),
                          carla.command.ApplyTorque(self.ego.id, torque * TORQUE_RPC_PER_NM)])
        return batch, force.z / (9.81 * self.mass)

    def observe(self, now, snapshot, state):  # pylint: disable=too-many-locals
        """Build a ground-truth observation from the current snapshot."""
        pose, velocity = state.get_transform(), state.get_velocity()
        s, y = self.road.project(pose.location)
        speed = dot(velocity, self.road.forward)
        lead_s, _ = self.road.project(self.lead.get_location())
        previous = self.flight.last_lead_s
        lead_speed = (lead_s - previous) / DT if previous is not None else 0.0
        self.flight.last_lead_s = lead_s
        front, target, roof, _ = self.flight.path()
        lead_gap = front - s - self.half_length
        wall_blocker_gap = self.wall.blocker[0] - s - self.half_length
        objects = tuple(RoadObject(actor.id, actor.type_id, *self.box(actor)[:4]) for actor in self.actors
                        if actor.id != self.ego.id and actor.type_id.startswith(('vehicle.', 'static.prop.')))
        landing_clear = not any(
            obj.type_id.startswith('vehicle.') and obj.left_y_m < RIGHT_LANE + 1.15
            and obj.right_y_m > RIGHT_LANE - 1.15 and obj.rear_s_m < target + self.half_length + .25
            and obj.front_s_m > target - self.half_length - .25 for obj in objects)

        ready = []
        heading_error = abs(wrapped_degrees(pose.rotation.yaw - self.road.rotation.yaw))
        upright = abs(pose.rotation.roll) < 8.0 and abs(pose.location.z - self.base_z) < .25
        waiting = (upright and heading_error < 10.0 and abs(y - RIGHT_LANE) < .45 and velocity.length() < .26
                   and abs(lead_speed) < .15 and 3.1 < lead_gap < 5.5)
        if self.active_maneuver is None:
            if waiting and self.flight.parked_since is None:
                self.flight.parked_since = now
            elif not waiting:
                self.flight.parked_since = None
            if waiting and now - self.flight.parked_since >= WAIT and landing_clear:
                ready.append(Maneuver.FLY_OVER)
            if (upright and heading_error < 30.0 and velocity.length() < .18
                    and 3.0 < wall_blocker_gap < 4.6 and 5.3 < y < 7.5):
                ready.append(Maneuver.WALL_PASS)
            if 0 < lead_gap < 16 and lead_speed > .5 and speed > .7 and abs(y - RIGHT_LANE) < .45:
                self.followed_seconds += DT
        return Observation(
            snapshot.frame, now, DT, pose, velocity, state.get_angular_velocity(), s, y, speed,
            self.road.rotation.yaw, RIGHT_LANE, lead_gap, lead_speed, wall_blocker_gap, self.wall.lane_y,
            self.wall.gap, tuple(ready), self.active_maneuver, objects,
        ), target, roof

    def policy_control(self, now, snapshot, state):
        """Run the external policy and validate its maneuver request."""
        observation, target, roof = self.observe(now, snapshot, state)
        action = self.policy(observation)
        if not isinstance(action, (carla.VehicleControl, Maneuver)):
            raise TypeError('A policy must return carla.VehicleControl or Maneuver')

        if self.active_maneuver is None:
            if isinstance(action, carla.VehicleControl):
                return self.drive_commands(action)
            if action not in observation.available_maneuvers:
                self.rejected_requests[action.value] += 1
                return self.drive_commands(carla.VehicleControl(brake=.75))
            self.active_maneuver = action
            if action is Maneuver.WALL_PASS:
                commands = self.wall.begin_lean(now, observation.ego)
                self.switch(now, self.wall.phase)
                return commands, .85
            self.flight.begin_flight(now, observation.s_m, target, roof)

        maneuver = self.active_maneuver
        if maneuver is Maneuver.FLY_OVER:
            batch, jet = self.drive_commands(*self.flight.fly(
                now, observation.ego, observation.velocity, observation.angular_velocity))
            phase = self.flight.phase
        else:
            batch = self.wall.plan_pose(now, observation.ego, max(0, observation.forward_speed_mps))
            phase = self.wall.phase
            jet = .85 if phase in ('LEAN_IN', 'WALL_PASS') else 0.0
        if phase == 'RESUME':
            self.completed_maneuvers.append(maneuver.value)
            self.active_maneuver = None
            phase = 'ROAD'
        self.switch(now, phase)
        return batch, jet

    def validate_pose(self, pose, s, y):  # pylint: disable=too-many-locals
        """Raise if the ego body intersects the wall or vehicle blockers."""
        angle = abs(pose.rotation.roll)
        self.max_roll = max(self.max_roll, angle)
        self.max_height = max(self.max_height, pose.location.z - self.base_z)
        if self.obstacle_box[0] < s + self.half_length and s - self.half_length < self.obstacle_box[1]:
            self.lane_clearance = min(self.lane_clearance, self.box(self.ego)[2] - self.obstacle_box[3])
        if self.phase == 'WALL_PASS':
            self.wall.verify_split_contact(s, y, pose.location.z, angle)
        rear, front, _, edge, _ = self.wall.blocker
        check_wall = self.policy is None or self.active_maneuver is Maneuver.WALL_PASS
        if check_wall and rear < s + self.half_length and s - self.half_length < front:
            low, high, bottom = self.wall.envelope(y, pose.location.z, angle)
            self.wall_clearance = min(self.wall_clearance, low - edge)
            if low - edge < .045 or high > self.wall.wall_y(s) + .018 or bottom < self.wall.edge_z - .036:
                raise WallContactError(f'Estimated body overlaps the wall passage at {s:.2f} m')
        if self.phase in ('LIFT', 'FLY_OVER', 'LAND'):
            ego_box = self.ego.bounding_box.get_world_vertices(pose)
            low_z = min(v.z for v in ego_box)
            for blocker in self.flight.case_blockers:
                start, stop, _, _, roof = self.box(blocker)
                if s + self.half_length > start and s - self.half_length < stop:
                    key = blocker.type_id
                    self.roof_clearance[key] = min(self.roof_clearance.get(key, math.inf), low_z - roof)

    # pylint: disable=too-many-locals,too-many-branches,too-many-statements
    def run_journey(self, writer, max_seconds=85.0):
        """Run synchronous policy ticks and return the episode summary."""
        start = self.world.get_snapshot().timestamp.elapsed_seconds
        previous_traffic = {}
        moving_samples = 0
        status, detail = 'timeout', None
        self.previous_s = 0.0
        logged = 0
        for _ in range(math.ceil(max_seconds / DT)):
            snapshot = self.world.get_snapshot()
            now = snapshot.timestamp.elapsed_seconds - start
            state = snapshot.find(self.ego.id)
            if state is None:
                raise RuntimeError('Ego disappeared mid-episode')
            if self.policy is None:
                commands, _ = self.reference_control(now, state)
            else:
                commands, _ = self.policy_control(now, snapshot, state)
            commands.extend(self.moving_traffic(now))
            for response in self.client.apply_batch_sync(commands, False):
                if response.error:
                    raise RuntimeError(response.error)
            frame = self.world.tick()
            completed = self.world.get_snapshot()
            actor = completed.find(self.ego.id)
            for vehicle, _ in self.oncoming:
                location = completed.find(vehicle.id).get_transform().location
                prior = previous_traffic.get(vehicle.id)
                distance = location.distance(prior) if prior is not None else 0.0
                if prior is not None and distance > 1.0:
                    status, detail = 'traffic_route_discontinuity', (vehicle.id, round(distance, 2), now)
                    break
                if prior is not None and .16 < distance < .33:
                    moving_samples += 1
                previous_traffic[vehicle.id] = location
            if actor is None:
                raise RuntimeError('Ego disappeared mid-episode')
            pose = actor.get_transform()
            s, y = self.road.project(pose.location)
            try:
                self.validate_pose(pose, s, y)
            except WallContactError as error:
                status, detail = 'wall_contact_failure', str(error)
            speed = actor.get_velocity().length()
            if self.phase in ('LEAN_IN', 'WALL_PASS', 'LEVEL_OUT'):
                speed = max(0, (s - self.previous_s) / DT)
            self.previous_s = s
            row = (frame, round(now + DT, 3), actor.id, self.phase, s, y, pose.location.z, pose.rotation.roll, speed)
            writer.writerow(row)
            if self.collisions:
                status, detail = 'collision', self.collisions[0]
                break
            if status == 'wall_contact_failure':
                break
            if s >= END_S and abs(y - RIGHT_LANE) < .35 and self.phase in ('CRUISE', 'ROAD'):
                status = 'route_complete'
                break
            if len(self.transitions) != logged:
                logged = len(self.transitions)
                print(f't={now:5.2f}  s={s:5.2f}  {self.phase}', flush=True)
        episode_collisions = [event for event in self.collisions if event[0] <= frame]
        if episode_collisions:
            status, detail = 'collision', episode_collisions[0]
        collisions = episode_collisions if status == 'collision' else []
        report = {
            'mode': self.mode,
            'ego_actor_id': self.ego.id,
            'transitions': self.transitions,
            'status': status,
            'detail': detail,
            'duration_s': round(now + DT, 3),
            'continuous_distance_m': round(s, 3),
            'moving_lead_follow_s': round(self.followed_seconds, 2),
            'stopped_lead_wait_s': (None if self.flight.stop_wait_s is None else
                                    round(self.flight.stop_wait_s, 2)),
            'peak_height_m': round(self.max_height, 3),
            'max_roll_deg': round(self.max_roll, 2),
            'wall_contact_frames': len(self.wall.contact_samples),
            'lane_clearance_m': round(self.lane_clearance, 3) if math.isfinite(self.lane_clearance) else None,
            'wall_clearance_m': round(self.wall_clearance, 3) if math.isfinite(self.wall_clearance) else None,
            'flight_roof_clearance_m': {kind: round(gap, 3) for kind, gap in self.roof_clearance.items()},
            'warning_prop': self.warning_actor.type_id if self.warning_actor else None,
            'opposing_traffic_vehicles': len(self.oncoming),
            'opposing_moving_samples': moving_samples,
            'queued_vehicles': len(self.queue) + 1,
            'wall_blocker_y_range': [round(value, 3) for value in self.wall.blocker[2:4]],
            'wall_gap_m': round(self.wall.gap, 3),
            'collisions': len(collisions),
        }
        if self.policy is not None:
            report.update(completed_maneuvers=self.completed_maneuvers, rejected_requests=self.rejected_requests)
        else:
            self.check_reference(report, moving_samples, now)
        return report

    def check_reference(self, report, moving_samples, now):
        """Raise if the reference policy misses route or clearance checks."""
        valid = (report['status'] == 'route_complete' and self.followed_seconds >= 6 and self.yield_frames >= 13
                 and (self.flight.stop_wait_s or 0) >= 2 and self.max_height > 2 and self.max_roll > 70
                 and .18 < self.lane_clearance < math.inf and .045 <= self.wall_clearance < math.inf
                 and moving_samples > .90 * len(self.oncoming) * round(now / DT)
                 and self.wall.contact_samples and min(self.roof_clearance.values(), default=0) > .25)
        if not valid:
            raise RuntimeError(f'Reference run failed validation: {report}')


def load_policy(spec):
    """Load a callable from a ``module:callable`` import path."""
    module, separator, name = spec.partition(':')
    if not separator or not module or not name:
        raise ValueError('use module:callable')
    policy = getattr(import_module(module), name)
    if not callable(policy):
        raise ValueError(f'{spec} is not callable')
    return policy


def main():
    """Run the continuous Town03 policy example."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=2130)
    parser.add_argument('--policy', metavar='MODULE:CALLABLE', help='Test a Python policy on this route')
    parser.add_argument('--max-seconds', type=float, default=85.0, help='Simulation time limit (default: 85)')
    parser.add_argument('--no-warning', action='store_true')
    args = parser.parse_args()
    if not math.isfinite(args.max_seconds) or args.max_seconds < DT:
        parser.error(f'--max-seconds must be finite and at least {DT}')
    try:
        policy = load_policy(args.policy) if args.policy else None
    except (ValueError, ImportError, AttributeError) as error:
        parser.error(f'cannot load policy {args.policy}: {error}')
    args.output.mkdir(parents=True, exist_ok=True)
    if any((args.output / f).exists() for f in ('trajectory.csv', 'summary.json')):
        parser.error('choose an unused output directory')
    client = carla.Client(args.host, args.port)
    client.set_timeout(45)
    world = client.get_world()
    if world.get_map().name.rsplit('/', 1)[-1] != TOWN:
        world = client.load_world(TOWN)
    original, settings = world.get_settings(), world.get_settings()
    settings.synchronous_mode = True
    settings.fixed_delta_seconds = DT
    settings.substepping = True
    settings.max_substep_delta_time = .01
    settings.max_substeps = 4
    settings.no_rendering_mode = True
    scene = Journey(client, world, not args.no_warning, policy)
    try:
        world.apply_settings(settings)
        scene.setup()
        with (args.output / 'trajectory.csv').open('w', newline='') as stream:
            writer = csv.writer(stream)
            writer.writerow('frame time_s actor_id phase s_m y_m z_m roll_deg speed_m_s'.split())
            report = scene.run_journey(writer, args.max_seconds)
        report['policy'] = args.policy or 'reference'
        (args.output / 'summary.json').write_text(json.dumps(report, indent=2, allow_nan=False) + '\n')
        print(json.dumps(report), flush=True)
    finally:
        try:
            scene.close()
        finally:
            world.apply_settings(original)


if __name__ == '__main__':
    main()
