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

  /// A reflecting surface around the antenna, in any Cartesian frame in
  /// metres; @a normal is a unit vector pointing out of the surface, towards
  /// the side the antenna is on.
  struct ReflectorPlane {
    Vec3 point;
    Vec3 normal;
  };

  /// A single specular reflection bringing a satellite's signal to the
  /// antenna.
  struct SpecularPath {
    bool valid = false;
    /// Where the signal reflects.
    Vec3 point;
    /// Unit vector from the antenna to the reflection point.
    Vec3 direction;
    /// Antenna to reflection point [m].
    double distance = 0.0;
    /// Path length beyond the direct path [m]: distance * (1 - cos of the
    /// angle between the direct and the reflected arrival).
    double excess_path = 0.0;
  };

  /// The specular reflection on @a plane of a signal from the satellite in
  /// direction @a to_satellite (unit) towards @a antenna. Invalid when the
  /// satellite is behind the plane or the reflection point is further than
  /// @a max_distance. Whether the plane really is there, and the two legs
  /// are clear, is for the caller to check by tracing.
  SpecularPath Specular(
      const Vec3 &antenna,
      const Vec3 &to_satellite,
      const ReflectorPlane &plane,
      double max_distance);

  /// Drop planes that repeat an earlier one: normals within ~8 degrees and
  /// offsets within @a tolerance metres. Keeps at most @a max_planes, the
  /// closest to @a antenna first.
  std::vector<ReflectorPlane> UniquePlanes(
      std::vector<ReflectorPlane> planes,
      const Vec3 &antenna,
      double tolerance,
      size_t max_planes);

} // namespace gnss
} // namespace carla
