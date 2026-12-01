// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#include "carla/gnss/Reflection.h"

#include <algorithm>
#include <cmath>

namespace carla {
namespace gnss {

  SpecularPath Specular(
      const Vec3 &antenna,
      const Vec3 &to_satellite,
      const ReflectorPlane &plane,
      double max_distance) {
    SpecularPath path;
    const Vec3 &n = plane.normal;
    const double un = to_satellite.Dot(n);
    // The satellite must be on the antenna's side of the surface.
    if (un <= 1e-6) {
      return path;
    }
    // Arrival direction: the satellite direction mirrored on the plane. It
    // points into the surface (v.n = -u.n < 0).
    const Vec3 v = to_satellite - n * (2.0 * un);
    const double vn = v.Dot(n);
    const double offset = (plane.point - antenna).Dot(n);
    // The antenna must be in front of the surface.
    if (offset >= 0.0) {
      return path;
    }
    const double t = offset / vn;
    if (t <= 0.0 || t > max_distance) {
      return path;
    }
    path.valid = true;
    path.direction = v;
    path.distance = t;
    path.point = antenna + v * t;
    path.excess_path = t * (1.0 - v.Dot(to_satellite));
    return path;
  }

  std::vector<ReflectorPlane> UniquePlanes(
      std::vector<ReflectorPlane> planes,
      const Vec3 &antenna,
      double tolerance,
      size_t max_planes) {
    auto distance = [&](const ReflectorPlane &p) {
      return std::abs((p.point - antenna).Dot(p.normal));
    };
    std::stable_sort(planes.begin(), planes.end(),
        [&](const ReflectorPlane &a, const ReflectorPlane &b) { return distance(a) < distance(b); });
    std::vector<ReflectorPlane> unique;
    for (const auto &plane : planes) {
      const bool repeated = std::any_of(unique.begin(), unique.end(), [&](const ReflectorPlane &kept) {
        return kept.normal.Dot(plane.normal) > 0.99 &&
            std::abs((plane.point - kept.point).Dot(kept.normal)) < tolerance;
      });
      if (!repeated) {
        unique.push_back(plane);
        if (unique.size() >= max_planes) {
          break;
        }
      }
    }
    return unique;
  }

} // namespace gnss
} // namespace carla
