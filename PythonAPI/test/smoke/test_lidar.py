# Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma de
# Barcelona (UAB).
#
# This work is licensed under the terms of the MIT license.
# For a copy, see <https://opensource.org/licenses/MIT>.

from . import SyncSmokeTest
from . import SmokeTest

import carla
import time
import math
import numpy as np
from enum import Enum
from queue import Queue
from queue import Empty

def wait_for_frame(test, data_queue, frame, timeout=10.0):
    """Returns the queued (frame, ...) entry for the given frame, failing the test on a timeout."""
    while True:
        try:
            data = data_queue.get(True, timeout)
        except Empty:
            test.fail("No sensor data for frame %d within %.0f s." % (frame, timeout))
        if data[0] == frame:
            return data


def try_spawn_at_free_spawn_point(test, blueprint):
    """Spawns the blueprint at the first free spawn point, failing the test if none is free."""
    for spawn_point in test.world.get_map().get_spawn_points():
        actor = test.world.try_spawn_actor(blueprint, spawn_point)
        if actor is not None:
            return actor, spawn_point
    test.fail("Could not spawn %s at any spawn point." % blueprint.id)


class SensorType(Enum):
    LIDAR = 1
    SEMLIDAR = 2
    HSSLIDAR = 3

class Sensor():
    def __init__(self, test, sensor_type, attributes, sensor_name = None, sensor_queue = None):
        self.test = test
        self.world = test.world
        self.sensor_type = sensor_type
        self.error = None
        self.name = sensor_name
        self.queue = sensor_queue
        self.curr_det_pts = 0

        if self.sensor_type == SensorType.LIDAR:
            self.bp_sensor = self.world.get_blueprint_library().filter("sensor.lidar.ray_cast")[0]
        elif self.sensor_type == SensorType.SEMLIDAR:
            self.bp_sensor = self.world.get_blueprint_library().filter("sensor.lidar.ray_cast_semantic")[0]
        elif self.sensor_type == SensorType.HSSLIDAR:
            self.bp_sensor = self.world.get_blueprint_library().filter("sensor.lidar.hss_lidar")[0]
        else:
            self.error = "Unknown type of sensor"

        for key in attributes:
            self.bp_sensor.set_attribute(key, attributes[key])

        tranf = self.world.get_map().get_spawn_points()[0]
        tranf.location.z += 3
        self.sensor = self.world.spawn_actor(self.bp_sensor, tranf)
        self.sensor.listen(lambda sensor_data: self.callback(sensor_data, self.name, self.queue))

    def destroy(self):
        self.sensor.destroy()

    def callback(self, sensor_data, sensor_name=None, queue=None):
        # Compute the total sum of points adding all channels
        total_channel_points = 0
        for i in range(0, sensor_data.channels):
            total_channel_points += sensor_data.get_point_count(i)

        # Total points iterating in the LidarMeasurement
        total_detect_points = 0
        for _detection in sensor_data:
            total_detect_points += 1

        # Point cloud used with numpy from the raw data
        if self.sensor_type in (SensorType.LIDAR, SensorType.HSSLIDAR):
            points = np.frombuffer(sensor_data.raw_data, dtype=np.dtype('f4'))
            points = np.reshape(points, (int(points.shape[0] / 4), 4))
            total_np_points = points.shape[0]
            self.curr_det_pts = total_np_points
        elif self.sensor_type == SensorType.SEMLIDAR:
            data = np.frombuffer(sensor_data.raw_data, dtype=np.dtype([
                ('x', np.float32), ('y', np.float32), ('z', np.float32),
                ('CosAngle', np.float32), ('ObjIdx', np.uint32), ('ObjTag', np.uint32)]))
            points = np.array([data['x'], data['y'], data['z']]).T
            total_np_points = points.shape[0]
            self.curr_det_pts = total_np_points
        else:
            self.error = "It should never reach this point"
            return

        if total_np_points != total_detect_points:
            self.error = "The number of points of the raw data does not match with the LidarMeasurament array"

        if total_channel_points != total_detect_points:
            self.error = "The sum of the points of all channels does not match with the LidarMeasurament array"

        # Add option to synchronization queue
        if queue is not None:
            queue.put((sensor_data.frame, sensor_name, self.curr_det_pts))

    def is_correct(self):
        return self.error is None

    def get_current_detection_points(self):
        return self.curr_det_pts

class TestSyncLidar(SyncSmokeTest):
    def test_lidar_point_count(self):
        print("TestSyncLidar.test_lidar_point_count")
        sensors = []

        att_l00={'channels' : '64', 'dropoff_intensity_limit': '0.0', 'dropoff_general_rate': '0.0',
          'range' : '50', 'points_per_second': '100000', 'rotation_frequency': '20'}
        att_l01={'channels' : '64', 'range' : '200', 'points_per_second': '500000',
          'rotation_frequency': '5'}
        att_l02={'channels' : '64', 'dropoff_intensity_limit': '1.0', 'dropoff_general_rate': '0.0',
          'range' : '50', 'points_per_second': '100000', 'rotation_frequency': '50'}

        sensors.append(Sensor(self, SensorType.LIDAR, att_l00))
        sensors.append(Sensor(self, SensorType.LIDAR, att_l01))
        sensors.append(Sensor(self, SensorType.LIDAR, att_l02))

        for _ in range(0, 10):
            self.world.tick()
        time.sleep(0.5)

        for sensor in sensors:
            sensor.destroy()

        for sensor in sensors:
            if not sensor.is_correct():
                self.fail(sensor.error)


    def test_semlidar_point_count(self):
        print("TestSyncLidar.test_semlidar_point_count")
        sensors = []

        att_s00 = {'channels' : '64', 'range' : '100', 'points_per_second': '100000',
          'rotation_frequency': '20'}
        att_s01 = {'channels' : '32', 'range' : '200', 'points_per_second': '500000',
          'rotation_frequency': '50'}

        sensors.append(Sensor(self, SensorType.SEMLIDAR, att_s00))
        sensors.append(Sensor(self, SensorType.SEMLIDAR, att_s01))

        for _ in range(0, 10):
            self.world.tick()
        time.sleep(0.5)

        for sensor in sensors:
            sensor.destroy()

        for sensor in sensors:
            if not sensor.is_correct():
                self.fail(sensor.error)


    def test_hsslidar_point_count(self):
        print("TestSyncLidar.test_hsslidar_point_count")
        sensors = []

        att_h00 = {'channels' : '64', 'range' : '100', 'horizontal_resolution': '0.2',
          'rotation_frequency': '20'}
        att_h01 = {'channels' : '32', 'range' : '200', 'horizontal_resolution': '0.1',
          'rotation_frequency': '50'}

        sensors.append(Sensor(self, SensorType.HSSLIDAR, att_h00))
        sensors.append(Sensor(self, SensorType.HSSLIDAR, att_h01))

        for _ in range(0, 10):
            self.world.tick()
        time.sleep(0.5)

        for sensor in sensors:
            sensor.destroy()

        for sensor in sensors:
            if not sensor.is_correct():
                self.fail(sensor.error)


class TestASyncLidar(SmokeTest):
    def test_lidar_point_count(self):
        print("TestASyncLidar.test_lidar_point_count")
        sensors = []

        att_l00={'channels' : '64', 'dropoff_intensity_limit': '0.0', 'dropoff_general_rate': '0.0',
          'range' : '50', 'points_per_second': '100000', 'rotation_frequency': '20'}
        att_l01={'channels' : '64', 'range' : '200', 'points_per_second': '500000',
          'rotation_frequency': '5'}
        att_l02={'channels' : '64', 'dropoff_intensity_limit': '1.0', 'dropoff_general_rate': '0.0',
          'range' : '50', 'points_per_second': '100000', 'rotation_frequency': '50'}

        sensors.append(Sensor(self, SensorType.LIDAR, att_l00))
        sensors.append(Sensor(self, SensorType.LIDAR, att_l01))
        sensors.append(Sensor(self, SensorType.LIDAR, att_l02))

        time.sleep(3.0)

        for sensor in sensors:
            sensor.destroy()

        for sensor in sensors:
            if not sensor.is_correct():
                self.fail(sensor.error)


    def test_semlidar_point_count(self):
        print("TestASyncLidar.test_semlidar_point_count")
        sensors = []

        att_s00 = {'channels' : '64', 'range' : '100', 'points_per_second': '100000',
          'rotation_frequency': '20'}
        att_s01 = {'channels' : '32', 'range' : '200', 'points_per_second': '500000',
          'rotation_frequency': '50'}

        sensors.append(Sensor(self, SensorType.SEMLIDAR, att_s00))
        sensors.append(Sensor(self, SensorType.SEMLIDAR, att_s01))

        time.sleep(3.0)

        for sensor in sensors:
            sensor.destroy()

        for sensor in sensors:
            if not sensor.is_correct():
                self.fail(sensor.error)

class TestCompareLidars(SyncSmokeTest):
    def test_lidar_comparison(self):
        print("TestCompareLidars.test_lidar_comparison")
        sensors = []

        att_sem_lidar={'channels' : '64', 'range' : '200', 'points_per_second': '500000'}
        att_lidar_nod={'channels' : '64', 'dropoff_intensity_limit': '0.0', 'dropoff_general_rate': '0.0',
          'range' : '200', 'points_per_second': '500000'}
        att_lidar_def={'channels' : '64', 'range' : '200', 'points_per_second': '500000'}

        sensor_queue = Queue()
        sensors.append(Sensor(self, SensorType.SEMLIDAR, att_sem_lidar, "SemLidar", sensor_queue))
        sensors.append(Sensor(self, SensorType.LIDAR, att_lidar_nod, "LidarNoD", sensor_queue))
        sensors.append(Sensor(self, SensorType.LIDAR, att_lidar_def, "LidarDef", sensor_queue))

        for _ in range(0, 15):
            self.world.tick()

            data_sem_lidar = None
            data_lidar_nod = None
            data_lidar_def = None
            for _ in range(len(sensors)):
                data = sensor_queue.get(True, 10.0)
                if data[1] == "SemLidar":
                    data_sem_lidar = data
                elif data[1] == "LidarNoD":
                    data_lidar_nod = data
                elif data[1] == "LidarDef":
                    data_lidar_def = data
                else:
                    self.fail("It should never reach this point")

            # Check that frame number are correct
            self.assertEqual(data_sem_lidar[0], data_lidar_nod[0], "The frame numbers of LiDAR and SemLiDAR do not match.")
            self.assertEqual(data_sem_lidar[0], data_lidar_def[0], "The frame numbers of LiDAR and SemLiDAR do not match.")

            # The detections of the semantic lidar and the Lidar with no dropoff should have the same point count always
            self.assertEqual(data_sem_lidar[2], data_lidar_nod[2], "The point count of the detections of this frame of LiDAR(No dropoff) and SemLiDAR do not match.")

            # Default lidar should drop a minimum of 45% of the points so we check that but with a high tolerance to account for 'rare' cases
            if data_lidar_def[2] > 0.75 * data_sem_lidar[2]:
                self.fail("The point count of the default lidar should be much less than the Semantic Lidar point count.")

        time.sleep(1)
        for sensor in sensors:
            sensor.destroy()


class TestLidarBatchConsistency(SyncSmokeTest):
    """A LiDAR must produce the same data alone and when simulated in parallel with other LiDARs."""

    FRAMES = 10

    def record(self, attributes_list, extra_lidars=0):
        """Spawns one LiDAR per attributes dict at the same pose and returns each one's frames. The noise of a frame
        is a function of the noise seed and the frame number, so data is only comparable within one run."""
        bp_lib = self.world.get_blueprint_library()
        tranf = self.world.get_map().get_spawn_points()[0]
        tranf.location.z += 3

        lidars = []
        queues = []
        others = []
        try:
            for attributes in attributes_list:
                bp = bp_lib.find("sensor.lidar.ray_cast")
                for key in attributes:
                    bp.set_attribute(key, attributes[key])
                lidars.append(self.world.spawn_actor(bp, tranf))
                queues.append(Queue())
                lidars[-1].listen(lambda data, q=queues[-1]: q.put((data.frame, bytes(data.raw_data))))
            for _ in range(extra_lidars):
                others.append(self.world.spawn_actor(bp_lib.find("sensor.lidar.ray_cast"), tranf))
                others[-1].listen(lambda data: None)

            frames = [[] for _ in lidars]
            for _ in range(self.FRAMES):
                frame = self.world.tick()
                for idx, data_queue in enumerate(queues):
                    frames[idx].append(wait_for_frame(self, data_queue, frame)[1])
        finally:
            for sensor in lidars + others:
                sensor.stop()
                sensor.destroy()
            self.world.tick()
        return frames

    def test_single_and_batch_match(self):
        print("TestLidarBatchConsistency.test_single_and_batch_match")
        # Without noise and drop-off the data does not depend on the frame, so two runs are comparable.
        attributes = {'channels' : '32', 'range' : '50', 'points_per_second': '100000',
          'rotation_frequency': '20', 'dropoff_general_rate': '0.0', 'dropoff_intensity_limit': '0.0'}

        single = self.record([attributes])[0]
        batch = self.record([attributes], extra_lidars=2)[0]

        self.assertEqual(len(single), len(batch))
        for idx, (a, b) in enumerate(zip(single, batch)):
            self.assertTrue(len(a) > 0, "Frame %d has no points." % idx)
            self.assertEqual(a, b, "Frame %d differs between the single and the batched LiDAR." % idx)

    def test_batched_noise_is_independent(self):
        print("TestLidarBatchConsistency.test_batched_noise_is_independent")
        attributes = {'channels' : '32', 'range' : '50', 'points_per_second': '100000',
          'rotation_frequency': '20', 'noise_stddev': '0.02', 'noise_seed': '4242'}

        first, second = self.record([attributes, attributes], extra_lidars=2)

        for idx, (a, b) in enumerate(zip(first, second)):
            self.assertTrue(len(a) > 0, "Frame %d has no points." % idx)
            self.assertEqual(a, b, "Frame %d differs between two batched LiDARs with the same seed." % idx)

    def test_noise_seed(self):
        print("TestLidarBatchConsistency.test_noise_seed")
        attributes = {'channels' : '32', 'range' : '50', 'points_per_second': '100000',
          'rotation_frequency': '20', 'noise_stddev': '0.02'}

        seed_1, seed_1_again, seed_2 = self.record([
            dict(attributes, noise_seed='1'), dict(attributes, noise_seed='1'), dict(attributes, noise_seed='2')])

        self.assertEqual(len(seed_1), len(seed_2))
        for idx, (a, b, c) in enumerate(zip(seed_1, seed_1_again, seed_2)):
            self.assertTrue(len(a) > 0, "Frame %d has no points." % idx)
            self.assertTrue(a == b, "Frame %d differs between two LiDARs with the same noise_seed." % idx)
        self.assertTrue(any(a != c for a, c in zip(seed_1, seed_2)), "Different noise_seed values produced identical data.")


class TestLidarFixedSeedOutput(SyncSmokeTest):
    """Each LiDAR type must produce identical per-channel counts and point bytes for the same seed, frame and scene."""

    FRAMES = 10
    # Noise and drop-off enabled where supported, so the random sequence is covered too.
    BASE = {'channels': '32', 'range': '50', 'rotation_frequency': '20'}
    NOISE = {'noise_stddev': '0.02', 'dropoff_general_rate': '0.2', 'noise_seed': '4242'}
    LIDARS = [
        ('sensor.lidar.ray_cast', dict(BASE, points_per_second='100000', **NOISE)),
        ('sensor.lidar.ray_cast_semantic', dict(BASE, points_per_second='100000')),
        ('sensor.lidar.hss_lidar', dict(BASE, horizontal_resolution='0.2', **NOISE)),
    ]

    def record(self, bp_id, attributes, count=2):
        """Spawns count identical LiDARs at the same pose and returns each one's frames."""
        tranf = self.world.get_map().get_spawn_points()[0]
        tranf.location.z += 3
        lidars = []
        queues = []
        try:
            for _ in range(count):
                bp = self.world.get_blueprint_library().find(bp_id)
                for key, value in attributes.items():
                    bp.set_attribute(key, value)
                lidars.append(self.world.spawn_actor(bp, tranf))
                queues.append(Queue())
                lidars[-1].listen(lambda data, q=queues[-1]: q.put(
                    (data.frame, [data.get_point_count(c) for c in range(data.channels)], bytes(data.raw_data))))
            frames = [[] for _ in lidars]
            for _ in range(self.FRAMES):
                frame = self.world.tick()
                for idx, data_queue in enumerate(queues):
                    frames[idx].append(wait_for_frame(self, data_queue, frame)[1:])
        finally:
            for lidar in lidars:
                lidar.stop()
                lidar.destroy()
            self.world.tick()
        return frames

    def test_repeated_runs_match(self):
        print("TestLidarFixedSeedOutput.test_repeated_runs_match")
        for bp_id, attributes in self.LIDARS:
            first, second = self.record(bp_id, attributes)
            self.assertEqual(len(first), len(second))
            for idx, ((counts_a, raw_a), (counts_b, raw_b)) in enumerate(zip(first, second)):
                self.assertTrue(sum(counts_a) > 0, "%s frame %d has no points." % (bp_id, idx))
                self.assertEqual(counts_a, counts_b, "%s frame %d: per-channel counts differ." % (bp_id, idx))
                self.assertEqual(raw_a, raw_b, "%s frame %d: point data differs." % (bp_id, idx))


class TestLidarSensorTick(SyncSmokeTest):
    """LiDARs must honor sensor_tick when they are simulated by the LiDAR subsystem."""

    def test_lidar_sensor_tick(self):
        print("TestLidarSensorTick.test_lidar_sensor_tick")
        bp_lib = self.world.get_blueprint_library()
        sensor_tick = 1.0
        num_ticks = 50

        counts = {}
        sensors = []
        for bp_id in ["sensor.lidar.ray_cast", "sensor.lidar.ray_cast_semantic", "sensor.lidar.hss_lidar"]:
            bp = bp_lib.find(bp_id)
            bp.set_attribute("sensor_tick", str(sensor_tick))
            if bp.has_attribute("points_per_second"):
                bp.set_attribute("points_per_second", "10000")
            sensor = self.world.spawn_actor(bp, carla.Transform())
            counts[bp_id] = 0
            sensor.listen(lambda data, bp_id=bp_id: counts.__setitem__(bp_id, counts[bp_id] + 1))
            sensors.append(sensor)

        for _ in range(num_ticks):
            self.world.tick()
        time.sleep(1.0)

        for sensor in sensors:
            sensor.stop()
            sensor.destroy()

        dt = self.world.get_settings().fixed_delta_seconds
        expected = int(math.ceil(num_ticks * dt / sensor_tick))
        for bp_id, count in counts.items():
            self.assertEqual(count, expected, "%s does not match tick count" % bp_id)


class TestSemanticTags(SyncSmokeTest):
    """Semantic tags read from tagged components by the semantic LiDAR."""

    SEMANTIC_POINT = np.dtype([('x', 'f4'), ('y', 'f4'), ('z', 'f4'), ('cos', 'f4'),
                               ('object_idx', 'u4'), ('object_tag', 'u4')])

    def test_semantic_lidar_vehicle_tags(self):
        print("TestSemanticTags.test_semantic_lidar_vehicle_tags")
        bp_lib = self.world.get_blueprint_library()
        vehicle, spawn_point = try_spawn_at_free_spawn_point(self, bp_lib.find('vehicle.lincoln.mkz'))
        # Behind the vehicle, looking at it.
        behind = spawn_point.transform(carla.Location(x=-8.0, z=1.5))
        lidar_location = carla.Location(x=behind.x, y=behind.y, z=behind.z)
        bp = bp_lib.find('sensor.lidar.ray_cast_semantic')
        for key, value in {'channels': '32', 'range': '50', 'points_per_second': '200000',
                           'rotation_frequency': '20'}.items():
            bp.set_attribute(key, value)
        lidar = self.world.spawn_actor(bp, carla.Transform(lidar_location, spawn_point.rotation))

        data_queue = Queue()
        lidar.listen(lambda data: data_queue.put((data.frame, bytes(data.raw_data))))
        try:
            # Let the vehicle settle before reading the last frame.
            for _ in range(10):
                frame = self.world.tick()
            points = np.frombuffer(wait_for_frame(self, data_queue, frame)[1], dtype=self.SEMANTIC_POINT)
        finally:
            lidar.stop()
            lidar.destroy()
            vehicle.destroy()
            self.world.tick()

        valid_tags = {int(label) for label in carla.CityObjectLabel.values.values()}
        unknown_tags = set(np.unique(points['object_tag']).tolist()) - valid_tags
        self.assertEqual(len(unknown_tags), 0, "Unknown semantic tags: %s" % sorted(unknown_tags))

        vehicle_tags = points['object_tag'][points['object_idx'] == vehicle.id]
        self.assertTrue(len(vehicle_tags) > 0, "The semantic LiDAR did not hit the vehicle.")
        self.assertTrue(np.all(vehicle_tags == int(carla.CityObjectLabel.Car)),
                        "Vehicle points have tags %s, expected Car." % sorted(set(vehicle_tags.tolist())))


class TestLidarChannelPattern(SyncSmokeTest):
    """The per-channel scan pattern attributes of the ray-cast LiDARs."""

    SEMANTIC_POINT = TestSemanticTags.SEMANTIC_POINT

    def test_channel_pattern(self):
        print("TestLidarChannelPattern.test_channel_pattern")
        bp_lib = self.world.get_blueprint_library()
        bp = bp_lib.find('sensor.lidar.ray_cast_semantic')
        # Steep channels from 2 m up hit the ground a few metres away, so (almost) every ray returns a point.
        attributes = {'channels': '4', 'range': '100', 'points_per_second': '36000', 'rotation_frequency': '10',
                      'horizontal_fov': '40',
                      'channel_elevations': '-20, -30, -40, -50',
                      'channel_ranges': '3, 100, 100, 100',
                      'channel_azimuth_divisors': '1, 1, 2, 1',
                      'channel_azimuth_offsets': '0, 0, 0, 90'}
        for key, value in attributes.items():
            bp.set_attribute(key, value)
        spawn_point = self.world.get_map().get_spawn_points()[0]
        location = spawn_point.location + carla.Location(z=2.0)
        lidar = self.world.spawn_actor(bp, carla.Transform(location, spawn_point.rotation))

        data_queue = Queue()
        lidar.listen(lambda data: data_queue.put(
            (data.frame, bytes(data.raw_data), [data.get_point_count(c) for c in range(4)])))
        try:
            for _ in range(5):
                frame = self.world.tick()
            _, raw, counts = wait_for_frame(self, data_queue, frame)
        finally:
            lidar.stop()
            lidar.destroy()
            self.world.tick()

        points = np.frombuffer(raw, dtype=self.SEMANTIC_POINT)
        self.assertEqual(len(points), sum(counts))
        channels = np.split(points, np.cumsum(counts)[:-1])
        horizontal = [np.hypot(c['x'], c['y']) for c in channels]
        distance = [np.sqrt(h ** 2 + c['z'] ** 2) for h, c in zip(horizontal, channels)]

        # channel_ranges: channel 0 reaches 3 m, short of the ground 5.8 m away along its ray.
        beyond = distance[0][distance[0] > 3.0 + 0.01]
        self.assertEqual(len(beyond), 0, "Channel 0 has %d points beyond its 3 m range." % len(beyond))
        # channel_elevations: each channel's points lie at its elevation.
        for idx, elevation in ((1, -30.0), (2, -40.0), (3, -50.0)):
            self.assertGreater(counts[idx], 0, "Channel %d has no points." % idx)
            measured = np.degrees(np.median(np.arctan2(channels[idx]['z'], horizontal[idx])))
            self.assertAlmostEqual(measured, elevation, delta=1.0,
                                   msg="Channel %d is at %.2f deg, expected %.1f deg." % (idx, measured, elevation))
        # channel_azimuth_divisors: channel 2 fires at every second azimuth.
        self.assertAlmostEqual(counts[2], counts[1] / 2.0, delta=max(2.0, 0.05 * counts[1]),
                               msg="Channel 2 has %d points, channel 1 %d; expected half." % (counts[2], counts[1]))
        # channel_azimuth_offsets: channel 3 scans the 40 deg field of view turned by 90 deg.
        azimuth = np.abs(np.degrees(np.arctan2(channels[3]['y'], channels[3]['x'])))
        self.assertTrue(np.all((azimuth > 65.0) & (azimuth < 115.0)),
                        "Channel 3 azimuths span %.1f..%.1f deg, expected 90 +/- 20 deg." % (azimuth.min(), azimuth.max()))
        azimuth = np.abs(np.degrees(np.arctan2(channels[1]['y'], channels[1]['x'])))
        self.assertTrue(np.all(azimuth < 25.0), "Channel 1 azimuths reach %.1f deg, expected within 20 deg." % azimuth.max())


class TestUnlistenedRayCastSensors(SyncSmokeTest):
    """Ray-cast sensors nobody listens to may skip their traces, but must deliver correct data once listened to."""

    UNLISTENED_TICKS = 5
    LISTENED_TICKS = 5
    SENSORS = [
        ('sensor.lidar.ray_cast', {'channels': '32', 'range': '50', 'points_per_second': '100000',
                                   'rotation_frequency': '20'}),
        ('sensor.lidar.ray_cast_semantic', {'channels': '32', 'range': '50', 'points_per_second': '100000',
                                            'rotation_frequency': '20'}),
        ('sensor.lidar.hss_lidar', {'channels': '32', 'range': '50', 'horizontal_resolution': '0.2'}),
        ('sensor.other.radar', {'range': '50'}),
    ]

    def spawn(self, bp_id, attributes):
        bp = self.world.get_blueprint_library().find(bp_id)
        for key, value in attributes.items():
            bp.set_attribute(key, value)
        tranf = self.world.get_map().get_spawn_points()[0]
        tranf.location.z += 3
        return self.world.spawn_actor(bp, tranf)

    def listen(self, sensor):
        data_queue = Queue()
        sensor.listen(lambda data: data_queue.put((data.frame, bytes(data.raw_data))))
        return data_queue

    def destroy(self, sensors):
        for sensor in sensors:
            if sensor.is_listening():
                sensor.stop()
            sensor.destroy()
        self.world.tick()

    def spawn_all(self, sensors, specs):
        """Appends each spawned sensor to sensors, so the caller destroys them even if a later spawn fails."""
        for bp_id, attributes in specs:
            sensors.append(self.spawn(bp_id, attributes))
            self.set_enabled_for_ros(sensors[-1], False)

    def set_enabled_for_ros(self, sensor, enabled):
        """A stream enabled for ROS counts as listened, so it is never skipped. With ROS 2 on, sensors start enabled
        unless ROS2TopicVisibility is off; setting it explicitly makes the tests independent of both."""
        if enabled:
            sensor.enable_for_ros()
        else:
            sensor.disable_for_ros()
        # The setters are asynchronous, so poll until the server has applied the change.
        deadline = time.time() + 5.0
        while sensor.is_enabled_for_ros() != enabled and time.time() < deadline:
            time.sleep(0.05)
        self.assertEqual(sensor.is_enabled_for_ros(), enabled)

    def record(self, bp_id, attributes, ticks_before=0, listen_before=True, enabled_for_ros=False):
        """Ticks ticks_before times, listening or not, then returns the next LISTENED_TICKS frames."""
        sensor = self.spawn(bp_id, attributes)
        try:
            self.set_enabled_for_ros(sensor, enabled_for_ros)
            data_queue = self.listen(sensor) if listen_before else None
            for _ in range(ticks_before):
                self.world.tick()
            if data_queue is None:
                data_queue = self.listen(sensor)
            return [wait_for_frame(self, data_queue, self.world.tick())[1] for _ in range(self.LISTENED_TICKS)]
        finally:
            self.destroy([sensor])

    def record_pair(self, bp_id, attributes, enabled_for_ros=False):
        """Two identical sensors at the same pose, one listened to from the start and one after UNLISTENED_TICKS.
        Returns the frames both deliver once both listen, which are the same frame numbers."""
        reference = self.spawn(bp_id, attributes)
        late = self.spawn(bp_id, attributes)
        sensors = [reference, late]
        try:
            for sensor in sensors:
                self.set_enabled_for_ros(sensor, enabled_for_ros)
            reference_queue = self.listen(reference)
            for _ in range(self.UNLISTENED_TICKS):
                self.world.tick()
            late_queue = self.listen(late)
            reference_frames = []
            late_frames = []
            for _ in range(self.LISTENED_TICKS):
                frame = self.world.tick()
                reference_frames.append(wait_for_frame(self, reference_queue, frame)[1])
                late_frames.append(wait_for_frame(self, late_queue, frame)[1])
            return reference_frames, late_frames
        finally:
            self.destroy(sensors)

    def test_late_listen(self):
        print("TestUnlistenedRayCastSensors.test_late_listen")
        sensors = []
        try:
            self.spawn_all(sensors, self.SENSORS)
            for _ in range(self.UNLISTENED_TICKS):
                self.world.tick()
            queues = [self.listen(sensor) for sensor in sensors]
            for _ in range(self.LISTENED_TICKS):
                frame = self.world.tick()
                for (bp_id, _), data_queue in zip(self.SENSORS, queues):
                    raw = wait_for_frame(self, data_queue, frame)[1]
                    if bp_id.startswith('sensor.lidar.'):
                        self.assertTrue(len(raw) > 0, "%s frame %d has no points." % (bp_id, frame))
        finally:
            self.destroy(sensors)

    def test_late_listen_keeps_scan_phase(self):
        print("TestUnlistenedRayCastSensors.test_late_listen_keeps_scan_phase")
        # Half a turn per tick and an odd number of unlistened ticks, so a lost scan phase changes the data.
        attributes = {'channels': '32', 'range': '50', 'points_per_second': '100000', 'rotation_frequency': '10',
                      'dropoff_general_rate': '0.0', 'dropoff_intensity_limit': '0.0'}
        for bp_id in ('sensor.lidar.ray_cast_semantic', 'sensor.lidar.ray_cast'):
            bp = self.world.get_blueprint_library().find(bp_id)
            sensor_attributes = {k: v for k, v in attributes.items() if bp.has_attribute(k)}
            reference = self.record(bp_id, sensor_attributes, self.UNLISTENED_TICKS, listen_before=True)
            late = self.record(bp_id, sensor_attributes, self.UNLISTENED_TICKS, listen_before=False)
            for idx, (a, b) in enumerate(zip(reference, late)):
                self.assertTrue(len(a) > 0, "%s frame %d has no points." % (bp_id, idx))
                self.assertEqual(a, b, "%s frame %d differs after a late listen." % (bp_id, idx))

    def test_unlistened_sensors_do_not_change_listened_output(self):
        print("TestUnlistenedRayCastSensors.test_unlistened_sensors_do_not_change_listened_output")
        # Without noise and drop-off the data does not depend on the frame, so two runs are comparable.
        bp_id, attributes = self.SENSORS[0]
        attributes = dict(attributes, dropoff_general_rate='0.0', dropoff_intensity_limit='0.0')
        alone = self.record(bp_id, attributes)
        others = []
        try:
            self.spawn_all(others, self.SENSORS)
            with_others = self.record(bp_id, attributes)
        finally:
            self.destroy(others)
        for idx, (a, b) in enumerate(zip(alone, with_others)):
            self.assertTrue(len(a) > 0, "Frame %d has no points." % idx)
            self.assertEqual(a, b, "Frame %d changed with unlistened sensors in the world." % idx)

    NOISY_SENSORS = [
        ('sensor.lidar.ray_cast', {'channels': '32', 'range': '50', 'points_per_second': '100000',
                                   'rotation_frequency': '10', 'noise_stddev': '0.05', 'noise_seed': '4242'}),
        ('sensor.lidar.hss_lidar', {'channels': '32', 'range': '50', 'horizontal_resolution': '0.2',
                                    'noise_stddev': '0.05', 'noise_seed': '4242'}),
        ('sensor.other.radar', {'range': '50', 'points_per_second': '10000', 'noise_seed': '4242'}),
    ]

    def test_late_listen_keeps_noise(self):
        print("TestUnlistenedRayCastSensors.test_late_listen_keeps_noise")
        for bp_id, attributes in self.NOISY_SENSORS:
            with self.subTest(sensor=bp_id):
                reference, late = self.record_pair(bp_id, attributes)
                for idx, (a, b) in enumerate(zip(reference, late)):
                    self.assertTrue(len(a) > 0, "%s frame %d has no data." % (bp_id, idx))
                    self.assertEqual(a, b, "%s frame %d differs after a late listen." % (bp_id, idx))

    def test_late_listen_enabled_for_ros(self):
        print("TestUnlistenedRayCastSensors.test_late_listen_enabled_for_ros")
        bp_id, attributes = self.NOISY_SENSORS[0]
        reference, late = self.record_pair(bp_id, attributes, enabled_for_ros=True)
        for idx, (a, b) in enumerate(zip(reference, late)):
            self.assertTrue(len(a) > 0, "Frame %d has no points." % idx)
            self.assertEqual(a, b, "Frame %d differs after a late listen of a sensor enabled for ROS." % idx)


class TestLidarRayBackends(SyncSmokeTest):
    """ray_backend 'embree' must see the same scene as the default Chaos scene queries."""

    FRAMES = 5
    SEMANTIC_POINT = np.dtype([('x', 'f4'), ('y', 'f4'), ('z', 'f4'), ('cos', 'f4'),
                               ('object_idx', 'u4'), ('object_tag', 'u4')])
    LIDARS = [
        ('sensor.lidar.ray_cast_semantic', {'channels': '32', 'range': '50', 'points_per_second': '200000',
                                            'rotation_frequency': '20'}),
        ('sensor.lidar.ray_cast', {'channels': '32', 'range': '50', 'points_per_second': '200000',
                                   'rotation_frequency': '20', 'dropoff_general_rate': '0.0',
                                   'dropoff_intensity_limit': '0.0', 'dropoff_zero_intensity': '0.0'}),
        ('sensor.lidar.hss_lidar', {'channels': '32', 'range': '50', 'horizontal_resolution': '0.2',
                                    'rotation_frequency': '20', 'dropoff_general_rate': '0.0',
                                    'dropoff_intensity_limit': '0.0', 'dropoff_zero_intensity': '0.0'}),
    ]

    def record(self, bp_id, attributes, vehicle_transform):
        """Returns the (per-channel counts, raw data) frames of a Chaos and an Embree LiDAR behind the vehicle."""
        behind = vehicle_transform.transform(carla.Location(x=-8.0, z=1.5))
        tranf = carla.Transform(behind, vehicle_transform.rotation)
        lidars = []
        queues = []
        try:
            for backend in ('chaos', 'embree'):
                bp = self.world.get_blueprint_library().find(bp_id)
                for key, value in dict(attributes, ray_backend=backend).items():
                    bp.set_attribute(key, value)
                lidars.append(self.world.spawn_actor(bp, tranf))
                queues.append(Queue())
                lidars[-1].listen(lambda data, q=queues[-1]: q.put(
                    (data.frame, [data.get_point_count(c) for c in range(data.channels)], bytes(data.raw_data))))
            frames = [[] for _ in lidars]
            for _ in range(self.FRAMES):
                frame = self.world.tick()
                for idx, data_queue in enumerate(queues):
                    frames[idx].append(wait_for_frame(self, data_queue, frame)[1:])
        finally:
            for lidar in lidars:
                lidar.stop()
                lidar.destroy()
            self.world.tick()
        return frames

    def test_embree_matches_chaos(self):
        print("TestLidarRayBackends.test_embree_matches_chaos")
        bp_lib = self.world.get_blueprint_library()
        self.assertIn('ray_backend', [a.id for a in bp_lib.find('sensor.lidar.ray_cast')])
        vehicle, spawn_point = try_spawn_at_free_spawn_point(self, bp_lib.find('vehicle.lincoln.mkz'))
        try:
            # Let the vehicle settle on the ground.
            for _ in range(10):
                self.world.tick()
            vehicle_transform = vehicle.get_transform()
            for bp_id, attributes in self.LIDARS:
                chaos, embree = self.record(bp_id, attributes, vehicle_transform)
                for idx, ((counts_c, raw_c), (counts_e, raw_e)) in enumerate(zip(chaos, embree)):
                    total_c, total_e = sum(counts_c), sum(counts_e)
                    self.assertTrue(total_c > 0, "%s frame %d has no points." % (bp_id, idx))
                    # Rays grazing an edge may hit with one engine and miss with the other.
                    self.assertLess(abs(total_c - total_e), max(5, total_c // 1000),
                                    "%s frame %d: %d Chaos points but %d Embree points."
                                    % (bp_id, idx, total_c, total_e))
                    if bp_id != 'sensor.lidar.ray_cast_semantic' or counts_c != counts_e:
                        continue
                    a = np.frombuffer(raw_c, dtype=self.SEMANTIC_POINT)
                    b = np.frombuffer(raw_e, dtype=self.SEMANTIC_POINT)
                    same_object = np.mean((a['object_idx'] == b['object_idx']) & (a['object_tag'] == b['object_tag']))
                    distance = np.sqrt((a['x'] - b['x']) ** 2 + (a['y'] - b['y']) ** 2 + (a['z'] - b['z']) ** 2)
                    self.assertGreater(same_object, 0.999, "%s frame %d: only %.4f of the points hit the same object."
                                       % (bp_id, idx, same_object))
                    self.assertLess(np.percentile(distance, 99.9), 0.01,
                                    "%s frame %d: points differ by up to %.3f m." % (bp_id, idx, distance.max()))
                    self.assertTrue(np.any(a['object_idx'] == vehicle.id), "The LiDARs did not hit the vehicle.")
        finally:
            vehicle.destroy()
            self.world.tick()
