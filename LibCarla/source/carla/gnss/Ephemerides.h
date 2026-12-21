// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#pragma once

#include "carla/gnss/Geodesy.h"
#include "carla/rpc/GnssEphemeris.h"

#include <memory>
#include <string>
#include <vector>

namespace carla {
namespace gnss {

  class Constellation;

  /// Middle of the first stretch of GPS time where the most satellites have a usable ephemeris for @a span s; 0 if none.
  double BestCoveredTime(const std::vector<rpc::GnssEphemeris> &ephemerides, double span);

  struct SatelliteState {
    /// "G05", "E11"... or the id a direct satellite was placed with.
    std::string id;
    /// RTKLIB satellite number.
    int number = 0;
    /// ECEF [m].
    Vec3 position;
    /// Clock offset [s].
    double clock = 0.0;
  };

  /// Satellite positions and clocks from RTKLIB, in tables of about half an hour rebuilt as time or satellites change.
  class Ephemerides {
  public:

    Ephemerides();
    ~Ephemerides();
    Ephemerides(const Ephemerides &) = delete;
    Ephemerides &operator=(const Ephemerides &) = delete;

    /// Make the tables cover @a gpst (GPS seconds); @a orbit_clock_sigma [m] is the error the solver assumes.
    void Update(const Constellation &constellation, double gpst, double orbit_clock_sigma = 0.5);

    /// Every satellite with a position at @a gpst, in id order.
    std::vector<SatelliteState> At(double gpst) const;

    struct Impl;

    Impl &GetImpl() {
      return *_impl;
    }

    const Impl &GetImpl() const {
      return *_impl;
    }

  private:

    std::unique_ptr<Impl> _impl;
  };

} // namespace gnss
} // namespace carla
