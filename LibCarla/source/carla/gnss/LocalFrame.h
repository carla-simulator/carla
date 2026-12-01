// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#pragma once

#include "carla/gnss/Geodesy.h"
#include "carla/geom/GeoProjection.h"
#include "carla/geom/Location.h"

namespace carla {
namespace gnss {

  /// The local east/north/up directions in CARLA world axes at a point of a
  /// map, measured numerically through the map's geo-projection: works for
  /// any projection, with its grid convergence and CARLA's left-handed axes.
  /// Up is world +z.
  class LocalFrame {
  public:

    /// Measured from the geolocations of @a location and of the points
    /// @a step metres along world +x and +y.
    static LocalFrame At(
        const geom::GeoProjection &projection,
        const geom::Location &location,
        double step = 10.0);

    /// Built from the (east, north) [m] of unit world displacements along +x
    /// and +y.
    LocalFrame(double ex, double nx, double ey, double ny);

    /// World direction (unit) of a local east/north/up vector.
    Vec3 EnuToWorld(const Vec3 &enu) const;

    /// Local east/north/up vector of a world vector.
    Vec3 WorldToEnu(const Vec3 &world) const;

    /// 2x2 matrix taking world (x, y) to (east, north), row major.
    const double *Matrix() const {
      return _m;
    }

  private:

    double _m[4];
  };

} // namespace gnss
} // namespace carla
