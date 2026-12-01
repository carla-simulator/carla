// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#pragma once

#include <array>
#include <cstdint>

namespace carla {
namespace ros2 {

  /// The sensor_msgs/NavSatFix fields beyond the position: fix status,
  /// constellations used and position covariance (east/north/up, m^2).
  struct GnssFixInfo {
    /// NavSatStatus::STATUS_* (STATUS_NO_FIX is 255 as a uint8).
    uint8_t status = 0u;
    /// NavSatStatus::SERVICE_* bits.
    uint16_t service = 1u;
    std::array<double, 9> covariance = {};
    /// NavSatFix::COVARIANCE_TYPE_*.
    uint8_t covariance_type = 0u;
  };

} // namespace ros2
} // namespace carla
