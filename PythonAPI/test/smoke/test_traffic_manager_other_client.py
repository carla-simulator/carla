# Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma de
# Barcelona (UAB).
#
# This work is licensed under the terms of the MIT license.
# For a copy, see <https://opensource.org/licenses/MIT>.

"""Smoke test for a Traffic Manager that belongs to another client than the one spawning its vehicles."""

from . import SyncSmokeTest, TESTING_ADDRESS

import carla


# Not the default port, so no other test's Traffic Manager is reused.
TM_PORT = 8417
# Without the fix about 7 % of the vehicles were dropped, so 40 catch it with near certainty.
ITERATIONS = 40
TICKS_PER_VEHICLE = 20


class TestTrafficManagerOtherClient(SyncSmokeTest):

    def test_vehicle_spawned_by_another_client_is_driven(self):
        """The TM's client can be a frame behind the ticking one: a vehicle not yet in its snapshot stays registered."""
        owner = carla.Client(*TESTING_ADDRESS)
        owner.set_timeout(120.0)
        tm = owner.get_trafficmanager(TM_PORT)
        blueprint = self.world.get_blueprint_library().find('vehicle.lincoln.mkz')
        spawn_points = self.world.get_map().get_spawn_points()
        driven = 0
        undriven = []
        try:
            tm.set_synchronous_mode(True)
            for i in range(ITERATIONS):
                vehicle = self.world.try_spawn_actor(blueprint, spawn_points[i % len(spawn_points)])
                if vehicle is None:
                    continue
                vehicle.set_autopilot(True, TM_PORT)
                controlled = False
                for _ in range(TICKS_PER_VEHICLE):
                    self.world.tick()
                    control = vehicle.get_control()
                    controlled = controlled or control.throttle > 0.0 or control.brake > 0.0
                if controlled:
                    driven += 1
                else:
                    undriven.append(vehicle.id)
                vehicle.set_autopilot(False, TM_PORT)
                vehicle.destroy()
                self.world.tick()
        finally:
            tm.set_synchronous_mode(False)
            tm.shut_down()
        self.assertGreater(driven + len(undriven), 0, 'no vehicle could be spawned')
        self.assertEqual(undriven, [], 'the Traffic Manager never drove these vehicles')
