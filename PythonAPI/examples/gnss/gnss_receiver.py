#!/usr/bin/env python

# Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
# de Barcelona (UAB).
#
# This work is licensed under the terms of the MIT license.
# For a copy, see <https://opensource.org/licenses/MIT>.

"""Drive a vehicle with a satellite GNSS receiver and log its fixes.

Loads a RINEX broadcast ephemeris into the episode, mounts a sensor.other.gnss
with gnss_model=satellites on the roof of a vehicle on autopilot, and prints
per tick the satellites received (line of sight / attenuated / reflected /
blocked), the fix and its horizontal error against the true position.

Examples:

  # Bundled ephemeris, a new vehicle on autopilot, 600 ticks of 0.1 s
  python gnss_receiver.py --csv fixes.csv

  # The vehicle with role_name=hero, rays drawn in the simulator
  python gnss_receiver.py --role-name hero --draw-rays

  # Hand-placed satellites only (see satellites_example.json)
  python gnss_receiver.py --no-nav --satellites satellites_example.json
"""

import argparse
import csv
import datetime
import json
import math
import os
import random

import carla

DEFAULT_NAV = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           'data', 'BRDC00WRD_S_20260901200_01H_MN.rnx')

STATUS_COLORS = {
    carla.GnssSignalStatus.LineOfSight: carla.Color(27, 158, 75),
    carla.GnssSignalStatus.Attenuated: carla.Color(230, 159, 0),
    carla.GnssSignalStatus.Reflected: carla.Color(148, 103, 189),
    carla.GnssSignalStatus.Blocked: carla.Color(214, 39, 40),
}

WGS84_A = 6378137.0
WGS84_E2 = 6.69437999014e-3


def horizontal_error(measured, truth):
    """(east, north) error [m] of `measured` against `truth`, both
    carla.GeoLocation-like (latitude, longitude in degrees)."""
    lat = math.radians(truth.latitude)
    w = math.sqrt(1.0 - WGS84_E2 * math.sin(lat) ** 2)
    meridian = WGS84_A * (1.0 - WGS84_E2) / w ** 3
    normal = WGS84_A / w
    north = math.radians(measured.latitude - truth.latitude) * meridian
    east = math.radians(measured.longitude - truth.longitude) * normal * math.cos(lat)
    return east, north


def local_axes(world_map, location):
    """Unit CARLA world vectors (x, y) of local east and north at `location`,
    measured through the map's projection."""
    origin = world_map.transform_to_geolocation(location)
    along_x = world_map.transform_to_geolocation(location + carla.Location(x=10.0))
    along_y = world_map.transform_to_geolocation(location + carla.Location(y=10.0))
    ex, nx = horizontal_error(along_x, origin)
    ey, ny = horizontal_error(along_y, origin)
    det = ex * ny - ey * nx
    # Solve [e n] = M [x y] for the world directions of east and north.
    east = (ny / det, -nx / det)
    north = (-ey / det, ex / det)
    return east, north


def satellite_direction(sat, axes):
    """CARLA world direction towards `sat`, from its azimuth and elevation."""
    east, north = axes
    az, el = math.radians(sat.azimuth), math.radians(sat.elevation)
    e, n, u = math.cos(el) * math.sin(az), math.cos(el) * math.cos(az), math.sin(el)
    return carla.Location(x=e * east[0] + n * north[0], y=e * east[1] + n * north[1], z=u)


def draw_satellites(world, location, measurement, axes, life):
    """One line per satellite, coloured by signal status."""
    for sat in measurement.satellites:
        direction = satellite_direction(sat, axes)
        length = 40.0 / max(math.hypot(direction.x, direction.y, direction.z), 1e-6)
        tip = location + direction * length
        color = STATUS_COLORS[sat.status]
        world.debug.draw_line(location, tip, thickness=0.04, color=color, life_time=life)
        world.debug.draw_string(tip, sat.id, draw_shadow=False, color=color, life_time=life)


def find_or_spawn_vehicle(world, client, args, cleanup):
    """The vehicle with `args.role_name`, else a new one on autopilot."""
    if args.role_name:
        for actor in world.get_actors().filter('vehicle.*'):
            if actor.attributes.get('role_name') == args.role_name:
                return actor
        raise RuntimeError(f"no vehicle with role_name '{args.role_name}'")
    cars = [bp for bp in world.get_blueprint_library().filter('vehicle.*')
            if bp.has_attribute('number_of_wheels')
            and bp.get_attribute('number_of_wheels').as_int() == 4]
    blueprint = random.choice(cars)
    if blueprint.has_attribute('role_name'):
        blueprint.set_attribute('role_name', 'gnss_receiver')
    spawn_points = world.get_map().get_spawn_points()
    random.shuffle(spawn_points)
    for transform in spawn_points:
        vehicle = world.try_spawn_actor(blueprint, transform)
        if vehicle is not None:
            cleanup.append(vehicle)
            vehicle.set_autopilot(True, client.get_trafficmanager(args.tm_port).get_port())
            return vehicle
    raise RuntimeError('no free spawn point')


def load_direct_satellites(path):
    """Satellites placed directly, from a JSON file (see satellites_example.json)."""
    with open(path, 'r', encoding='utf-8') as stream:
        entries = json.load(stream)['satellites']
    satellites = []
    for entry in entries:
        if 'ecef' in entry:
            satellites.append(carla.GnssSatellite(entry['id'], ecef=tuple(entry['ecef'])))
        else:
            satellites.append(carla.GnssSatellite(
                entry['id'], azimuth=entry['azimuth'], elevation=entry['elevation']))
    return satellites


def build_parser():
    """The command line options."""
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n', maxsplit=1)[0])
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=2000)
    parser.add_argument('--tm-port', type=int, default=8000)
    parser.add_argument('--timeout', type=float, default=20.0)
    parser.add_argument('--role-name', help='use this vehicle instead of spawning one')
    parser.add_argument('--nav', nargs='+', default=[DEFAULT_NAV], help='RINEX 3/4 navigation file(s)')
    parser.add_argument('--no-nav', action='store_true', help='do not load an ephemeris')
    parser.add_argument('--satellites', help='JSON file of satellites placed directly')
    parser.add_argument('--time', default='2026-03-31T12:30:00',
                        help='UTC at the current simulation time (ISO 8601)')
    parser.add_argument('--nlos-model', choices=['reflection', 'drop'], default='reflection')
    parser.add_argument('--elevation-mask', type=float, default=5.0)
    parser.add_argument('--delta', type=float, default=0.1, help='fixed time step [s]')
    parser.add_argument('--frames', type=int, default=600)
    parser.add_argument('--seed', type=int, default=0)
    parser.add_argument('--draw-rays', action='store_true')
    parser.add_argument('--csv', help='write one row per tick to this file')
    return parser


def set_up_satellites(world, args):
    """Loads the ephemeris and the direct satellites, and dates the simulation time 0."""
    if not args.no_nav:
        records = world.load_gnss_ephemeris(args.nav)
        print(f'loaded {records} broadcast ephemerides')
    world.set_gnss_satellites(load_direct_satellites(args.satellites) if args.satellites else [])
    # UTC now = epoch + elapsed simulation time.
    now = datetime.datetime.fromisoformat(args.time.rstrip('Zz'))
    elapsed = world.get_snapshot().timestamp.elapsed_seconds
    world.set_gnss_epoch(now - datetime.timedelta(seconds=elapsed))
    print('GNSS epoch', world.get_gnss_epoch(), 'UTC')


def spawn_receiver(world, vehicle, args):
    """A satellite-model GNSS sensor on the roof of `vehicle`."""
    box = vehicle.bounding_box
    blueprint = world.get_blueprint_library().find('sensor.other.gnss')
    blueprint.set_attribute('gnss_model', 'satellites')
    blueprint.set_attribute('nlos_model', args.nlos_model)
    blueprint.set_attribute('elevation_mask', str(args.elevation_mask))
    blueprint.set_attribute('noise_seed', str(args.seed))
    mount = carla.Transform(carla.Location(
        x=box.location.x, z=box.location.z + box.extent.z + 0.1))
    return world.spawn_actor(blueprint, mount, attach_to=vehicle)


CSV_HEADER = ['frame', 'time', 'fix', 'latitude', 'longitude', 'altitude',
              'east_error', 'north_error', 'hdop', 'sigma_east', 'sigma_north',
              'los', 'attenuated', 'reflected', 'blocked', 'used']


def report(measurement, truth, writer):
    """Prints one line for `measurement` and, with a `writer`, writes its CSV row."""
    counts = {status: 0 for status in STATUS_COLORS}
    for sat in measurement.satellites:
        counts[sat.status] += 1
    used = sum(1 for sat in measurement.satellites if sat.used)
    fix = measurement.fix_status == carla.GnssFixStatus.Fix
    east, north = horizontal_error(measurement, truth) if fix else (math.nan, math.nan)
    print(f'frame {measurement.frame:6d}  {"FIX  " if fix else "NOFIX"}  '
          f'LOS {counts[carla.GnssSignalStatus.LineOfSight]:2d}  '
          f'att {counts[carla.GnssSignalStatus.Attenuated]:2d}  '
          f'refl {counts[carla.GnssSignalStatus.Reflected]:2d}  '
          f'blk {counts[carla.GnssSignalStatus.Blocked]:2d}  used {used:2d}  '
          f'err E {east:6.2f} N {north:6.2f} m  hdop {measurement.hdop:5.2f}')
    if writer:
        cov = measurement.position_covariance
        writer.writerow([
            measurement.frame, f'{measurement.timestamp:.3f}', int(fix),
            measurement.latitude, measurement.longitude, measurement.altitude,
            east, north, measurement.hdop, math.sqrt(cov[0]), math.sqrt(cov[4]),
            counts[carla.GnssSignalStatus.LineOfSight],
            counts[carla.GnssSignalStatus.Attenuated],
            counts[carla.GnssSignalStatus.Reflected],
            counts[carla.GnssSignalStatus.Blocked], used])


def run(world, sensor, args, writer):
    """Ticks `args.frames` times and reports every measurement of `sensor`."""
    world_map = world.get_map()
    latest = {}
    sensor.listen(lambda data: latest.__setitem__(data.frame, data))
    for _ in range(args.frames):
        frame = world.tick()
        measurement = latest.pop(frame, None)
        if measurement is None:
            continue
        location = measurement.transform.location
        report(measurement, world_map.transform_to_geolocation(location), writer)
        if args.draw_rays:
            draw_satellites(world, location, measurement, local_axes(world_map, location),
                            life=args.delta * 1.5)


def main():
    """Runs the receiver, then restores the world's settings."""
    args = build_parser().parse_args()
    random.seed(args.seed)
    client = carla.Client(args.host, args.port)
    client.set_timeout(args.timeout)
    world = client.get_world()

    original = world.get_settings()
    settings = world.get_settings()
    settings.synchronous_mode = True
    settings.fixed_delta_seconds = args.delta
    world.apply_settings(settings)
    traffic_manager = client.get_trafficmanager(args.tm_port)
    traffic_manager.set_synchronous_mode(True)

    cleanup = []
    try:
        set_up_satellites(world, args)
        vehicle = find_or_spawn_vehicle(world, client, args, cleanup)
        sensor = spawn_receiver(world, vehicle, args)
        cleanup.append(sensor)
        if args.csv:
            with open(args.csv, 'w', newline='', encoding='utf-8') as stream:
                writer = csv.writer(stream)
                writer.writerow(CSV_HEADER)
                run(world, sensor, args, writer)
        else:
            run(world, sensor, args, None)
    finally:
        for actor in reversed(cleanup):
            if isinstance(actor, carla.Sensor):
                actor.stop()
            actor.destroy()
        traffic_manager.set_synchronous_mode(False)
        world.apply_settings(original)


if __name__ == '__main__':
    main()
