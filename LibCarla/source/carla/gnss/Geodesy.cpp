// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#include "carla/gnss/Geodesy.h"

#include "carla/gnss/detail/Rtklib.h"

namespace carla {
namespace gnss {

  namespace {

    void ToRadians(const Geodetic &geo, double pos[3]) {
      pos[0] = geo.latitude * kDeg;
      pos[1] = geo.longitude * kDeg;
      pos[2] = geo.height;
    }

  } // namespace

  EnuRotation::EnuRotation(const Geodetic &origin) {
    double pos[3], e[9];
    ToRadians(origin, pos);
    xyz2enu(pos, e);  // column major: row r, column c at e[r + 3 c]
    for (int r = 0; r < 3; ++r) {
      rows[r] = {e[r], e[r + 3], e[r + 6]};
    }
  }

  Vec3 GeodeticToEcef(const Geodetic &geo) {
    double pos[3], r[3];
    ToRadians(geo, pos);
    pos2ecef(pos, r);
    return {r[0], r[1], r[2]};
  }

  Geodetic EcefToGeodetic(const Vec3 &ecef) {
    const double r[3] = {ecef.x, ecef.y, ecef.z};
    double pos[3];
    ecef2pos(r, pos);
    return {pos[0] / kDeg, pos[1] / kDeg, pos[2]};
  }

  void AzimuthElevation(const Vec3 &enu, double &azimuth_deg, double &elevation_deg) {
    azimuth_deg = std::atan2(enu.x, enu.y) / kDeg;
    if (azimuth_deg < 0.0) {
      azimuth_deg += 360.0;
    }
    elevation_deg = std::atan2(enu.z, std::hypot(enu.x, enu.y)) / kDeg;
  }

  Vec3 EnuUnit(double azimuth_deg, double elevation_deg) {
    const double az = azimuth_deg * kDeg;
    const double el = elevation_deg * kDeg;
    return {std::cos(el) * std::sin(az), std::cos(el) * std::cos(az), std::sin(el)};
  }

  double GeometricRange(const Vec3 &satellite, const Vec3 &receiver) {
    const double rs[3] = {satellite.x, satellite.y, satellite.z};
    const double rr[3] = {receiver.x, receiver.y, receiver.z};
    double e[3];
    return geodist(rs, rr, e);
  }

} // namespace gnss
} // namespace carla
