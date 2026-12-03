// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#pragma once

#include "carla/rpc/GnssEphemeris.h"

#include <string>

namespace carla {
namespace gnss {

  /// Read a RINEX 3.0x / 4.0x navigation file's text with RTKLIB's reader.
  ///
  /// Keeps the Keplerian records of GPS (LNAV), Galileo (I/NAV, F/NAV), QZSS
  /// (LNAV) and BeiDou (D1, D2), the leap seconds and the GPS Klobuchar
  /// coefficients (RINEX 3 header or RINEX 4 ION record). GLONASS and SBAS
  /// broadcast state vectors, not Keplerian elements, and are skipped, as are
  /// the RINEX 4 CNAV/CNV records, which RTKLIB does not read.
  ///
  /// The records are merged into @a out. Returns false and sets @a error
  /// when the text is not a RINEX navigation file.
  bool ParseRinexNavigation(
      const std::string &text,
      rpc::GnssNavigationData &out,
      std::string &error);

  /// ParseRinexNavigation on the content of the file at @a path.
  bool ReadRinexNavigationFile(
      const std::string &path,
      rpc::GnssNavigationData &out,
      std::string &error);

  /// Merge @a from into @a into: the ephemerides are put together (a record
  /// of the same satellite, toe and IODE, and for Galileo the same I/NAV or
  /// F/NAV clock, is kept once, the earliest transmitted, whatever its
  /// transmission time) and the header fields of @a from win when it has
  /// them.
  void MergeNavigationData(rpc::GnssNavigationData &into, const rpc::GnssNavigationData &from);

} // namespace gnss
} // namespace carla
