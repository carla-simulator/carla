// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#pragma once

#include "carla/gnss/Geodesy.h"

#include <vector>

namespace carla {
namespace gnss {

  /// A reflecting surface (metres, any Cartesian frame); @a normal is a unit vector towards the antenna's side.
  struct ReflectorPlane {
    Vec3 point;
    Vec3 normal;
  };

  /// A single specular reflection bringing a satellite's signal to the antenna.
  struct SpecularPath {
    bool valid = false;
    /// Where the signal reflects.
    Vec3 point;
    /// Unit vector from the antenna to the reflection point.
    Vec3 direction;
    /// Antenna to reflection point [m].
    double distance = 0.0;
    /// Extra path over the direct one [m]: distance * (1 - cos of the direct/reflected arrival angle).
    double excess_path = 0.0;
  };

  /// Specular reflection on @a plane towards @a antenna; invalid if behind or beyond @a max_distance (caller traces).
  SpecularPath Specular(
      const Vec3 &antenna,
      const Vec3 &to_satellite,
      const ReflectorPlane &plane,
      double max_distance);

  /// Drop near-duplicate planes (~8 deg, @a tolerance m), keeping at most @a max_planes closest to @a antenna.
  std::vector<ReflectorPlane> UniquePlanes(
      std::vector<ReflectorPlane> planes,
      const Vec3 &antenna,
      double tolerance,
      size_t max_planes);

} // namespace gnss
} // namespace carla
