// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

/// Private to LibCarla's GNSS sources: RTKLIB's header defines short macros
/// (PI, SQR, MIN, MAX...) and must not leak into public headers.

#pragma once

#include "carla/gnss/Ephemerides.h"
#include "carla/rpc/GnssEphemeris.h"

// On Windows rtklib.h includes <windows.h> and <winsock2.h>: keep their
// min/max macros and the rarely used APIs out of the sources that include
// this header.
#if defined(_WIN32)
#  ifndef NOMINMAX
#    define NOMINMAX
#  endif
#  ifndef WIN32_LEAN_AND_MEAN
#    define WIN32_LEAN_AND_MEAN
#  endif
#endif

#include <rtklib.h>

#include "carla/Exception.h"

#include <cstdint>
#include <cstdlib>
#include <memory>
#include <new>
#include <string>
#include <unordered_map>
#include <vector>

namespace carla {
namespace gnss {
namespace detail {

  /// RTKLIB time of continuous GPS seconds.
  gtime_t ToGtime(double gpst);

  /// Continuous GPS seconds of an RTKLIB time.
  double FromGtime(gtime_t time);

  /// The eph_t a broadcast record carries. False for a satellite of a
  /// constellation the model does not use.
  bool ToRtklib(const rpc::GnssEphemeris &record, eph_t &eph);

  /// Whether @a id ("G05", "C59"...) is a satellite of a constellation the
  /// model uses (GPS, Galileo, QZSS, BeiDou).
  bool IsModelled(const std::string &id);

  /// For a Galileo record, which of its two clocks it carries: 1 for F/NAV
  /// or E5a data sources, 0 for I/NAV; always 0 for other constellations.
  /// The set RTKLIB's uniqnav() tells Galileo duplicates apart by.
  int GalileoClockSet(const rpc::GnssEphemeris &record);

  /// The record of an eph_t. False for a satellite of a constellation the
  /// model does not use (GLONASS, SBAS, NavIC).
  bool FromRtklib(const eph_t &eph, rpc::GnssEphemeris &record);

  /// Frees a NewNav() nav_t, not the arrays it points to.
  struct NavDeleter {
    void operator()(nav_t *nav) const {
      std::free(nav);
    }
  };

  using NavPtr = std::unique_ptr<nav_t, NavDeleter>;

  /// A zeroed nav_t on the heap. RTKLIB's nav_t is half a megabyte: two on
  /// the stack overflow a Windows thread (1 MB), so never put one there, nor
  /// build one by value (nav_t{} can be a stack temporary).
  inline NavPtr NewNav() {
    auto *nav = static_cast<nav_t *>(std::calloc(1u, sizeof(nav_t)));
    if (nav == nullptr) {
      throw_exception(std::bad_alloc());
    }
    return NavPtr(nav);
  }

  /// The code a single-frequency receiver tracks: L1 C/A, E1, QZSS L1 C/A,
  /// BeiDou B1I.
  uint8_t TrackedCode(int sat);

} // namespace detail

  /// The satellites of a constellation as RTKLIB precise-ephemeris tables
  /// (the form SP3 orbit and clock products take). Broadcast satellites are
  /// sampled from their broadcast orbits with RTKLIB's satpos(); directly
  /// placed ones sit at their fixed position. One form for both lets RTKLIB
  /// position every satellite, and lets the pseudoranges be generated with
  /// the very model the solver uses.
  struct Ephemerides::Impl {
    detail::NavPtr nav = detail::NewNav();
    std::vector<peph_t> tables;
    /// RTKLIB satellite number -> id ("G05", or the id a direct satellite
    /// was placed with).
    std::unordered_map<int, std::string> ids;
    /// Satellite numbers in the tables, in id order.
    std::vector<int> satellites;
    bool built = false;
    uint64_t revision = 0u;
    /// GPS seconds of the middle table epoch.
    double center = 0.0;
  };

} // namespace gnss
} // namespace carla
