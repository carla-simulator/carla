// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#pragma once

#include "carla/MsgPack.h"

#include <array>
#include <cstdint>
#include <string>
#include <vector>

namespace carla {
namespace rpc {

  /// One Keplerian broadcast ephemeris record (GPS LNAV, Galileo I/NAV and
  /// F/NAV, QZSS LNAV, BeiDou D1/D2), as read from a RINEX 3/4 navigation
  /// file. Times are continuous seconds since 1980-01-06 00:00 counted in the
  /// constellation's own time scale (BeiDou: BDT, 14 s behind GPST).
  struct GnssEphemeris {

    /// Satellite id: constellation letter and PRN, e.g. "G01", "C59".
    std::string sat;

    /// Epoch of the clock parameters.
    double toc = 0.0;

    /// Clock bias [s], drift [s/s] and drift rate [s/s^2].
    double af0 = 0.0;
    double af1 = 0.0;
    double af2 = 0.0;

    // Broadcast orbit, in RINEX order.
    double iode = 0.0;
    double crs = 0.0;
    double delta_n = 0.0;
    double m0 = 0.0;
    double cuc = 0.0;
    double ecc = 0.0;
    double cus = 0.0;
    double sqrt_a = 0.0;
    /// Time of ephemeris, seconds of the system week.
    double toe = 0.0;
    double cic = 0.0;
    double omega0 = 0.0;
    double cis = 0.0;
    double i0 = 0.0;
    double crc = 0.0;
    double omega = 0.0;
    double omega_dot = 0.0;
    double idot = 0.0;

    /// Codes on L2 (GPS/QZSS) or data sources (Galileo: I/NAV, F/NAV bits).
    double codes = 0.0;
    /// Week of toe in the system's own week numbering (BeiDou: BDT week).
    double week = 0.0;
    /// SV accuracy (URA, Galileo SISA) [m].
    double accuracy = 0.0;
    /// Raw health word (SV health / SatH1).
    double health = 0.0;
    /// Group delays [s]: GPS/QZSS TGD; Galileo BGD E5a/E1 and E5b/E1;
    /// BeiDou TGD1 and TGD2.
    double tgd = 0.0;
    double tgd2 = 0.0;
    /// IODC (GPS/QZSS), AODC (BeiDou).
    double iodc = 0.0;

    /// Time of ephemeris as continuous seconds in the system time scale.
    double ToeSeconds() const;

    char System() const {
      return sat.empty() ? '\0' : sat[0];
    }

    MSGPACK_DEFINE_ARRAY(
        sat, toc, af0, af1, af2,
        iode, crs, delta_n, m0, cuc, ecc, cus, sqrt_a,
        toe, cic, omega0, cis, i0, crc, omega, omega_dot, idot,
        codes, week, accuracy, health, tgd, tgd2, iodc);
  };

  /// The content of one or more RINEX navigation files.
  struct GnssNavigationData {

    /// GPST - UTC [s] from the header, or -1 when the files do not say.
    int32_t leap_seconds = -1;

    /// Klobuchar ionosphere coefficients (GPS), when the header has them.
    bool has_klobuchar = false;
    std::array<double, 4> klobuchar_alpha = {};
    std::array<double, 4> klobuchar_beta = {};

    std::vector<GnssEphemeris> ephemerides;

    MSGPACK_DEFINE_ARRAY(
        leap_seconds, has_klobuchar, klobuchar_alpha, klobuchar_beta,
        ephemerides);
  };

  inline double GnssEphemeris::ToeSeconds() const {
    // BeiDou week 0 started on 2006-01-01, GPS week 1356. The Galileo week in
    // RINEX is already aligned with the GPS week.
    double w = week;
    if (System() == 'C') {
      w += 1356.0;
    }
    return w * 604800.0 + toe;
  }

} // namespace rpc
} // namespace carla
