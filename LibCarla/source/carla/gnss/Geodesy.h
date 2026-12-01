// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#pragma once

#include <array>
#include <cmath>

namespace carla {
namespace gnss {

  constexpr double kSpeedOfLight = 299792458.0;
  constexpr double kWgs84A = 6378137.0;
  constexpr double kWgs84F = 1.0 / 298.257223563;
  constexpr double kWgs84E2 = kWgs84F * (2.0 - kWgs84F);
  /// WGS-84 Earth rotation rate [rad/s].
  constexpr double kEarthRotation = 7.2921151467e-5;
  constexpr double kPi = 3.14159265358979323846;
  constexpr double kDeg = kPi / 180.0;

  /// A vector in double precision: ECEF positions need it.
  struct Vec3 {
    double x = 0.0;
    double y = 0.0;
    double z = 0.0;

    Vec3() = default;
    Vec3(double x, double y, double z) : x(x), y(y), z(z) {}

    Vec3 operator+(const Vec3 &o) const { return {x + o.x, y + o.y, z + o.z}; }
    Vec3 operator-(const Vec3 &o) const { return {x - o.x, y - o.y, z - o.z}; }
    Vec3 operator*(double s) const { return {x * s, y * s, z * s}; }
    Vec3 operator-() const { return {-x, -y, -z}; }
    double Dot(const Vec3 &o) const { return x * o.x + y * o.y + z * o.z; }
    Vec3 Cross(const Vec3 &o) const {
      return {y * o.z - z * o.y, z * o.x - x * o.z, x * o.y - y * o.x};
    }
    double Length() const { return std::sqrt(Dot(*this)); }
    Vec3 Normalized() const {
      const double l = Length();
      return l > 0.0 ? *this * (1.0 / l) : *this;
    }
  };

  /// Geodetic coordinates: degrees, degrees, metres above the ellipsoid.
  struct Geodetic {
    double latitude = 0.0;
    double longitude = 0.0;
    double height = 0.0;
  };

  /// Rotation taking an ECEF difference vector to local east/north/up.
  struct EnuRotation {
    std::array<Vec3, 3> rows;

    explicit EnuRotation(const Geodetic &origin);

    Vec3 ToEnu(const Vec3 &ecef_delta) const {
      return {rows[0].Dot(ecef_delta), rows[1].Dot(ecef_delta), rows[2].Dot(ecef_delta)};
    }

    Vec3 ToEcef(const Vec3 &enu) const {
      return rows[0] * enu.x + rows[1] * enu.y + rows[2] * enu.z;
    }
  };

  Vec3 GeodeticToEcef(const Geodetic &geo);

  Geodetic EcefToGeodetic(const Vec3 &ecef);

  /// Azimuth (from north, clockwise, [0, 360)) and elevation in degrees of
  /// an ENU vector.
  void AzimuthElevation(const Vec3 &enu, double &azimuth_deg, double &elevation_deg);

  /// ENU unit vector towards an azimuth and elevation in degrees.
  Vec3 EnuUnit(double azimuth_deg, double elevation_deg);

  /// Range between a satellite and a receiver with the Sagnac (Earth
  /// rotation during the signal flight) correction.
  double GeometricRange(const Vec3 &satellite, const Vec3 &receiver);

} // namespace gnss
} // namespace carla
