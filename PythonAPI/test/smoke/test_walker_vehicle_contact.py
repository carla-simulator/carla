# Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma de
# Barcelona (UAB).
#
# This work is licensed under the terms of the MIT license.
# For a copy, see <https://opensource.org/licenses/MIT>.

import os
import sys
import tempfile

import carla

from . import SyncSmokeTest


# Town10HD_Opt has no Unreal nav mesh, so the client runs the walker crowd (the code under test).
WORLD = "Town10HD_Opt"
VEHICLE = "vehicle.lincoln.mkz"
# One fixed walker: blueprint order follows a hash map.
WALKER = "walker.pedestrian.0015"
# Straight driving lane this long ahead of the vehicle.
STRAIGHT = 30.0
SETTLE_TICKS = 40


class TestWalkerVehicleContact(SyncSmokeTest):
    """Walkers driven by the client crowd die only when the server sees a moving vehicle reach them."""

    def setUp(self):
        super(TestWalkerVehicleContact, self).setUp()
        if self.world.get_map().name.split("/")[-1] != WORLD:
            self.world = self.load_world(WORLD)
            self.world.apply_settings(carla.WorldSettings(
                no_rendering_mode=False, synchronous_mode=True, fixed_delta_seconds=0.05))
            self.world.tick()
        self.world.set_pedestrians_seed(7)
        # Every walker may use road polygons, so the crowd keeps it where it is placed.
        self.world.set_pedestrians_cross_factor(1.0)
        self.actors = []

    def tearDown(self):
        try:
            for actor in reversed(self.actors):
                if actor.is_alive:
                    if actor.type_id == "controller.ai.walker":
                        actor.stop()
                    actor.destroy()
            self.world.tick()
        finally:
            # Restore the settings even if a destroy failed, or the next tests run in synchronous mode with no ticker.
            self.world.apply_settings(self.settings)
            if self.settings.synchronous_mode:
                self.world.tick()
            self.settings = None
            self.load_world(WORLD)
            self.world = None
            self.client = None

    def _straight_lane(self):
        for wp in self.world.get_map().generate_waypoints(5.0):
            if wp.lane_type != carla.LaneType.Driving or wp.is_junction:
                continue
            ahead = wp.next(STRAIGHT)
            if not ahead or ahead[0].is_junction or ahead[0].road_id != wp.road_id:
                continue
            yaw = abs((ahead[0].transform.rotation.yaw - wp.transform.rotation.yaw + 180.0) % 360.0 - 180.0)
            if yaw < 1.0:
                return wp
        self.fail("no straight lane of %.0f m on %s" % (STRAIGHT, WORLD))

    def _settled_vehicle(self, waypoint):
        transform = waypoint.transform
        transform.location.z += 0.5
        vehicle = self.world.spawn_actor(self.world.get_blueprint_library().find(VEHICLE), transform)
        self.actors.append(vehicle)
        vehicle.apply_control(carla.VehicleControl(hand_brake=True))
        # A vehicle dropping onto its wheels exceeds the server's kill speed; walkers come after.
        for _ in range(SETTLE_TICKS):
            self.world.tick()
        return vehicle

    def _walker(self, location, max_speed):
        library = self.world.get_blueprint_library()
        walker = self.world.spawn_actor(
            library.find(WALKER),
            carla.Transform(location + carla.Location(z=1.0)))
        self.actors.append(walker)
        self.world.tick()
        controller = self.world.spawn_actor(library.find("controller.ai.walker"), carla.Transform(), attach_to=walker)
        self.actors.append(controller)
        self.world.tick()
        controller.start()
        controller.set_max_speed(max_speed)
        return walker, controller

    def _hits(self, vehicle):
        sensor = self.world.spawn_actor(
            self.world.get_blueprint_library().find("sensor.other.collision"), carla.Transform(), attach_to=vehicle)
        self.actors.append(sensor)
        hits = []
        sensor.listen(lambda event: hits.append(event.other_actor.id))
        return hits

    def _ahead(self, vehicle, distance):
        transform = vehicle.get_transform()
        return transform.location + transform.get_forward_vector() * (vehicle.bounding_box.extent.x + distance)

    def test_walker_next_to_parked_vehicle_survives(self):
        wp = self._straight_lane()
        vehicle = self._settled_vehicle(wp)
        transform = vehicle.get_transform()
        # 0.55 m from the side: inside the crowd's 0.8 m margin, the old kill zone.
        side = transform.location + transform.get_right_vector() * (vehicle.bounding_box.extent.y + 0.55)
        walker, controller = self._walker(side, 1.4)
        controller.go_to_location(wp.next(15.0)[0].transform.location)
        start = walker.get_location()
        for _ in range(60):
            self.world.tick()
        self.assertTrue(controller.is_alive, "the client destroyed the controller: the crowd declared the walker dead")
        self.assertGreater(walker.get_location().distance(start), 1.0, "the walker is no longer driven")

    def test_moving_vehicle_kills_walker(self):
        vehicle = self._settled_vehicle(self._straight_lane())
        walker, controller = self._walker(self._ahead(vehicle, 12.0), 0.0)
        hits = self._hits(vehicle)
        vehicle.apply_control(carla.VehicleControl(hand_brake=False))
        vehicle.enable_constant_velocity(carla.Vector3D(6.0, 0.0, 0.0))
        for _ in range(80):
            self.world.tick()
            if walker.id in hits:
                break
        self.assertIn(walker.id, hits, "no collision event with the walker: the server did not kill it")
        for _ in range(3):
            self.world.tick()
        # The client drops a server-killed walker from its crowd and leaves the controller to the user.
        self.assertTrue(controller.is_alive)
        controller.stop()
        controller.destroy()
        self.world.tick()

    def test_slow_vehicle_pushes_walker(self):
        vehicle = self._settled_vehicle(self._straight_lane())
        walker, controller = self._walker(self._ahead(vehicle, 4.0), 0.0)
        hits = self._hits(vehicle)
        start = walker.get_location()
        vehicle.apply_control(carla.VehicleControl(hand_brake=False))
        # Below 2 m/s the crowd pushes the walker out of the vehicle's box, beyond the server's reach.
        vehicle.enable_constant_velocity(carla.Vector3D(1.0, 0.0, 0.0))
        for _ in range(160):
            self.world.tick()
        self.assertNotIn(walker.id, hits, "a 1 m/s vehicle killed the walker")
        self.assertTrue(controller.is_alive)
        self.assertGreater(walker.get_location().distance(start), 2.0, "the vehicle did not push the walker")

    def test_teleported_vehicle_does_not_carry_walker(self):
        vehicle = self._settled_vehicle(self._straight_lane())
        walker, controller = self._walker(self._ahead(vehicle, 6.0), 0.0)
        start = walker.get_location()
        # Physics off and set_transform, as hybrid Traffic Manager does: the snapshot velocity stays zero.
        vehicle.set_simulate_physics(False)
        self.world.tick()
        transform = vehicle.get_transform()
        step = transform.get_forward_vector() * 0.3
        for _ in range(60):
            transform.location += step
            vehicle.set_transform(transform)
            self.world.tick()
        self.assertLess(walker.get_location().distance(start), 1.5, "the 6 m/s teleported vehicle carried the walker along")

    def test_stop_after_walker_destroyed_is_quiet(self):
        wp = self._straight_lane()
        walker, controller = self._walker(wp.transform.location, 1.4)
        self.world.tick()
        walker.destroy()
        self.world.tick()
        self.world.tick()
        self.assertFalse(controller.is_alive, "the controller of a destroyed walker must go with it, as before")
        # The warning is printed by C++ on stderr, below Python's sys.stderr.
        sys.stderr.flush()
        saved = os.dup(2)
        with tempfile.TemporaryFile() as captured:
            os.dup2(captured.fileno(), 2)
            try:
                controller.stop()
            finally:
                os.dup2(saved, 2)
                os.close(saved)
            captured.seek(0)
            output = captured.read().decode(errors="replace")
        self.assertNotIn("could not restore movement", output)
