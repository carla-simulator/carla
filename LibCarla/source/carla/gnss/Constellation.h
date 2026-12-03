// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#pragma once

#include "carla/gnss/Geodesy.h"
#include "carla/rpc/GnssEphemeris.h"
#include "carla/rpc/GnssSatellite.h"

#include <cstdint>
#include <string>
#include <vector>

namespace carla {
namespace gnss {

  /// The satellites of a simulation episode, shared by every GNSS receiver:
  /// broadcast ephemerides (moving along their orbits as the simulation time
  /// advances) and directly placed satellites (fixed in ECEF), plus the GNSS
  /// time of simulation time zero.
  class Constellation {
  public:

    /// Smallest distance from the Earth's centre RTKLIB accepts for a
    /// satellite [m]: the WGS-84 equatorial radius.
    static constexpr double kMinSatelliteRadius = kWgs84A;

    /// Add the records of RINEX navigation data to the loaded ones.
    void LoadNavigationData(const rpc::GnssNavigationData &data);

    void ClearNavigationData();

    const rpc::GnssNavigationData &GetNavigationData() const {
      return _navigation;
    }

    /// Replace the directly placed satellites. Those given by azimuth and
    /// elevation are placed as seen from @a reference (the map's
    /// geo-reference). A direct satellite with the id of a broadcast one
    /// replaces it. Every satellite must be farther from the Earth's centre
    /// than kMinSatelliteRadius (RTKLIB ignores closer ones); otherwise
    /// nothing changes, @a error says which and false is returned.
    bool SetDirectSatellites(
        const std::vector<rpc::GnssSatellite> &satellites,
        const Geodetic &reference,
        std::string *error = nullptr);

    /// UTC (POSIX seconds) of simulation time zero.
    void SetEpoch(double utc_posix);

    /// The UTC of simulation time zero: the one set, else the earliest time
    /// at which the most loaded satellites have an ephemeris RTKLIB uses
    /// (within its age limits), else 2026-01-01T00:00:00Z.
    double GetEpoch() const;

    bool HasExplicitEpoch() const {
      return _has_epoch;
    }

    /// GPST - UTC [s]: from the navigation data, else 18.
    int32_t GetLeapSeconds() const;

    /// The directly placed satellites: id and ECEF position [m].
    const std::vector<std::pair<std::string, Vec3>> &GetDirectSatellites() const {
      return _direct;
    }

    /// Continuous GPS seconds at simulation time @a sim_seconds.
    double GpsTime(double sim_seconds) const;

    /// The satellites at @a gpst (positions from RTKLIB, see Ephemerides)
    /// with their azimuth and elevation seen from @a reference, below the
    /// horizon included.
    std::vector<rpc::GnssSatellite> Describe(double gpst, const Geodetic &reference) const;

    bool IsEmpty() const {
      return _navigation.ephemerides.empty() && _direct.empty();
    }

    /// Incremented on every change.
    uint64_t GetRevision() const {
      return _revision;
    }

  private:

    rpc::GnssNavigationData _navigation;

    std::vector<std::pair<std::string, Vec3>> _direct;

    bool _has_epoch = false;

    double _epoch_utc = 0.0;

    /// GPST of the default epoch for the loaded ephemerides.
    double _default_epoch_gpst = 0.0;

    uint64_t _revision = 0u;
  };

} // namespace gnss
} // namespace carla
