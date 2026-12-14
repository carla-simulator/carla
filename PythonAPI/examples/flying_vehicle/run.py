#!/usr/bin/env python3

# This work is licensed under the terms of the MIT license.
# For a copy, see <https://opensource.org/licenses/MIT>.

"""Run a fly-over on a selected map or the full Town03 driving and wall-pass episode."""

import argparse
import csv
import json
import math
from importlib import import_module
from pathlib import Path
from typing import Optional

import carla

from maneuvers import (
    CAR_MODEL, DT, EGO_MODEL, GAP_M, TOWN, WAIT_S, FlightController, Road,
    WallContactError, WallPassController, dot, ground_control, limit,
    smoothstep, steer_control, wrapped_degrees,
)
from policy import Maneuver, Observation, Policy, PolicyAction, RoadObject


RIGHT_LANE, START_OFFSET, WALL_S, END_S, LANDING_MARGIN_M = 3.5, -6.0, 74.0, 125.0, 1.35
FLY_OVER_END_S = 44
LEAD_START, LEAD_SPEED, BRAKE_TIME = 10.8, 2.25, 1.5

QUEUE_SPEC = (
    (24.0, 47.0, 2.35, '217,219,224'), (33.0, 54.0, 2.50, '59,92,124'),
    (44.0, 61.0, 2.70, '204,215,224'), (57.0, 68.0, 3.00, '67,104,126'),
)
ONCOMING_MODELS = (
    ('vehicle.nissan.patrol', '191,201,213'), (CAR_MODEL, '45,88,142'),
    ('vehicle.nissan.patrol', '224,230,232'), ('vehicle.ue4.audi.tt', '81,104,118'),
    ('vehicle.dodge.charger', '145,53,46'),
)
DEBRIS_CONES = ((3.65, -1.60), (12.5, -0.75), (13.7, -1.42), (16.1, -1.65), (18.1, -1.65))
CLOSURE_CONES = ((58.8, 1.50), (62.2, 1.35), (66.8, 1.40), (71.5, 1.40), (75.6, 1.42), (78.0, 1.42))


class ReferencePolicy:  # pylint: disable=too-few-public-methods
    """Built-in reference policy implementing the public Observation contract."""

    def __init__(self, fly_over_only=False):
        self.phase = 'FOLLOW' if fly_over_only else 'AVOID_DEBRIS'
        self.yield_frames = 0
        self._active = None
        self._marks = {}

    @staticmethod
    def _scene_objects(obs: Observation):
        obstacle = next(o for o in obs.objects if o.type_id == 'vehicle.sprinter.mercedes' and o.rear_s_m < 30.0)
        passing = next(o for o in obs.objects if o.type_id == 'vehicle.nissan.patrol' and o.right_y_m > 0.0)
        lead = next(o for o in obs.objects if o.type_id == CAR_MODEL and o.left_y_m > 2.0)
        return obstacle, passing, lead.rear_s_m - obs.s_m - obs.lead_gap_m

    def _avoid_and_merge(self, obs: Observation) -> carla.VehicleControl:
        obstacle, passing, half_length = self._scene_objects(obs)
        gap = obstacle.rear_s_m - (obs.s_m + half_length)
        target_y, target_v = 0.0, 4.0
        if self.phase == 'AVOID_DEBRIS':
            target_y, target_v = 0.58, 2.75
            if obs.s_m > 2.15:
                self.phase = 'YIELD'
        if self.phase == 'YIELD':
            target_y, target_v = 0.58, 1.35 if gap > 4.65 else 0.0
            other_s = 0.5 * (passing.rear_s_m + passing.front_s_m)
            other_y = 0.5 * (passing.left_y_m + passing.right_y_m)
            if self.yield_frames >= 13 and (other_s - obs.s_m > 7.0 or other_y < 1.1):
                self._marks['merge_s'] = obs.s_m
                self.phase = 'CHANGE_RIGHT'
            else:
                self.yield_frames += 1
        if self.phase in ('CHANGE_RIGHT', 'PASS_OBSTACLE'):
            frac = smoothstep((obs.s_m - self._marks['merge_s'] + 2.1) / 7.9)
            target_y, target_v = 0.58 + (obs.right_lane_y_m - 0.58) * frac, 2.85
            if obs.y_m > 3.10 and self.phase == 'CHANGE_RIGHT':
                self.phase = 'PASS_OBSTACLE'
            if obs.s_m - half_length > obstacle.front_s_m + 0.35 and abs(obs.y_m - obs.right_lane_y_m) < 0.42:
                self.phase = 'FOLLOW'
        return steer_control(obs.route_yaw_deg, obs.ego, obs.y_m - target_y, obs.forward_speed_mps, target_v)

    def _follow(self, obs: Observation) -> PolicyAction:
        if Maneuver.FLY_OVER in obs.available_maneuvers:
            return Maneuver.FLY_OVER
        target_v = limit(0.85 * (obs.lead_gap_m - 4.6) + max(0.0, obs.lead_speed_mps), 0.0, 5.5)
        if obs.lead_gap_m < 5.0 and obs.lead_speed_mps < 0.15:
            target_v = 0.0
        return ground_control(obs.route_yaw_deg, obs.ego, obs.y_m - obs.right_lane_y_m,
                              obs.forward_speed_mps, target_v)

    def _wall_approach(self, obs: Observation) -> PolicyAction:
        if self.phase == 'TOUCHDOWN':
            since = obs.time_s - self._marks['landed_at']
            merge = smoothstep((obs.s_m - self._marks['link_s'] + 3.4) / 6.25) if since > 0.65 else 0.0
            target_y = obs.right_lane_y_m + (obs.wall_approach_y_m - obs.right_lane_y_m) * merge
            target_v = limit(0.85 * (obs.wall_blocker_gap_m - 2.75), 0.0, 2.8)
            if obs.y_m > 5.4 and obs.wall_blocker_gap_m < 6.5:
                self.phase = 'WALL_APPROACH'
            return steer_control(obs.route_yaw_deg, obs.ego, obs.y_m - target_y, obs.forward_speed_mps, target_v)

        speed = max(0.0, obs.forward_speed_mps)
        target_v = limit(0.78 * (obs.wall_blocker_gap_m - 3.55), 0.0, 4.0) if obs.wall_blocker_gap_m > 3.8 else 0.0
        if target_v == 0.0 and speed < 0.18:
            wait_since = self._marks.setdefault('wall_wait_since', obs.time_s)
            self.phase = 'CHECK_GAP'
            if obs.time_s - wait_since > 1.45 and Maneuver.WALL_PASS in obs.available_maneuvers:
                return Maneuver.WALL_PASS
        return ground_control(obs.route_yaw_deg, obs.ego, obs.y_m - obs.wall_approach_y_m, speed, target_v)

    def _depart(self, obs: Observation) -> carla.VehicleControl:
        merge = smoothstep((obs.s_m - self._marks['depart_s']) / 8.0)
        target_y = obs.wall_approach_y_m + (obs.right_lane_y_m - obs.wall_approach_y_m) * merge
        if merge == 1.0 and abs(obs.y_m - obs.right_lane_y_m) < 0.3:
            self.phase = 'CRUISE'
        return steer_control(obs.route_yaw_deg, obs.ego, obs.y_m - target_y,
                             obs.forward_speed_mps, 2.7 + 1.7 * merge)

    def __call__(self, obs: Observation) -> PolicyAction:
        """Select a ground control or maneuver request for the current tick."""
        if obs.active_maneuver is not None:
            self._active = obs.active_maneuver
            return carla.VehicleControl()
        if self._active is Maneuver.FLY_OVER:
            self._marks.update(link_s=obs.s_m, landed_at=obs.time_s)
            self.phase = 'CRUISE' if obs.wall_blocker_gap_m is None else 'TOUCHDOWN'
            self._active = None
        elif self._active is Maneuver.WALL_PASS:
            self._marks['depart_s'] = obs.s_m
            self.phase, self._active = 'DEPART', None

        if self.phase in ('AVOID_DEBRIS', 'YIELD', 'CHANGE_RIGHT', 'PASS_OBSTACLE'):
            return self._avoid_and_merge(obs)
        if self.phase == 'FOLLOW':
            return self._follow(obs)
        if obs.wall_blocker_gap_m is None:
            return ground_control(obs.route_yaw_deg, obs.ego, obs.y_m - obs.right_lane_y_m,
                                  obs.forward_speed_mps, 3.0)
        if self.phase in ('TOUCHDOWN', 'WALL_APPROACH', 'CHECK_GAP'):
            return self._wall_approach(obs)
        return self._depart(obs)


class _Traffic:  # pylint: disable=too-many-instance-attributes
    """Manage scripted vehicles, work-zone props, and opposing traffic."""

    def __init__(self, world, road, warning_enabled, brake_at):
        self.world = world
        self.road = road
        self.warning_enabled = warning_enabled
        self.brake_at = brake_at
        self.stop_s = LEAD_START + LEAD_SPEED * (brake_at + BRAKE_TIME / 2.0)
        self.actors = []
        self.lifts = {}
        self.oncoming_route = []
        self.ego = self.obstacle = self.lead = self.passing = self.wall_van = None
        self.queue, self.oncoming, self.case_blockers = [], [], []
        self.warning_actor = None
        self.lead_braking = self.hazards = False

    def spawn(self, name, location, rotation=None, color=None):
        """Spawn an actor at the requested world pose and track it."""
        blueprint = self.world.get_blueprint_library().find(name)
        if color is not None and blueprint.has_attribute('color'):
            blueprint.set_attribute('color', color)
        actor = self.world.spawn_actor(blueprint, carla.Transform(location, rotation or self.road.rotation))
        self.actors.append(actor)
        return actor

    def setup_vehicles(self, wall):
        """Spawn ego, blockers, queued cars, and opposing traffic."""
        start_y = 0.29 if wall else RIGHT_LANE
        self.ego = self.spawn(EGO_MODEL, self.road.place(0.0, start_y), color='230,15,208')
        self.lead = self.spawn(CAR_MODEL, self.road.place(LEAD_START, RIGHT_LANE), color='230,145,30')
        self.case_blockers = [self.lead]
        if not wall:
            return self.ego
        self.obstacle = self.spawn('vehicle.sprinter.mercedes', self.road.place(17.0, 0.0), color='211,167,98')
        self.passing = self.spawn('vehicle.nissan.patrol', self.road.place(-6.9, RIGHT_LANE), color='28,95,176')
        wall.measure_corridor(WALL_S, WALL_S - 12.0, WALL_S + 7.0)
        self.wall_van = self.spawn('vehicle.sprinter.mercedes', self.road.place(WALL_S, 5.0),
                                   rotation=carla.Rotation(yaw=self.road.rotation.yaw + 54.0), color='224,155,38')
        lights = carla.VehicleLightState
        self.wall_van.set_light_state(lights(lights.LeftBlinker | lights.RightBlinker))
        self.queue = [(self.spawn(CAR_MODEL, self.road.place(s, 0.0), color=c), s, stop, v)
                      for s, stop, v, c in QUEUE_SPEC]
        self.oncoming = self._setup_oncoming()
        return self.ego

    def _setup_oncoming(self):
        waypoint = self.world.get_map().get_waypoint(self.road.place(150.0, -6.9))
        route = [waypoint.transform]
        for _ in range(365):
            choices = waypoint.next(2.0)
            if not choices:
                break
            expected_s = self.road.project(waypoint.transform.location)[0] - 2.0
            waypoint = min(choices, key=lambda wp, ts=expected_s: abs(self.road.project(wp.transform.location)[0] - ts))
            route.append(waypoint.transform)
        if len(route) < 341:
            raise RuntimeError('Opposing route is too short for continuous traffic')
        self.oncoming_route = route
        actors = []
        for idx, step in enumerate(range(3, 131, 8)):
            pose = route[step]
            s, y = self.road.project(pose.location)
            model, color = ONCOMING_MODELS[idx % len(ONCOMING_MODELS)]
            lift = pose.location.z - self.road.origin.z + 0.34
            actors.append((self.spawn(model, self.road.place(s, y, lift), rotation=pose.rotation, color=color), step))
        return actors

    def freeze_and_add_props(self):
        """Record settled heights, disable NPC physics, and spawn props."""
        self.lifts = {a.id: a.get_location().z - self.road.origin.z
                      for a in self.actors if isinstance(a, carla.Vehicle)}
        for actor in self.actors:
            if actor.id != self.ego.id and isinstance(actor, carla.Vehicle):
                actor.set_simulate_physics(False)
        if self.wall_van is None:
            return
        for s, y in DEBRIS_CONES:
            self.spawn('static.prop.trafficcone01', self.road.place(s, y, -0.245))
        across = carla.Rotation(yaw=self.road.rotation.yaw + 90.0)
        self.spawn('static.prop.streetbarrier', self.road.place(WALL_S - 1.2, -0.6, -0.24), rotation=across)
        self.spawn('static.prop.streetbarrier', self.road.place(WALL_S - 1.2, 0.95, -0.24), rotation=across)
        self.spawn('static.prop.warningconstruction', self.road.place(WALL_S - 14.5, -1.45, -0.23))
        for s, y in CLOSURE_CONES:
            self.spawn('static.prop.trafficcone01', self.road.place(s, y, -0.245))

    @staticmethod
    def _queue_position(now, start, stop, speed):
        travel = max(0.0, now) * speed
        brake = stop - start - 3.5
        if travel > brake:
            progress = limit((travel - brake) / 7.0, 0.0, 1.0)
            travel = brake + 3.5 * (2.0 * progress - progress * progress)
        return start + travel

    def _update_lead_events(self, now, ratio):
        if 0.0 < ratio < 1.0 and not self.lead_braking:
            self.lead_braking = True
            self.lead.set_light_state(carla.VehicleLightState.Brake)
        if ratio >= 1.0 and not self.hazards:
            self.hazards = True
            lights = carla.VehicleLightState
            self.lead.set_light_state(lights(lights.LeftBlinker | lights.RightBlinker))
        if self.warning_enabled and self.warning_actor is None and now >= self.brake_at + BRAKE_TIME + 1.1:
            self.warning_actor = self.spawn(
                'static.prop.warningaccident',
                self.road.place(self.stop_s - 3.35, RIGHT_LANE + 0.35, -0.23),
                rotation=carla.Rotation(yaw=self.road.rotation.yaw + 180.0),
            )
            self.case_blockers.append(self.warning_actor)

    def _oncoming_commands(self, now):
        commands = []
        route_z = self.road.origin.z
        max_idx = len(self.oncoming_route) - 1.001
        for actor, start_index in self.oncoming:
            index = min(start_index + 3.05 * now, max_idx)
            lower, blend = int(index), index - int(index)
            wp_a, wp_b = self.oncoming_route[lower:lower + 2]
            loc = wp_a.location + (wp_b.location - wp_a.location) * blend
            loc.z += self.lifts[actor.id] + route_z - self.oncoming_route[start_index].location.z
            rot = carla.Rotation(
                pitch=wp_a.rotation.pitch + (wp_b.rotation.pitch - wp_a.rotation.pitch) * blend,
                yaw=wp_a.rotation.yaw + wrapped_degrees(wp_b.rotation.yaw - wp_a.rotation.yaw) * blend,
            )
            commands.append(carla.command.ApplyTransform(
                actor.id, carla.Transform(carla.Location(loc.x, loc.y, loc.z), rot)))
        return commands

    def _adjacent_traffic(self, now, lead_s):
        merge_done_at = (30.0 + 6.7 - LEAD_START) / LEAD_SPEED
        passing_s = (min(-6.9 + 6.8 * now, lead_s - 6.7) if now < merge_done_at
                     else self._queue_position(now - merge_done_at, 30.0, 40.0, LEAD_SPEED))
        passing_y = RIGHT_LANE * (1.0 - smoothstep((passing_s - 22.4) / 7.3))
        yield self.passing, passing_s, passing_y
        for actor, start, stop, speed in self.queue:
            yield actor, self._queue_position(now, start, stop, speed), 0.0

    def step(self, now):
        """Build ApplyTransform commands for scripted traffic at ``now``."""
        ratio = limit((now - self.brake_at) / BRAKE_TIME, 0.0, 1.0)
        lead_s = LEAD_START + LEAD_SPEED * (min(now, self.brake_at) + BRAKE_TIME * (ratio - 0.5 * ratio * ratio))
        self._update_lead_events(now, ratio)
        same_dir = [(self.lead, lead_s, RIGHT_LANE)]
        if self.passing:
            same_dir.extend(self._adjacent_traffic(now, lead_s))
        commands = [
            carla.command.ApplyTransform(
                actor.id, carla.Transform(self.road.place(s, y, self.lifts[actor.id]), self.road.rotation))
            for actor, s, y in same_dir
        ]
        commands.extend(self._oncoming_commands(now))
        return commands


class JourneyScenario:  # pylint: disable=too-many-instance-attributes
    """Orchestrate the route, policy loop, checks, and cleanup."""

    def __init__(self, client, world, warning_enabled, policy: Optional[Policy] = None, fly_over_only=False):
        self.client = client
        self.world = world
        if fly_over_only:
            # Both routes track the lead vehicle at y = RIGHT_LANE.
            self.road = Road.find_straight_lane(world.get_map(), FLY_OVER_END_S).shifted(y=-RIGHT_LANE)
            self.wall = None
        else:
            self.road = Road.from_world(world, start_offset=START_OFFSET)
            self.wall = WallPassController(world, self.road)
        self.is_reference = policy is None
        self.policy = ReferencePolicy(fly_over_only) if self.is_reference else policy
        self.traffic = _Traffic(world, self.road, warning_enabled, brake_at=9.0 if fly_over_only else 18.4)
        self.ego = self.flight = self.obstacle_box = None
        self.base_z = self.half_length = 0.0
        self.collision_sensor, self.collisions = None, []
        self.last_lead_s = self.parked_since = self.active_maneuver = None
        self.phase = self.policy.phase if self.is_reference else 'ROAD'
        self.transitions = [(0.0, self.phase)]
        self.rejected = {m.value: 0 for m in Maneuver}
        self.completed = []
        self.lane_clearance = self.wall_clearance = math.inf
        self.roof_clearance = {}
        self.followed_seconds = self.max_roll = self.max_height = 0.0

    def _switch(self, now, phase):
        if phase != self.phase:
            self.transitions.append((round(now, 3), phase))
            self.phase = phase

    def setup(self):
        """Spawn actors, settle physics, measure wall clearance, attach sensor."""
        self.ego = self.traffic.setup_vehicles(self.wall)
        for actor in self.traffic.actors:
            if isinstance(actor, carla.Vehicle):
                actor.apply_control(carla.VehicleControl(hand_brake=True))
        for _ in range(32):
            self.world.tick()

        if self.wall:
            self._setup_wall()
        self.base_z = self.ego.get_location().z
        self.half_length = self.ego.bounding_box.extent.x
        self.flight = FlightController(
            self.road.shifted(y=RIGHT_LANE), self.ego, self.base_z, self.ego.get_physics_control().mass
        )
        self.traffic.freeze_and_add_props()
        self.world.tick()
        bp = self.world.get_blueprint_library().find('sensor.other.collision')
        self.collision_sensor = self.world.spawn_actor(bp, carla.Transform(), attach_to=self.ego)
        self.traffic.actors.append(self.collision_sensor)
        self.collision_sensor.listen(
            lambda e: self.collisions.append((e.frame, e.other_actor.id, e.other_actor.type_id)))
        print(f'Route: lead stop {self.traffic.stop_s:.1f} m', flush=True)

    def _setup_wall(self):
        # Position the settled van so its outer corner leaves exactly GAP_M.
        van = self.traffic.wall_van
        pose = van.get_transform()
        loc = pose.location + self.road.right * (self.wall.wall_y(WALL_S) - GAP_M - self.road.box(van)[3])
        van.set_simulate_physics(False)
        van.set_transform(carla.Transform(carla.Location(loc.x, loc.y, loc.z), pose.rotation))
        self.world.tick()

        self.obstacle_box = self.road.box(self.traffic.obstacle)
        self.wall.fit_ego(self.ego, van, WALL_S)
        travel_lane = self.world.get_map().get_waypoint(self.road.place(WALL_S, RIGHT_LANE), False)
        if travel_lane is None or not self.wall.blocker[2] < RIGHT_LANE < self.wall.blocker[3]:
            raise RuntimeError('The diagonal van must block the actual driving lane')

        print(f'Wall van {WALL_S:.1f} m, '
              f'wall gap {self.wall.gap:.2f} m, lean {self.wall.angle} deg', flush=True)

    def _available_maneuvers(self, obs, target):
        heading_err = abs(wrapped_degrees(obs.ego.rotation.yaw - obs.route_yaw_deg))
        upright = abs(obs.ego.rotation.roll) < 8.0 and abs(obs.ego.location.z - self.base_z) < 0.25
        speed = obs.velocity.length()
        waiting = (upright and heading_err < 10.0 and abs(obs.y_m - RIGHT_LANE) < 0.45
                   and speed < 0.26 and abs(obs.lead_speed_mps) < 0.15 and 3.1 < obs.lead_gap_m < 5.5)
        if not waiting:
            self.parked_since = None
        elif self.parked_since is None:
            self.parked_since = obs.time_s

        ready = []
        if waiting and obs.time_s - self.parked_since >= WAIT_S:
            vehicles = [o for o in obs.objects if o.type_id.startswith('vehicle.')]
            adjacent_blocked = any(o.left_y_m < 1.15 and o.right_y_m > -1.15
                                   and o.front_s_m >= obs.s_m - 5.0 and o.rear_s_m <= target for o in vehicles)
            margin = self.half_length + 0.25
            landing_clear = not any(o.left_y_m < RIGHT_LANE + 1.15 and o.right_y_m > RIGHT_LANE - 1.15
                                    and o.rear_s_m < target + margin and o.front_s_m > target - margin
                                    for o in vehicles)
            if (self.wall is None or adjacent_blocked) and landing_clear:
                ready.append(Maneuver.FLY_OVER)
        if self.wall and upright and heading_err < 30.0 and speed < 0.18:
            if 3.0 < obs.wall_blocker_gap_m < 4.6 and 5.3 < obs.y_m < 7.5:
                ready.append(Maneuver.WALL_PASS)
        return tuple(ready)

    def _lead_speed(self):
        lead_s = self.road.project(self.traffic.lead.get_location())[0]
        speed = (lead_s - self.last_lead_s) / DT if self.last_lead_s is not None else 0.0
        self.last_lead_s = lead_s
        return speed

    def _traffic_geometry(self, s):
        actors = [a for a in self.traffic.actors
                  if a.id != self.ego.id and a.type_id.startswith(('vehicle.', 'static.prop.'))]
        boxes = {a.id: self.road.box(a) for a in actors}
        blockers = [boxes[a.id] for a in self.traffic.case_blockers]
        target = max(b[1] for b in blockers) + self.half_length + LANDING_MARGIN_M
        lead_gap = boxes[self.traffic.lead.id][0] - s - self.half_length
        objects = tuple(RoadObject(a.id, a.type_id, *boxes[a.id][:4]) for a in actors)
        return objects, lead_gap, target, max(b[-1] for b in blockers)

    def _observe(self, now, snapshot, ego_snap):
        pose, velocity = ego_snap.get_transform(), ego_snap.get_velocity()
        s, y = self.road.project(pose.location)
        speed = dot(velocity, self.road.forward)
        objects, lead_gap, target, roof = self._traffic_geometry(s)
        wall_gap = self.wall.blocker[0] - s - self.half_length if self.wall else None
        obs = Observation(
            snapshot.frame, now, DT, pose, velocity, ego_snap.get_angular_velocity(),
            s, y, speed, self.road.rotation.yaw, RIGHT_LANE,
            lead_gap, self._lead_speed(), wall_gap, self.wall.lane_y if self.wall else None,
            self.wall.gap if self.wall else None, (), self.active_maneuver, objects,
        )
        if self.active_maneuver is None:
            obs = obs._replace(available_maneuvers=self._available_maneuvers(obs, target))
            if 0.0 < lead_gap < 16.0 and obs.lead_speed_mps > 0.5 and speed > 0.7 and abs(y - RIGHT_LANE) < 0.45:
                self.followed_seconds += DT
        return obs, target, roof

    def _policy_step(self, now, snapshot, ego_snap):
        obs, target, roof = self._observe(now, snapshot, ego_snap)
        action = self.policy(obs)
        if not isinstance(action, (carla.VehicleControl, Maneuver)):
            raise TypeError('A policy must return carla.VehicleControl or Maneuver')

        if self.active_maneuver is None:
            if isinstance(action, carla.VehicleControl):
                self._switch(now, self.policy.phase if self.is_reference else 'ROAD')
                return [carla.command.ApplyVehicleControl(self.ego.id, action)]
            if action not in obs.available_maneuvers:
                self.rejected[action.value] += 1
                return [carla.command.ApplyVehicleControl(self.ego.id, carla.VehicleControl(brake=0.75))]
            self.active_maneuver = action
            if action is Maneuver.WALL_PASS:
                commands = self.wall.begin(now, obs.ego)
                self._switch(now, self.wall.phase)
                return commands
            self.flight.begin(obs.s_m, target, roof, now - self.parked_since)

        maneuver = self.active_maneuver
        if maneuver is Maneuver.FLY_OVER:
            commands, phase = self.flight.step(obs.ego, obs.velocity, obs.angular_velocity)
        else:
            commands, phase = self.wall.step(now)
        if phase == 'DONE':
            self.completed.append(maneuver.value)
            self.active_maneuver = None
            phase = 'ROAD'
        self._switch(now, phase)
        return commands

    def _validate_pose(self, pose, s, y):
        angle = abs(pose.rotation.roll)
        self.max_roll = max(self.max_roll, angle)
        self.max_height = max(self.max_height, pose.location.z - self.base_z)
        if (self.obstacle_box and self.obstacle_box[0] < s + self.half_length
                and s - self.half_length < self.obstacle_box[1]):
            self.lane_clearance = min(self.lane_clearance, self.road.box(self.ego)[2] - self.obstacle_box[3])
        if self.phase == 'WALL_PASS':
            self.wall.verify_split_contact(s, y, pose.location.z, angle)
        wbox = self.wall.blocker if self.wall else None
        if (wbox and (self.is_reference or self.active_maneuver is Maneuver.WALL_PASS)
                and wbox[0] < s + self.half_length and s - self.half_length < wbox[1]):
            low, high, bottom = self.wall.envelope(y, pose.location.z, angle)
            self.wall_clearance = min(self.wall_clearance, low - wbox[3])
            if low - wbox[3] < 0.045 or high > self.wall.wall_y(s) + 0.018 or bottom < self.wall.edge_z - 0.036:
                raise WallContactError(f'Estimated body overlaps the wall passage at {s:.2f} m')
        if self.phase in ('LIFT', 'FLY_OVER', 'LAND'):
            low_z = min(v.z for v in self.ego.bounding_box.get_world_vertices(pose))
            for blocker in self.traffic.case_blockers:
                bbox = self.road.box(blocker)
                if s + self.half_length > bbox[0] and s - self.half_length < bbox[1]:
                    self.roof_clearance[blocker.type_id] = min(
                        self.roof_clearance.get(blocker.type_id, math.inf), low_z - bbox[4]
                    )

    def _check_oncoming(self, snapshot, previous, now):
        moved = 0
        for vehicle, _ in self.traffic.oncoming:
            actor_snap = snapshot.find(vehicle.id)
            if actor_snap is None:
                return moved, ('traffic_route_discontinuity', (vehicle.id, None, now))
            location = actor_snap.get_transform().location
            prior = previous.get(vehicle.id)
            if prior is not None:
                distance = location.distance(prior)
                if distance > 1.0:
                    return moved, ('traffic_route_discontinuity', (vehicle.id, round(distance, 2), now))
                # Expected travel at 6.1 m/s over DT=0.04 s is ~0.244 m/tick.
                if 0.16 < distance < 0.33:
                    moved += 1
            previous[vehicle.id] = location
        return moved, None

    def _build_report(self, outcome, moving_samples):
        status, detail, now, distance_m, frame = outcome
        episode_collisions = [e for e in list(self.collisions) if e[0] <= frame]
        if episode_collisions:
            status, detail = 'collision', episode_collisions[0]
        report = {
            'ego_actor_id': self.ego.id,
            'transitions': self.transitions,
            'status': status,
            'detail': detail,
            'duration_s': round(now + DT, 3),
            'continuous_distance_m': round(distance_m, 3),
            'moving_lead_follow_s': round(self.followed_seconds, 2),
            'stopped_lead_wait_s': None if self.flight.stop_wait_s is None else round(self.flight.stop_wait_s, 2),
            'peak_height_m': round(self.max_height, 3),
            'max_roll_deg': round(self.max_roll, 2),
            'wall_contact_frames': self.wall.contact_frames if self.wall else 0,
            'lane_clearance_m': round(self.lane_clearance, 3) if math.isfinite(self.lane_clearance) else None,
            'wall_clearance_m': round(self.wall_clearance, 3) if math.isfinite(self.wall_clearance) else None,
            'flight_roof_clearance_m': {k: round(g, 3) for k, g in self.roof_clearance.items()},
            'warning_prop': self.traffic.warning_actor.type_id if self.traffic.warning_actor else None,
            'opposing_traffic_vehicles': len(self.traffic.oncoming),
            'opposing_moving_samples': moving_samples,
            'queued_vehicles': len(self.traffic.queue) + 1 if self.wall else 0,
            'wall_blocker_y_range': [round(v, 3) for v in self.wall.blocker[2:4]] if self.wall else None,
            'wall_gap_m': round(self.wall.gap, 3) if self.wall else None,
            'collisions': len(episode_collisions),
        }
        if self.is_reference:
            valid = (status == 'route_complete' and self.followed_seconds >= 6.0
                     and (self.flight.stop_wait_s or 0.0) >= WAIT_S and self.max_height > 2.0
                     and min(self.roof_clearance.values(), default=0.0) > 0.25)
            if self.wall:
                valid = (valid and self.policy.yield_frames >= 13 and self.max_roll > 70.0
                         and 0.18 < self.lane_clearance < math.inf and 0.045 <= self.wall_clearance < math.inf
                         and moving_samples > 0.90 * len(self.traffic.oncoming) * round(now / DT)
                         and self.wall.contact_frames > 0)
            else:
                valid = valid and self.completed == [Maneuver.FLY_OVER.value] and CAR_MODEL in self.roof_clearance
            report['reference_validated'] = valid
        else:
            report.update(completed_maneuvers=self.completed, rejected_requests=self.rejected)
        return report

    def _apply_batch(self, commands):
        for response in self.client.apply_batch_sync(commands, False):
            if response.error:
                raise RuntimeError(response.error)

    def _step_tick(self, now, tracker, render):
        snapshot = self.world.get_snapshot()
        actor = snapshot.find(self.ego.id)
        if actor is None:
            raise RuntimeError('Ego disappeared mid-episode')
        self._apply_batch(self._policy_step(now, snapshot, actor) + self.traffic.step(now))

        frame = self.world.tick()
        snapshot = self.world.get_snapshot()
        actor = snapshot.find(self.ego.id)
        if actor is None:
            raise RuntimeError('Ego disappeared mid-episode')
        moved, error = self._check_oncoming(snapshot, tracker['traffic'], now)
        tracker['moving'] += moved
        pose = actor.get_transform()
        if render:
            self.world.get_spectator().set_transform(carla.Transform(
                pose.location - self.road.forward * 9.0 + carla.Location(z=4.5),
                carla.Rotation(pitch=-18.0, yaw=self.road.rotation.yaw),
            ))
        s, y = self.road.project(pose.location)
        if error is None:
            try:
                self._validate_pose(pose, s, y)
            except WallContactError as wall_err:
                error = ('wall_contact_failure', str(wall_err))
        speed = (max(0.0, (s - tracker['s']) / DT) if self.phase in ('LEAN_IN', 'WALL_PASS', 'LEVEL_OUT')
                 else actor.get_velocity().length())
        tracker['s'] = s
        return frame, y, error, (
            frame, round(now + DT, 3), actor.id, self.phase, s, y, pose.location.z, pose.rotation.roll, speed
        )

    def run(self, writer, max_seconds=85.0, render=False):
        """Run synchronous policy ticks and return the episode summary."""
        start = self.world.get_snapshot().timestamp.elapsed_seconds
        tracker = {'s': 0.0, 'traffic': {}, 'moving': 0}
        status, detail = 'timeout', None
        logged, now, frame = 0, 0.0, 0

        # Avoid an extra tick when division rounds just above an integer.
        for _ in range(math.ceil(math.nextafter(max_seconds / DT, 0.0))):
            now = self.world.get_snapshot().timestamp.elapsed_seconds - start
            frame, y, error, row = self._step_tick(now, tracker, render)
            writer.writerow(row)
            if self.collisions:
                status, detail = 'collision', self.collisions[0]
                break
            if error is not None:
                status, detail = error
                break
            if (tracker['s'] >= (END_S if self.wall else FLY_OVER_END_S) and abs(y - RIGHT_LANE) < 0.35
                    and self.phase in ('CRUISE', 'ROAD') and self.active_maneuver is None):
                status = 'route_complete'
                break
            if len(self.transitions) != logged:
                logged = len(self.transitions)
                print(f't={now:5.2f}  s={tracker["s"]:5.2f}  {self.phase}', flush=True)
        return self._build_report((status, detail, now, tracker['s'], frame), tracker['moving'])

    def close(self):
        """Stop sensors and destroy every actor spawned by the scenario."""
        try:
            if self.collision_sensor is not None:
                self.collision_sensor.stop()
        finally:
            if self.traffic.actors:
                self._apply_batch([carla.command.DestroyActor(a.id) for a in reversed(self.traffic.actors)])
                if self.world.get_settings().synchronous_mode:
                    self.world.tick()


def load_policy(spec):
    """Load a callable from a ``module:callable`` import specification."""
    module, separator, name = spec.partition(':')
    if not separator or not module or not name:
        raise ValueError('use module:callable')
    policy = getattr(import_module(module), name)
    if not callable(policy):
        raise ValueError(f'{spec} is not callable')
    return policy


def parse_args():
    """Parse and validate command-line arguments."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True,
                        help='Unused output directory for trajectory.csv and summary.json')
    parser.add_argument('--host', default='127.0.0.1', help='CARLA server host (default: 127.0.0.1)')
    parser.add_argument('--port', type=int, default=2000, help='CARLA RPC port (default: 2000)')
    parser.add_argument('--map', metavar='NAME',
                        help='Fly over a stopped car on this map (e.g. Town10HD_Opt). Omit for the Town03_Opt journey')
    parser.add_argument('--policy', metavar='MODULE:CALLABLE', help='Evaluate a Python policy on this route')
    parser.add_argument('--max-seconds', type=float, default=85.0, help='Simulation time limit (default: 85)')
    parser.add_argument('--no-warning', action='store_true', help='Disable the accident warning prop')
    parser.add_argument('--render', action='store_true', help='Enable rendering and follow ego with spectator')
    args = parser.parse_args()
    if args.map is not None and (not args.map.strip() or '/' in args.map):
        parser.error('--map requires a map name such as Town10HD_Opt')
    if not math.isfinite(args.max_seconds) or args.max_seconds < DT:
        parser.error(f'--max-seconds must be finite and at least {DT}')
    try:
        policy = load_policy(args.policy) if args.policy is not None else None
    except (ValueError, ImportError, AttributeError) as error:
        parser.error(f'cannot load policy {args.policy}: {error}')
    if any((args.output / f).exists() for f in ('trajectory.csv', 'summary.json')):
        parser.error('choose an unused output directory')
    return args, policy


def main():
    """Run the selected flying-vehicle policy episode."""
    args, policy = parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    client = carla.Client(args.host, args.port)
    client.set_timeout(120.0)
    town = args.map or TOWN
    world = client.get_world()
    # Content packs can nest a map below several directories.
    if Path(world.get_map().name).name != town:
        world = client.load_world(town)
        if Path(world.get_map().name).name != town:
            raise RuntimeError(f'Failed to load {town}')
    original, settings = world.get_settings(), world.get_settings()
    settings.synchronous_mode = True
    settings.fixed_delta_seconds = DT
    settings.substepping = True
    settings.max_substep_delta_time = 0.01
    settings.max_substeps = 4
    settings.no_rendering_mode = not args.render

    scene = JourneyScenario(client, world, not args.no_warning, policy, fly_over_only=args.map is not None)
    try:
        world.apply_settings(settings)
        scene.setup()
        with (args.output / 'trajectory.csv').open('w', newline='', encoding='utf-8') as stream:
            writer = csv.writer(stream)
            writer.writerow('frame time_s actor_id phase s_m y_m z_m roll_deg speed_m_s'.split())
            report = scene.run(writer, args.max_seconds, render=args.render)
        report['policy'] = args.policy or 'reference'
        report['map'] = town
        report['scenario'] = 'fly_over' if args.map else 'journey'
        (args.output / 'summary.json').write_text(
            json.dumps(report, indent=2, allow_nan=False) + '\n', encoding='utf-8'
        )
        print(json.dumps(report), flush=True)
        if policy is None and not report['reference_validated']:
            raise RuntimeError('Reference run failed validation; see summary.json')
    finally:
        try:
            scene.close()
        finally:
            world.apply_settings(original)


if __name__ == '__main__':
    main()
