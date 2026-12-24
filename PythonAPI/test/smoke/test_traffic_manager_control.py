# Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma de
# Barcelona (UAB).
#
# This work is licensed under the terms of the MIT license.
# For a copy, see <https://opensource.org/licenses/MIT>.

"""Smoke tests for the Traffic Manager control loop: pull-away and cornering
comfort (synchronous, for an exact sampling period), automatic vehicle lights
(asynchronous, the only mode where the cached light states are paced) and the
lane change settings made from a second process.
"""

import math
import subprocess
import sys
import textwrap
import time

from . import SmokeTest, SyncSmokeTest

import carla


# 0.2 s at 0.05 s ticks: smooths suspension blips, still well inside a pull-away.
ACCELERATION_WINDOW_TICKS = 4

# m/s2. Unshaped pull-aways reached 8.4. Shaped ones peaked near 2.9 at the old
# 30 km/h default; since #9957 the TM targets the OpenDRIVE limits, and on
# Town10 they peak at 4.5-4.8, as the reference may lead the vehicle by a fixed
# fraction of the higher target.
MAX_PULL_AWAY_ACCELERATION = 5.5

# m/s2 at the 99th percentile; the limiter targets 3.0 and four-wheeled vehicles
# measure 3.3-3.8 on Town10. Bicycles wobbling on straights pushed the fleet's
# p99 to 4.4 locally (5.4 in CI), so the cornering test leaves two-wheelers out.
MAX_CORNERING_ACCELERATION = 5.0

# Fixed so that a failing fleet can be replayed.
CORNERING_TM_SEED = 1

# m/s. Catches a collapsed path speed limit, which would pass the bounds above.
MIN_FLEET_MEAN_SPEED = 2.0

# Bits VehicleLightStage does not manage; the "state unknown" sentinel sets them.
UNMANAGED_LIGHTS = (
    int(carla.VehicleLightState.Reverse) |
    int(carla.VehicleLightState.Interior) |
    int(carla.VehicleLightState.Special1) |
    int(carla.VehicleLightState.Special2))

MANAGED_LIGHTS = (
    int(carla.VehicleLightState.Position) |
    int(carla.VehicleLightState.LowBeam) |
    int(carla.VehicleLightState.HighBeam) |
    int(carla.VehicleLightState.Brake) |
    int(carla.VehicleLightState.RightBlinker) |
    int(carla.VehicleLightState.LeftBlinker) |
    int(carla.VehicleLightState.Fog))

# Only the process that creates the Traffic Manager calls it directly; any other
# one reaches it through RPC, so these calls have to come from a second process.
REMOTE_LANE_SETTINGS_SCRIPT = textwrap.dedent("""
    import sys
    import carla
    client = carla.Client(sys.argv[1], int(sys.argv[2]))
    client.set_timeout(60.0)
    actor = client.get_world().get_actor(int(sys.argv[4]))
    tm = client.get_trafficmanager(int(sys.argv[3]))
    failed = []
    for name in ("keep_slow_lane_rule_percentage",
                 "random_left_lanechange_percentage",
                 "random_right_lanechange_percentage"):
        try:
            getattr(tm, name)(actor, 50.0)
        except Exception as error:
            failed.append("{}: {}".format(name, error))
    sys.exit("\\n".join(failed) or 0)
""")


def _magnitude(vector):
    return math.sqrt(vector.x * vector.x + vector.y * vector.y + vector.z * vector.z)


def _forward_speed(actor_snapshot):
    velocity = actor_snapshot.get_velocity()
    forward = actor_snapshot.get_transform().get_forward_vector()
    return velocity.x * forward.x + velocity.y * forward.y + velocity.z * forward.z


def _lateral_acceleration(actor_snapshot):
    yaw_rate = math.radians(actor_snapshot.get_angular_velocity().z)
    return abs(_magnitude(actor_snapshot.get_velocity()) * yaw_rate)


def _percentile(samples, fraction):
    ordered = sorted(samples)
    index = min(len(ordered) - 1, int(fraction * len(ordered)))
    return ordered[index]


class TestTrafficManagerComfort(SyncSmokeTest):

    def setUp(self):
        super(TestTrafficManagerComfort, self).setUp()
        self.tm = self.client.get_trafficmanager()
        self.tm.set_synchronous_mode(True)
        self.tm_port = self.tm.get_port()
        self.spawned = []

    def tearDown(self):
        for actor in self.spawned:
            try:
                actor.set_autopilot(False, self.tm_port)
                actor.destroy()
            except Exception:
                pass
        self.spawned = []
        try:
            self.tm.set_synchronous_mode(False)
            # Release the port: the next test acquires the same default TM, and
            # a live one surviving the world reload below crashes the client.
            self.tm.shut_down()
        except Exception:
            pass
        self.tm = None
        # The packaged build only ships Town10HD_Opt, not the base class's Town03.
        self.world.apply_settings(self.settings)
        self.world.tick()
        self.settings = None
        self.load_world("Town10HD_Opt")
        self.world = None
        self.client = None

    def _spawn(self, count, number_of_wheels=None):
        bp_lib = self.world.get_blueprint_library()
        vehicle_bps = self.filter_vehicles_for_old_towns(list(bp_lib.filter("vehicle.*")))
        if number_of_wheels is not None:
            # The library is a hash map: sort so each spawn point gets the same vehicle every run.
            vehicle_bps = sorted(
                (bp for bp in vehicle_bps
                 if int(bp.get_attribute("number_of_wheels")) == number_of_wheels),
                key=lambda bp: bp.id)
        spawn_points = self.world.get_map().get_spawn_points()
        for index in range(min(count, len(spawn_points))):
            actor = self.world.try_spawn_actor(
                vehicle_bps[index % len(vehicle_bps)], spawn_points[index])
            if actor is not None:
                self.spawned.append(actor)
        return self.spawned

    def _settle(self, ticks):
        # Hold spawned vehicles on the handbrake so the landing is not
        # measured as a pull-away.
        for actor in self.spawned:
            actor.apply_control(carla.VehicleControl(hand_brake=True))
        for _ in range(ticks):
            self.world.tick()

    def test_pull_away_from_rest_is_comfortable(self):
        vehicles = self._spawn(20)
        self.assertGreater(len(vehicles), 0)
        self._settle(20)

        for actor in vehicles:
            actor.set_autopilot(True, self.tm_port)
        # The first cycle after registration issues no control.
        for _ in range(5):
            self.world.tick()

        delta_seconds = 0.05
        history = {actor.id: [] for actor in vehicles}
        peak_acceleration = 0.0
        worst_actor = None
        for _ in range(240):
            self.world.tick()
            snapshot = self.world.get_snapshot()
            for actor in vehicles:
                actor_snapshot = snapshot.find(actor.id)
                if actor_snapshot is None:
                    continue
                speeds = history[actor.id]
                speeds.append(_forward_speed(actor_snapshot))
                if len(speeds) <= ACCELERATION_WINDOW_TICKS:
                    continue
                acceleration = (
                    (speeds[-1] - speeds[-1 - ACCELERATION_WINDOW_TICKS]) /
                    (ACCELERATION_WINDOW_TICKS * delta_seconds))
                if acceleration > peak_acceleration:
                    peak_acceleration = acceleration
                    worst_actor = actor.type_id

        self.assertLess(
            peak_acceleration, MAX_PULL_AWAY_ACCELERATION,
            "peak longitudinal acceleration {:.2f} m/s2 on {}; the reference "
            "shaper and the launch ramp should keep a pull-away near "
            "COMFORT_ACCELERATION".format(peak_acceleration, worst_actor))

    def test_cornering_is_comfortable_without_stalling_traffic(self):
        self.tm.set_random_device_seed(CORNERING_TM_SEED)
        vehicles = self._spawn(20, number_of_wheels=4)
        self.assertGreater(len(vehicles), 0)
        self._settle(20)

        for actor in vehicles:
            actor.set_autopilot(True, self.tm_port)
        for _ in range(5):
            self.world.tick()

        lateral_accelerations = []
        speeds = []
        for _ in range(600):
            self.world.tick()
            snapshot = self.world.get_snapshot()
            for actor in vehicles:
                actor_snapshot = snapshot.find(actor.id)
                if actor_snapshot is None:
                    continue
                lateral_accelerations.append(_lateral_acceleration(actor_snapshot))
                speeds.append(_magnitude(actor_snapshot.get_velocity()))

        self.assertGreater(len(lateral_accelerations), 0)
        p99 = _percentile(lateral_accelerations, 0.99)
        self.assertLess(
            p99, MAX_CORNERING_ACCELERATION,
            "lateral acceleration at the 99th percentile is {:.2f} m/s2; the "
            "turn speed limiter should keep corners near "
            "LATERAL_COMFORT_ACCELERATION".format(p99))

        mean_speed = sum(speeds) / len(speeds)
        self.assertGreater(
            mean_speed, MIN_FLEET_MEAN_SPEED,
            "the fleet averaged {:.2f} m/s; the turn speed limiter should slow "
            "traffic for corners, not stop it".format(mean_speed))


class TestTrafficManagerVehicleLights(SmokeTest):
    """Asynchronous mode, the only one where the cached light states are paced."""

    def setUp(self):
        super(TestTrafficManagerVehicleLights, self).setUp()
        self.tm = self.client.get_trafficmanager()
        self.tm_port = self.tm.get_port()
        self.spawned = []

    def tearDown(self):
        for actor in self.spawned:
            try:
                actor.set_autopilot(False, self.tm_port)
                actor.destroy()
            except Exception:
                pass
        self.spawned = []
        try:
            # Release the port, as TestTrafficManagerComfort does: a live TM
            # surviving the world reload below crashes the client.
            self.tm.shut_down()
        except Exception:
            pass
        self.tm = None
        self.load_world("Town10HD_Opt")
        self.world = None
        self.client = None

    def _spawn_one(self, spawn_point, blueprint):
        actor = self.world.try_spawn_actor(blueprint, spawn_point)
        if actor is None:
            return None
        actor.set_autopilot(True, self.tm_port)
        self.tm.update_vehicle_lights(actor, True)
        self.spawned.append(actor)
        return actor

    def test_automatic_lights_never_switch_on_an_unmanaged_light(self):
        bp_lib = self.world.get_blueprint_library()
        vehicle_bps = self.filter_vehicles_for_old_towns(list(bp_lib.filter("vehicle.*")))
        spawn_points = self.world.get_map().get_spawn_points()
        self.assertGreater(len(spawn_points), 12)

        for index in range(8):
            self._spawn_one(spawn_points[index], vehicle_bps[index % len(vehicle_bps)])
        self.assertGreater(len(self.spawned), 0)

        observed_managed = 0
        next_spawn = 8
        for step in range(40):
            # Registers vehicles between two refreshes of the cached list.
            if step % 8 == 0 and next_spawn < min(12, len(spawn_points)):
                self._spawn_one(
                    spawn_points[next_spawn], vehicle_bps[next_spawn % len(vehicle_bps)])
                next_spawn += 1
            time.sleep(0.5)
            for actor in list(self.spawned):
                if not actor.is_alive:
                    continue
                light_state = int(actor.get_light_state())
                observed_managed |= light_state & MANAGED_LIGHTS
                self.assertEqual(
                    light_state & UNMANAGED_LIGHTS, 0,
                    "{} has an unmanaged light on (state 0x{:x}); the vehicle "
                    "light stage must skip a vehicle whose current state it "
                    "does not know instead of deriving a command from the "
                    "sentinel".format(actor.type_id, light_state))

        self.assertNotEqual(
            observed_managed, 0,
            "no managed light was ever driven, so the assertion above never "
            "exercised the stage")

    def test_destroyed_vehicle_does_not_hold_a_light_state(self):
        bp_lib = self.world.get_blueprint_library()
        vehicle_bps = self.filter_vehicles_for_old_towns(list(bp_lib.filter("vehicle.*")))
        spawn_points = self.world.get_map().get_spawn_points()

        first = self._spawn_one(spawn_points[0], vehicle_bps[0])
        self.assertIsNotNone(first)
        time.sleep(3.0)

        self.spawned.remove(first)
        first.destroy()
        time.sleep(1.0)

        replacement = self._spawn_one(spawn_points[1], vehicle_bps[1])
        self.assertIsNotNone(replacement)
        for _ in range(10):
            time.sleep(0.5)
            self.assertEqual(
                int(replacement.get_light_state()) & UNMANAGED_LIGHTS, 0,
                "a vehicle spawned after another was destroyed picked up an "
                "unmanaged light state")


class TestTrafficManagerRemoteClient(SmokeTest):

    def setUp(self):
        super(TestTrafficManagerRemoteClient, self).setUp()
        self.tm = self.client.get_trafficmanager()
        self.vehicle = None

    def tearDown(self):
        if self.vehicle is not None:
            self.vehicle.destroy()
        self.vehicle = None
        # Release the port, as TestTrafficManagerComfort does.
        self.tm.shut_down()
        self.tm = None
        self.load_world("Town10HD_Opt")
        self.world = None
        self.client = None

    def test_lane_change_settings_from_another_process(self):
        blueprint = self.world.get_blueprint_library().filter("vehicle.*")[0]
        self.vehicle = self.world.spawn_actor(
            blueprint, self.world.get_map().get_spawn_points()[0])
        self.advance_frame()

        result = subprocess.run(
            [sys.executable, "-c", REMOTE_LANE_SETTINGS_SCRIPT,
             *map(str, self.testing_address),
             str(self.tm.get_port()), str(self.vehicle.id)],
            capture_output=True, text=True, timeout=300)
        self.assertEqual(
            result.returncode, 0,
            "a second process could not change the settings:\n" + result.stderr)
