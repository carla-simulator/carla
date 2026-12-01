// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#pragma once

#include <cstdint>

namespace carla {
namespace gnss {

  constexpr double kSecondsInWeek = 604800.0;
  /// GPST - UTC since 2017-01-01.
  constexpr int32_t kDefaultLeapSeconds = 18;
  /// POSIX time of the GPS epoch, 1980-01-06 00:00:00 UTC.
  constexpr double kGpsEpochPosix = 315964800.0;
  /// BeiDou time is 14 s behind GPS time.
  constexpr double kBdtMinusGpst = -14.0;

  /// Continuous seconds since 1980-01-06 00:00 of a calendar date, with no
  /// leap seconds: the count used by every GNSS time scale.
  double CalendarToGnssSeconds(
      int year, int month, int day, int hour, int minute, double second);

  /// GPS time (continuous seconds since the GPS epoch) of a UTC instant
  /// given as POSIX seconds.
  inline double UtcToGpst(double utc_posix, int32_t leap_seconds) {
    return utc_posix - kGpsEpochPosix + static_cast<double>(leap_seconds);
  }

  inline double GpstToUtc(double gpst, int32_t leap_seconds) {
    return gpst + kGpsEpochPosix - static_cast<double>(leap_seconds);
  }

  /// GPS time expressed in a constellation's own time scale.
  inline double SystemSeconds(double gpst, char system) {
    return system == 'C' ? gpst + kBdtMinusGpst : gpst;
  }

  /// Wrap a time difference into [-half week, +half week).
  double WrapWeek(double seconds);

} // namespace gnss
} // namespace carla
