// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#pragma once

#include <cstdint>

namespace carla {
namespace gnss {

  /// GPST - UTC since 2017-01-01.
  constexpr int32_t kDefaultLeapSeconds = 18;
  /// POSIX time of the GPS epoch, 1980-01-06 00:00:00 UTC.
  constexpr double kGpsEpochPosix = 315964800.0;

  /// GPS time (continuous seconds since the GPS epoch) of a UTC instant
  /// given as POSIX seconds.
  inline double UtcToGpst(double utc_posix, int32_t leap_seconds) {
    return utc_posix - kGpsEpochPosix + static_cast<double>(leap_seconds);
  }

  inline double GpstToUtc(double gpst, int32_t leap_seconds) {
    return gpst + kGpsEpochPosix - static_cast<double>(leap_seconds);
  }

} // namespace gnss
} // namespace carla
