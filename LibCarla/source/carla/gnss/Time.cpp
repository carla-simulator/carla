// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#include "carla/gnss/Time.h"

#include <cmath>

namespace carla {
namespace gnss {

  namespace {

    /// Days since 1970-01-01 of a proleptic Gregorian date (H. Hinnant).
    int64_t DaysFromCivil(int64_t y, unsigned m, unsigned d) {
      y -= m <= 2 ? 1 : 0;
      const int64_t era = (y >= 0 ? y : y - 399) / 400;
      const unsigned yoe = static_cast<unsigned>(y - era * 400);
      const unsigned doy = (153 * (m + (m > 2 ? -3 : 9)) + 2) / 5 + d - 1;
      const unsigned doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
      return era * 146097 + static_cast<int64_t>(doe) - 719468;
    }

  } // namespace

  double CalendarToGnssSeconds(
      int year, int month, int day, int hour, int minute, double second) {
    const int64_t days = DaysFromCivil(year, static_cast<unsigned>(month), static_cast<unsigned>(day));
    const double posix_like = static_cast<double>(days) * 86400.0 +
        hour * 3600.0 + minute * 60.0 + second;
    return posix_like - kGpsEpochPosix;
  }

  double WrapWeek(double seconds) {
    const double half = kSecondsInWeek / 2.0;
    double wrapped = std::fmod(seconds + half, kSecondsInWeek);
    if (wrapped < 0.0) {
      wrapped += kSecondsInWeek;
    }
    return wrapped - half;
  }

} // namespace gnss
} // namespace carla
