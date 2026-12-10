// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#include "carla/gnss/LocalFrame.h"

#include "carla/geom/GeoLocation.h"

namespace carla {
namespace gnss {

  namespace {

    Geodetic ToGeodetic(const geom::GeoLocation &geo) {
      return {geo.latitude, geo.longitude, geo.altitude};
    }

  } // namespace

  LocalFrame LocalFrame::At(
      const geom::GeoProjection &projection,
      const geom::Location &location,
      double step) {
    const float s = static_cast<float>(step);
    const Geodetic origin = ToGeodetic(projection.TransformToGeoLocation(location));
    const Geodetic along_x = ToGeodetic(projection.TransformToGeoLocation(
        location + geom::Location(s, 0.0f, 0.0f)));
    const Geodetic along_y = ToGeodetic(projection.TransformToGeoLocation(
        location + geom::Location(0.0f, s, 0.0f)));
    const Vec3 o = GeodeticToEcef(origin);
    const EnuRotation rotation(origin);
    const Vec3 ex = rotation.ToEnu(GeodeticToEcef(along_x) - o) * (1.0 / step);
    const Vec3 ey = rotation.ToEnu(GeodeticToEcef(along_y) - o) * (1.0 / step);
    return LocalFrame(ex.x, ex.y, ey.x, ey.y);
  }

  LocalFrame::LocalFrame(double ex, double nx, double ey, double ny) {
    _m[0] = ex;
    _m[1] = ey;
    _m[2] = nx;
    _m[3] = ny;
  }

  Vec3 LocalFrame::EnuToWorld(const Vec3 &enu) const {
    // Solve [e n]^T = M [x y]^T.
    const double det = _m[0] * _m[3] - _m[1] * _m[2];
    const double x = (_m[3] * enu.x - _m[1] * enu.y) / det;
    const double y = (-_m[2] * enu.x + _m[0] * enu.y) / det;
    return Vec3{x, y, enu.z}.Normalized();
  }

  Vec3 LocalFrame::WorldToEnu(const Vec3 &world) const {
    return {_m[0] * world.x + _m[1] * world.y, _m[2] * world.x + _m[3] * world.y, world.z};
  }

} // namespace gnss
} // namespace carla
