// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#pragma once

#include "carla/MsgPack.h"
#include "carla/geom/GeoLocation.h"

#include <array>
#include <cstdint>
#include <limits>
#include <string>
#include <vector>

namespace carla {
namespace sensor {
namespace data {

  /// How a satellite's signal reaches the antenna.
  enum class GnssSignalStatus : uint8_t {
    /// Nothing between the antenna and the satellite.
    LineOfSight = 0u,
    /// Only vegetation or thin objects (poles, signs) in the way: received,
    /// with more noise.
    Attenuated = 1u,
    /// The direct path is blocked, the signal arrives after one reflection
    /// on a surface (NLOS): received, with a longer pseudorange.
    Reflected = 2u,
    /// The direct path is blocked and no reflection reaches the antenna: not
    /// received.
    Blocked = 3u,
  };

  /// Matches sensor_msgs/NavSatStatus.
  enum class GnssFixStatus : int8_t {
    NoFix = -1,
    Fix = 0,
  };

} // namespace data
} // namespace sensor
} // namespace carla

MSGPACK_ADD_ENUM(carla::sensor::data::GnssSignalStatus);
MSGPACK_ADD_ENUM(carla::sensor::data::GnssFixStatus);

namespace carla {
namespace sensor {
namespace data {

  /// One satellite above the elevation mask, as the receiver sees it.
  struct GnssSatelliteObservation {
    /// Satellite id, e.g. "G05", "E11", "C59", or the id it was placed with.
    std::string id;
    /// Degrees, azimuth clockwise from north, at the antenna.
    float azimuth = 0.0f;
    float elevation = 0.0f;
    GnssSignalStatus status = GnssSignalStatus::LineOfSight;
    /// Metres; NaN when the signal is not received.
    double pseudorange = std::numeric_limits<double>::quiet_NaN();
    /// Extra path length of a reflected signal [m]; zero otherwise.
    float excess_path = 0.0f;
    /// Whether the position solution used this satellite.
    bool used = false;

    MSGPACK_DEFINE_ARRAY(id, azimuth, elevation, status, pseudorange, excess_path, used);
  };

  /// What a GNSS sensor sends each tick.
  ///
  /// The wire layout starts with latitude, longitude and altitude, flat, as
  /// the stream of the GNSS sensor always carried them (a packed
  /// geom::GeoLocation), and appends the rest: msgpack arrays ignore the
  /// elements a reader does not know and leave the ones it misses at their
  /// defaults, so clients and servers from before the satellite model still
  /// read each other (a fix, no covariance, no satellites).
  struct GnssData {
    geom::GeoLocation geo_location;
    GnssFixStatus fix_status = GnssFixStatus::Fix;
    /// Position covariance [m^2] in east/north/up, row major, as in
    /// sensor_msgs/NavSatFix.
    std::array<double, 9> position_covariance = {};
    /// Dilution of precision of the solution; NaN without satellites.
    float hdop = std::numeric_limits<float>::quiet_NaN();
    float vdop = std::numeric_limits<float>::quiet_NaN();
    float pdop = std::numeric_limits<float>::quiet_NaN();
    /// Satellites above the elevation mask; empty for the noise model.
    std::vector<GnssSatelliteObservation> satellites;

    MSGPACK_DEFINE_ARRAY(
        geo_location.latitude, geo_location.longitude, geo_location.altitude,
        fix_status, position_covariance, hdop, vdop, pdop, satellites);
  };

} // namespace data
} // namespace sensor
} // namespace carla
