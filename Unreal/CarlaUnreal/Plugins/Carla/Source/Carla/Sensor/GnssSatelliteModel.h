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

  /// nlos_model "reflection": a blocked satellite may arrive after one specular reflection; "drop": not received.
  bool bReflections = true;

  /// Length [m] of the rays traced towards the satellites.
  float OcclusionDistance = 1000.0f;

  /// Furthest reflecting surface [m] considered.
  float ReflectionDistance = 200.0f;

  carla::gnss::ReceiverSettings Receiver;
};

/// Satellite GNSS model: traces one ray per satellite from the antenna, generates pseudoranges and solves the position.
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

  /// NavSatStatus service bits of the constellations used (GPS for a measurement without satellites).
  static uint16_t NavSatService(const carla::sensor::data::GnssData &Data);

  /// ENU covariance [m^2] (row major) of the noise model from lat/lon sigmas in degrees and altitude in metres.
  static std::array<double, 9> NoiseCovariance(
      double LatitudeDeg, double LatStdDevDeg, double LonStdDevDeg, double AltStdDevM);

  /// NavSatFix status, service and covariance for a satellite-model (@a bSatellites) or noise-model measurement.
  static carla::ros2::GnssFixInfo MakeRos2FixInfo(
      const carla::sensor::data::GnssData &Data, bool bSatellites);

  /// @a Data's ENU covariance in the ROS map frame (CARLA x, -y, z) at @a Location.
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
