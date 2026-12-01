// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#pragma once

#include <util/ue-header-guard-begin.h>
#include "CoreMinimal.h"
#include "Engine/HitResult.h"
#include "CollisionQueryParams.h"
#include <util/ue-header-guard-end.h>

#include <util/disable-ue4-macros.h>
#include <carla/gnss/Receiver.h>
#include <carla/gnss/Reflection.h>
#include <carla/geom/GeoProjection.h>
#include <carla/ros2/GnssFixInfo.h>
#include <carla/sensor/data/GnssData.h>
#include <util/enable-ue4-macros.h>

#include <array>
#include <cstdint>
#include <vector>

class AActor;
class UCarlaEpisode;
class URandomEngine;
class UWorld;

/// Settings of the satellite (measurement-level) GNSS model.
struct FGnssSatelliteModelSettings
{
  /// gnss_model == "satellites".
  bool bEnabled = false;

  /// nlos_model == "reflection": a blocked satellite may still be received
  /// after one specular reflection, with a longer pseudorange. Otherwise
  /// ("drop") it is not received.
  bool bReflections = true;

  /// Length [m] of the rays traced towards the satellites.
  float OcclusionDistance = 1000.0f;

  /// Furthest reflecting surface [m] considered.
  float ReflectionDistance = 200.0f;

  carla::gnss::ReceiverSettings Receiver;
};

/// The satellite GNSS model of a GNSS sensor: takes the episode's
/// satellites, traces one ray per satellite through the scene from the
/// antenna (line of sight, attenuated by vegetation and thin objects, or
/// blocked; a blocked one may arrive reflected), generates pseudoranges and
/// solves the position.
class CARLA_API FGnssSatelliteModel
{
public:

  void Configure(const FGnssSatelliteModelSettings &InSettings);

  const FGnssSatelliteModelSettings &GetSettings() const
  {
    return Settings;
  }

  bool IsEnabled() const
  {
    return Settings.bEnabled;
  }

  /// One measurement for the antenna at @a Sensor's location.
  carla::sensor::data::GnssData Measure(
      AActor &Sensor,
      const UCarlaEpisode &Episode,
      URandomEngine &Random);

  /// sensor_msgs/NavSatStatus service bits of the constellations a
  /// measurement used (GPS for a measurement without satellites).
  static uint16_t NavSatService(const carla::sensor::data::GnssData &Data);

  /// Covariance [m^2] (east/north/up, row major) of the Gaussian noise model
  /// with standard deviations in degrees (latitude, longitude) and metres
  /// (altitude), at @a LatitudeDeg.
  static std::array<double, 9> NoiseCovariance(
      double LatitudeDeg, double LatStdDevDeg, double LonStdDevDeg, double AltStdDevM);

  /// The sensor_msgs/NavSatFix status, service and covariance of a
  /// measurement of the satellite model (@a bSatellites) or of the noise
  /// model.
  static carla::ros2::GnssFixInfo MakeRos2FixInfo(
      const carla::sensor::data::GnssData &Data, bool bSatellites);

  /// The east/north/up covariance of @a Data turned into the ROS map frame
  /// (CARLA x, -y, z) at @a Location, through the map's projection.
  static std::array<double, 9> MapFrameCovariance(
      const carla::sensor::data::GnssData &Data,
      const carla::geom::GeoProjection &Projection,
      const carla::geom::Location &Location);

private:

  enum class EObstruction : uint8_t { Clear, Attenuated, Blocked };

  struct FTraceResult
  {
    EObstruction Kind = EObstruction::Clear;
    FHitResult BlockingHit;
  };

  FTraceResult Trace(
      UWorld &World,
      const FVector &Start,
      const FVector &End,
      const FCollisionQueryParams &Params) const;

  std::vector<carla::gnss::ReflectorPlane> ProbeSurfaces(
      UWorld &World,
      const FVector &Antenna,
      const FCollisionQueryParams &Params) const;

  carla::gnss::SignalPath FindReflection(
      UWorld &World,
      const FVector &Antenna,
      const carla::gnss::Vec3 &ToSatellite,
      const std::vector<carla::gnss::ReflectorPlane> &Planes,
      const FCollisionQueryParams &Params) const;

  FGnssSatelliteModelSettings Settings;

  carla::gnss::Receiver Receiver;

  bool bHasLastTime = false;

  double LastGpst = 0.0;

  bool bWarnedNoSatellites = false;
};
