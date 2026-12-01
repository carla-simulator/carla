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
  /// F/NAV, QZSS LNAV, BeiDou D1/D2) as RTKLIB's RINEX reader decodes it:
  /// the fields of RTKLIB's eph_t, with its times as continuous GPS seconds
  /// since 1980-01-06 00:00 (BeiDou times already converted from BDT).
  struct GnssEphemeris {

    /// Satellite id: constellation letter and PRN, e.g. "G01", "C59".
    std::string sat;

    int32_t iode = 0;
    int32_t iodc = 0;
    /// SV accuracy index (URA index; Galileo: SISA index).
    int32_t sva = 0;
    /// SV health.
    int32_t svh = 0;
    /// Week of toes (BeiDou: BDT week).
    int32_t week = 0;
    /// GPS/QZSS: codes on L2; Galileo: data sources; BeiDou: 0.
    int32_t code = 0;
    /// GPS/QZSS: L2 P data flag.
    int32_t flag = 0;

    /// Time of ephemeris, of clock and of transmission [GPS seconds].
    double toe = 0.0;
    double toc = 0.0;
    double ttr = 0.0;

    // Orbit.
    double A = 0.0;
    double e = 0.0;
    double i0 = 0.0;
    double OMG0 = 0.0;
    double omg = 0.0;
    double M0 = 0.0;
    double deln = 0.0;
    double OMGd = 0.0;
    double idot = 0.0;
    double crc = 0.0;
    double crs = 0.0;
    double cuc = 0.0;
    double cus = 0.0;
    double cic = 0.0;
    double cis = 0.0;
    /// Time of ephemeris in the week [s].
    double toes = 0.0;
    /// Fit interval [h].
    double fit = 0.0;

    /// Clock bias [s], drift [s/s] and drift rate [s/s^2].
    double f0 = 0.0;
    double f1 = 0.0;
    double f2 = 0.0;

    /// Group delays [s] (GPS/QZSS: TGD; Galileo: BGD E5a/E1, E5b/E1;
    /// BeiDou: TGD1, TGD2...).
    std::array<double, 6> tgd = {};

    char System() const {
      return sat.empty() ? '\0' : sat[0];
    }

    MSGPACK_DEFINE_ARRAY(
        sat, iode, iodc, sva, svh, week, code, flag,
        toe, toc, ttr,
        A, e, i0, OMG0, omg, M0, deln, OMGd, idot,
        crc, crs, cuc, cus, cic, cis, toes, fit,
        f0, f1, f2, tgd);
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

} // namespace rpc
} // namespace carla
