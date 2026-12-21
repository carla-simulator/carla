# Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma de
# Barcelona (UAB).
#
# This work is licensed under the terms of the MIT license.
# For a copy, see <https://opensource.org/licenses/MIT>.

"""Smoke tests of the GNSS satellite model and the World GNSS API."""

import datetime
import math
import os
import queue

import carla

from . import SyncSmokeTest

NAV = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), '..', '..', 'examples', 'gnss', 'data',
    'BRDC00WRD_S_20260901200_01H_MN.rnx')
EPOCH = datetime.datetime(2026, 3, 31, 12, 30)


class TestGnssSatellites(SyncSmokeTest):
    """sensor.other.gnss with gnss_model=satellites, and the World GNSS API."""

    def setUp(self):
        super().setUp()
        self.actors = []

    def tearDown(self):
        """Destroys the sensors and clears the episode's satellites."""
        for actor in self.actors:
            actor.stop()
            actor.destroy()
        self.world.clear_gnss_ephemeris()
        self.world.set_gnss_satellites([])
        super().tearDown()

    def spawn_gnss(self, location, **attributes):
        """Spawns a GNSS sensor at `location` and returns the queue of its measurements."""
        blueprint = self.world.get_blueprint_library().find('sensor.other.gnss')
        for key, value in attributes.items():
            blueprint.set_attribute(key, str(value))
        sensor = self.world.spawn_actor(blueprint, carla.Transform(location))
        self.actors.append(sensor)
        measurements = queue.Queue()
        sensor.listen(measurements.put)
        return measurements

    def measure(self, measurements, ticks=5):
        """Ticks `ticks` times and returns the measurement of the last frame."""
        frame = None
        for _ in range(ticks):
            frame = self.world.tick()
        data = measurements.get(timeout=30.0)
        while data.frame < frame:
            data = measurements.get(timeout=30.0)
        return data

    def sky_location(self):
        """High above the map: nothing in the way of any satellite."""
        location = self.world.get_map().get_spawn_points()[0].location
        return location + carla.Location(z=300.0)

    def test_world_api(self):
        """Loads, lists and dates the satellites; a missing file raises."""
        records = self.world.load_gnss_ephemeris(NAV)
        self.assertEqual(records, 130)
        self.world.set_gnss_epoch(EPOCH)
        self.assertEqual(self.world.get_gnss_epoch(), EPOCH)
        satellites = self.world.get_gnss_satellites()
        self.assertGreater(len(satellites), 50)
        self.assertGreater(sum(1 for s in satellites if s.elevation > 5.0), 10)
        with self.assertRaises(ValueError):
            self.world.load_gnss_ephemeris('/nonexistent/navigation.rnx')

    def test_open_sky_fix(self):
        """In the open sky every satellite is in sight and the fix is within 10 m."""
        self.world.load_gnss_ephemeris(NAV)
        self.world.set_gnss_epoch(EPOCH)
        location = self.sky_location()
        data = self.measure(self.spawn_gnss(location, gnss_model='satellites', noise_seed=1))
        self.assertEqual(data.fix_status, carla.GnssFixStatus.Fix)
        self.assertGreater(len(data.satellites), 10)
        for sat in data.satellites:
            self.assertEqual(sat.status, carla.GnssSignalStatus.LineOfSight)
            self.assertGreaterEqual(sat.elevation, 5.0)
            self.assertTrue(sat.used)
            self.assertGreater(sat.pseudorange, 1.9e7)
        truth = self.world.get_map().transform_to_geolocation(data.transform.location)
        lat = math.radians(truth.latitude)
        north = math.radians(data.latitude - truth.latitude) * 6371000.0
        east = math.radians(data.longitude - truth.longitude) * 6371000.0 * math.cos(lat)
        self.assertLess(math.hypot(east, north), 10.0)
        self.assertGreater(data.hdop, 0.0)
        self.assertGreater(data.position_covariance[0], 0.0)

    def test_too_few_satellites_no_fix(self):
        """Two satellites give no fix and a NaN position."""
        self.world.set_gnss_satellites([
            carla.GnssSatellite('X01', azimuth=90.0, elevation=60.0),
            carla.GnssSatellite('X02', azimuth=0.0, elevation=70.0)])
        data = self.measure(self.spawn_gnss(self.sky_location(), gnss_model='satellites'))
        self.assertEqual(data.fix_status, carla.GnssFixStatus.NoFix)
        self.assertTrue(math.isnan(data.latitude))
        self.assertEqual(sorted(s.id for s in data.satellites), ['X01', 'X02'])

    def test_noise_model_unchanged(self):
        """The noise model ignores the satellites and reports the true position."""
        self.world.load_gnss_ephemeris(NAV)
        location = self.sky_location()
        data = self.measure(self.spawn_gnss(location))
        truth = self.world.get_map().transform_to_geolocation(data.transform.location)
        self.assertEqual(data.fix_status, carla.GnssFixStatus.Fix)
        self.assertEqual(len(data.satellites), 0)
        self.assertAlmostEqual(data.latitude, truth.latitude, places=9)
        self.assertAlmostEqual(data.longitude, truth.longitude, places=9)
        self.assertTrue(math.isnan(data.hdop))
        self.assertEqual(list(data.position_covariance), [0.0] * 9)
