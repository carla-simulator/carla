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

  /// Merge a RINEX 3/4 navigation text's Keplerian records, leap seconds and GPS Klobuchar into @a out; false on error.
  bool ParseRinexNavigation(
      const std::string &text,
      rpc::GnssNavigationData &out,
      std::string &error);

  /// ParseRinexNavigation on the content of the file at @a path.
  bool ReadRinexNavigationFile(
      const std::string &path,
      rpc::GnssNavigationData &out,
      std::string &error);

  /// Merge @a from into @a into, deduplicating records (earliest transmission kept); @a from's header fields win.
  void MergeNavigationData(rpc::GnssNavigationData &into, const rpc::GnssNavigationData &from);

} // namespace gnss
} // namespace carla
