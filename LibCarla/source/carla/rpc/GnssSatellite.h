// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#pragma once

#include "carla/MsgPack.h"

#include <string>

namespace carla {
namespace rpc {

  /// A GNSS satellite, by WGS-84 ECEF position (double, metres) or by azimuth/elevation and range from the geo-reference.
  struct GnssSatellite {

    GnssSatellite() = default;

    std::string id;

    double ecef_x = 0.0;
    double ecef_y = 0.0;
    double ecef_z = 0.0;

    /// Degrees, azimuth clockwise from north.
    double azimuth = 0.0;
    double elevation = 0.0;

    /// Metres, used when placing by direction.
    double range = 20200e3;

    bool by_direction = false;

    static GnssSatellite FromEcef(std::string id, double x, double y, double z) {
      GnssSatellite sat;
      sat.id = std::move(id);
      sat.ecef_x = x;
      sat.ecef_y = y;
      sat.ecef_z = z;
      return sat;
    }

    static GnssSatellite FromDirection(
        std::string id, double azimuth, double elevation, double range = 20200e3) {
      GnssSatellite sat;
      sat.id = std::move(id);
      sat.azimuth = azimuth;
      sat.elevation = elevation;
      sat.range = range;
      sat.by_direction = true;
      return sat;
    }

    MSGPACK_DEFINE_ARRAY(id, ecef_x, ecef_y, ecef_z, azimuth, elevation, range, by_direction);
  };

} // namespace rpc
} // namespace carla
