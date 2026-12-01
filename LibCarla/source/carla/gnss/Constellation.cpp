// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#include "carla/gnss/Constellation.h"

#include "carla/gnss/Ephemerides.h"
#include "carla/gnss/Rinex.h"
#include "carla/gnss/Time.h"

#include <algorithm>
#include <cmath>
#include <limits>
#include <set>

namespace carla {
namespace gnss {

  namespace {

    /// 2026-01-01T00:00:00Z.
    constexpr double kFallbackEpochUtc = 1767225600.0;

    /// toc of a record in GPS seconds.
    double TocGpst(const rpc::GnssEphemeris &eph) {
      return eph.System() == 'C' ? eph.toc - kBdtMinusGpst : eph.toc;
    }

  } // namespace

  void Constellation::LoadNavigationData(const rpc::GnssNavigationData &data) {
    MergeNavigationData(_navigation, data);
    ++_revision;
  }

  void Constellation::ClearNavigationData() {
    _navigation = rpc::GnssNavigationData{};
    ++_revision;
  }

  void Constellation::SetDirectSatellites(
      const std::vector<rpc::GnssSatellite> &satellites,
      const Geodetic &reference) {
    const Vec3 origin = GeodeticToEcef(reference);
    const EnuRotation rotation(reference);
    _direct.clear();
    for (const auto &sat : satellites) {
      Vec3 position{sat.ecef_x, sat.ecef_y, sat.ecef_z};
      if (sat.by_direction) {
        position = origin + rotation.ToEcef(EnuUnit(sat.azimuth, sat.elevation)) * sat.range;
      }
      auto existing = std::find_if(_direct.begin(), _direct.end(),
          [&](const auto &entry) { return entry.first == sat.id; });
      if (existing != _direct.end()) {
        existing->second = position;
      } else {
        _direct.emplace_back(sat.id, position);
      }
    }
    ++_revision;
  }

  void Constellation::SetEpoch(double utc_posix) {
    _has_epoch = true;
    _epoch_utc = utc_posix;
    ++_revision;
  }

  double Constellation::GetEpoch() const {
    if (_has_epoch) {
      return _epoch_utc;
    }
    if (_navigation.ephemerides.empty()) {
      return kFallbackEpochUtc;
    }
    double first = std::numeric_limits<double>::max();
    for (const auto &eph : _navigation.ephemerides) {
      first = std::min(first, TocGpst(eph));
    }
    return GpstToUtc(first, GetLeapSeconds());
  }

  int32_t Constellation::GetLeapSeconds() const {
    return _navigation.leap_seconds >= 0 ? _navigation.leap_seconds : kDefaultLeapSeconds;
  }

  double Constellation::GpsTime(double sim_seconds) const {
    return UtcToGpst(GetEpoch(), GetLeapSeconds()) + sim_seconds;
  }

  std::vector<rpc::GnssSatellite> Constellation::Describe(
      double gpst, const Geodetic &reference) const {
    const Vec3 origin = GeodeticToEcef(reference);
    const EnuRotation rotation(reference);
    Ephemerides ephemerides;
    ephemerides.Update(*this, gpst);
    std::vector<rpc::GnssSatellite> result;
    for (const auto &state : ephemerides.At(gpst)) {
      const Vec3 &position = state.position;
      rpc::GnssSatellite sat = rpc::GnssSatellite::FromEcef(
          state.id, position.x, position.y, position.z);
      const Vec3 enu = rotation.ToEnu(position - origin);
      AzimuthElevation(enu, sat.azimuth, sat.elevation);
      sat.range = enu.Length();
      result.push_back(std::move(sat));
    }
    return result;
  }

} // namespace gnss
} // namespace carla
