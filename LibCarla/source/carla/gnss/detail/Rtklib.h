// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

/// Private to LibCarla's GNSS sources: rtklib.h defines short macros (PI, SQR, MIN...) that must not leak.

#pragma once

#include "carla/gnss/Ephemerides.h"
#include "carla/rpc/GnssEphemeris.h"

// Keep <windows.h>'s min/max macros and rarely used APIs out of sources including rtklib.h.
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

  /// The eph_t a broadcast record carries; false for an unused constellation.
  bool ToRtklib(const rpc::GnssEphemeris &record, eph_t &eph);

  /// Whether @a id ("G05", "C59"...) belongs to a modelled constellation (GPS, Galileo, QZSS, BeiDou).
  bool IsModelled(const std::string &id);

  /// Galileo clock of a record as uniqnav() distinguishes it: 1 for F/NAV or E5a, else 0.
  int GalileoClockSet(const rpc::GnssEphemeris &record);

  /// The record of an eph_t; false for an unused constellation (GLONASS, SBAS, NavIC).
  bool FromRtklib(const eph_t &eph, rpc::GnssEphemeris &record);

  /// Frees a NewNav() nav_t, not the arrays it points to.
  struct NavDeleter {
    void operator()(nav_t *nav) const {
      std::free(nav);
    }
  };

  using NavPtr = std::unique_ptr<nav_t, NavDeleter>;

  /// A zeroed nav_t on the heap: at half a megabyte it overflows a Windows thread stack, so never build one by value.
  inline NavPtr NewNav() {
    auto *nav = static_cast<nav_t *>(std::calloc(1u, sizeof(nav_t)));
    if (nav == nullptr) {
      throw_exception(std::bad_alloc());
    }
    return NavPtr(nav);
  }

  /// The code a single-frequency receiver tracks: L1 C/A, E1, QZSS L1 C/A, BeiDou B1I.
  uint8_t TrackedCode(int sat);

} // namespace detail

  /// All satellites as RTKLIB precise tables (broadcast ones sampled via satpos()), so the solver's own model is used.
  struct Ephemerides::Impl {
    detail::NavPtr nav = detail::NewNav();
    std::vector<peph_t> tables;
    /// RTKLIB satellite number -> id ("G05", or a direct satellite's id).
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
