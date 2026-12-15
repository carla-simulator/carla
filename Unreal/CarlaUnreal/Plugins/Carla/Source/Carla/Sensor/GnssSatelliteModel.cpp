// Copyright (c) 2026 Computer Vision Center (CVC) at the Universitat Autonoma
// de Barcelona (UAB).
//
// This work is licensed under the terms of the MIT license.
// For a copy, see <https://opensource.org/licenses/MIT>.

#include "Carla/Sensor/GnssSatelliteModel.h"

#include "Carla.h"
#include "Carla/Game/CarlaEpisode.h"
#include "Carla/Game/Tagger.h"
#include "Carla/Util/RandomEngine.h"

#include <util/ue-header-guard-begin.h>
#include "Async/ParallelFor.h"
#include "Engine/World.h"
#include "GameFramework/Actor.h"
#include "PhysicsEngine/PhysicsObjectExternalInterface.h"
#include <util/ue-header-guard-end.h>

#include <util/disable-ue4-macros.h>
#include <carla/gnss/LocalFrame.h>
#include <carla/ros2/types/msg/NavSatStatus.h>
#include <util/enable-ue4-macros.h>

#include <cmath>
#include <iterator>
#include <limits>
#include <optional>

namespace
{
  namespace cg = carla::gnss;
  namespace csd = carla::sensor::data;
  using Label = carla::rpc::CityObjectLabel;

  constexpr float MetersToCm = 100.0f;

  /// Probe directions for reflecting surfaces around the antenna.
  constexpr int ProbeAzimuthSteps = 24;
  constexpr float ProbeElevationsDeg[] = {0.0f, 30.0f};
  constexpr size_t MaxReflectorPlanes = 16u;

  /// Labels that never obstruct (the sky dome, decals).
  bool IsIgnored(Label Tag)
  {
    return Tag == Label::Sky || Tag == Label::RoadLines;
  }

  /// Labels that attenuate a signal rather than block it.
  bool IsAttenuating(Label Tag)
  {
    switch (Tag)
    {
      case Label::Vegetation:
      case Label::Poles:
      case Label::TrafficSigns:
      case Label::TrafficLight:
      case Label::Pedestrians:
        return true;
      default:
        return false;
    }
  }

  cg::Vec3 ToMeters(const FVector &V)
  {
    return {V.X / MetersToCm, V.Y / MetersToCm, V.Z / MetersToCm};
  }

  FVector ToCentimeters(const cg::Vec3 &V)
  {
    return FVector(V.x * MetersToCm, V.y * MetersToCm, V.z * MetersToCm);
  }

  FVector ToDirection(const cg::Vec3 &V)
  {
    return FVector(V.x, V.y, V.z);
  }

  /// The actor the sensor is mounted on, and everything attached to it.
  void IgnoreCarrier(AActor &Sensor, FCollisionQueryParams &Params)
  {
    AActor *Root = &Sensor;
    while (AActor *Parent = Root->GetAttachParentActor())
    {
      Root = Parent;
    }
    TArray<AActor *> Stack = {Root};
    while (Stack.Num() > 0)
    {
      AActor *Actor = Stack.Pop();
      Params.AddIgnoredActor(Actor);
      TArray<AActor *> Children;
      Actor->GetAttachedActors(Children);
      Stack.Append(Children);
    }
  }
} // namespace

void FGnssSatelliteModel::Configure(const FGnssSatelliteModelSettings &InSettings)
{
  Settings = InSettings;
  Receiver.SetSettings(Settings.Receiver);
  Receiver.Reset();
  bHasLastTime = false;
}

FGnssSatelliteModel::FTraceResult FGnssSatelliteModel::Trace(
    UWorld &World,
    const FVector &Start,
    const FVector &End,
    const FCollisionQueryParams &Params) const
{
  // Trace with complex collision (as the LiDAR), re-tracing past what doesn't block (sky, decals, vegetation, poles).
  // Runs on worker threads: the caller holds the physics scene's read lock.
  FTraceResult Result;
  FCollisionQueryParams Query = Params;
  for (int Pass = 0; Pass < 16; ++Pass)
  {
    FHitResult Hit;
    if (!World.ParallelLineTraceSingleByChannel(Hit, Start, End, ECC_GameTraceChannel2, Query))
    {
      return Result;
    }
    UPrimitiveComponent *Component = Hit.GetComponent();
    if (Component == nullptr)
    {
      Result.Kind = EObstruction::Blocked;
      Result.BlockingHit = Hit;
      return Result;
    }
    const Label Tag = ATagger::GetTagOfTaggedComponent(*Component);
    if (IsAttenuating(Tag))
    {
      Result.Kind = EObstruction::Attenuated;
    }
    else if (!IsIgnored(Tag))
    {
      Result.Kind = EObstruction::Blocked;
      Result.BlockingHit = Hit;
      return Result;
    }
    Query.AddIgnoredComponent(Component);
  }
  return Result;
}

std::vector<cg::ReflectorPlane> FGnssSatelliteModel::ProbeSurfaces(
    UWorld &World,
    const FVector &Antenna,
    const FCollisionQueryParams &Params) const
{
  constexpr int ProbeCount = ProbeAzimuthSteps * static_cast<int>(std::size(ProbeElevationsDeg));
  const float Range = Settings.ReflectionDistance * MetersToCm;
  // One slot per probe, filled in parallel, then gathered in probe order.
  std::vector<std::optional<cg::ReflectorPlane>> Found(ProbeCount);
  ParallelFor(ProbeCount, [&](int32 Probe)
  {
    const double Azimuth = 2.0 * cg::kPi * (Probe % ProbeAzimuthSteps) / ProbeAzimuthSteps;
    const double Elevation = ProbeElevationsDeg[Probe / ProbeAzimuthSteps] * cg::kDeg;
    const FVector Direction(
        std::cos(Elevation) * std::cos(Azimuth),
        std::cos(Elevation) * std::sin(Azimuth),
        std::sin(Elevation));
    const FTraceResult Result = Trace(World, Antenna, Antenna + Direction * Range, Params);
    if (Result.Kind != EObstruction::Blocked)
    {
      return;
    }
    const FVector Normal = Result.BlockingHit.ImpactNormal.GetSafeNormal();
    if (Normal.IsNearlyZero())
    {
      return;
    }
    Found[Probe] = cg::ReflectorPlane{ToMeters(Result.BlockingHit.ImpactPoint), {Normal.X, Normal.Y, Normal.Z}};
  });
  std::vector<cg::ReflectorPlane> Planes;
  for (auto &Plane : Found)
  {
    if (Plane)
    {
      Planes.push_back(*Plane);
    }
  }
  return cg::UniquePlanes(std::move(Planes), ToMeters(Antenna), 0.5, MaxReflectorPlanes);
}

cg::SignalPath FGnssSatelliteModel::FindReflection(
    UWorld &World,
    const FVector &Antenna,
    const cg::Vec3 &ToSatellite,
    const std::vector<cg::ReflectorPlane> &Planes,
    const FCollisionQueryParams &Params) const
{
  cg::SignalPath Best;
  Best.status = csd::GnssSignalStatus::Blocked;
  double BestExcess = std::numeric_limits<double>::infinity();
  const cg::Vec3 AntennaM = ToMeters(Antenna);
  for (const cg::ReflectorPlane &Plane : Planes)
  {
    const cg::SpecularPath Path = cg::Specular(AntennaM, ToSatellite, Plane, Settings.ReflectionDistance);
    if (!Path.valid || Path.excess_path >= BestExcess)
    {
      continue;
    }
    // Leg 1: the antenna must see the surface right at the reflection point.
    const FVector Direction = ToDirection(Path.direction);
    const FVector Beyond = ToCentimeters(Path.point) + Direction * 50.0f;
    const FTraceResult ToSurface = Trace(World, Antenna, Beyond, Params);
    if (ToSurface.Kind != EObstruction::Blocked)
    {
      continue;
    }
    const float HitDistance = (ToSurface.BlockingHit.ImpactPoint - Antenna).Size() / MetersToCm;
    const FVector HitNormal = ToSurface.BlockingHit.ImpactNormal.GetSafeNormal();
    if (std::abs(HitDistance - Path.distance) > 0.5 ||
        HitNormal.Dot(FVector(Plane.normal.x, Plane.normal.y, Plane.normal.z)) < 0.95f)
    {
      continue;
    }
    // Leg 2: from the reflection point the satellite must be in sight.
    const FVector Point = ToCentimeters(Path.point) +
        FVector(Plane.normal.x, Plane.normal.y, Plane.normal.z) * 5.0f;
    const FVector Sky = Point + ToDirection(ToSatellite) * (Settings.OcclusionDistance * MetersToCm);
    if (Trace(World, Point, Sky, Params).Kind == EObstruction::Blocked)
    {
      continue;
    }
    BestExcess = Path.excess_path;
    Best.status = csd::GnssSignalStatus::Reflected;
    Best.excess_path = Path.excess_path;
  }
  return Best;
}

csd::GnssData FGnssSatelliteModel::Measure(
    AActor &Sensor,
    const UCarlaEpisode &Episode,
    URandomEngine &Random)
{
  TRACE_CPUPROFILER_EVENT_SCOPE(FGnssSatelliteModel::Measure);

  const cg::Constellation &Constellation = Episode.GetGnssConstellation();
  const double Gpst = Constellation.GpsTime(Episode.GetElapsedGameTime());
  double Dt = bHasLastTime ? Gpst - LastGpst : 0.0;
  if (Dt < 0.0)
  {
    // The epoch moved back: start the error processes afresh.
    Receiver.Reset();
    Dt = 0.0;
  }
  bHasLastTime = true;
  LastGpst = Gpst;

  const FVector Antenna = Sensor.GetActorLocation();
  const carla::geom::Location AntennaLocation(Antenna);
  const carla::geom::GeoProjection &Projection = Episode.GetGeoProjection();
  const carla::geom::GeoLocation Geo = Projection.TransformToGeoLocation(AntennaLocation);
  const cg::Geodetic AntennaGeodetic{Geo.latitude, Geo.longitude, Geo.altitude};

  if (Constellation.IsEmpty() && !bWarnedNoSatellites)
  {
    bWarnedNoSatellites = true;
    UE_LOG(LogCarla, Warning,
        TEXT("%s: gnss_model is 'satellites' but the episode has no GNSS satellites; "
             "load a RINEX navigation file with World.load_gnss_ephemeris() or place "
             "satellites with World.set_gnss_satellites()."),
        *Sensor.GetName());
  }

  const std::vector<cg::SkySatellite> Sky = Receiver.Sky(Constellation, Gpst, AntennaGeodetic);

  std::vector<cg::SignalPath> Paths(Sky.size());
  UWorld *World = Sensor.GetWorld();
  if (World != nullptr && !Sky.empty())
  {
    FCollisionQueryParams Params(FName(TEXT("Gnss_Trace")), true, &Sensor);
    Params.bTraceComplex = true;
    Params.bReturnPhysicalMaterial = false;
    IgnoreCarrier(Sensor, Params);

    const cg::LocalFrame Frame = cg::LocalFrame::At(Projection, AntennaLocation);
    const float Length = Settings.OcclusionDistance * MetersToCm;
    const int32 Count = static_cast<int32>(Sky.size());
    std::vector<cg::Vec3> ToSatellites(Sky.size());
    for (size_t Index = 0; Index < Sky.size(); ++Index)
    {
      ToSatellites[Index] = Frame.EnuToWorld(Sky[Index].enu);
    }

    // The traces run in parallel (as the LiDAR's and the radar's) under one read lock of the physics scene; every
    // satellite writes only its own path, so the result does not depend on the order the tasks run in.
    auto LockedPhysics = FPhysicsObjectExternalInterface::LockRead(World->GetPhysicsScene());
    {
      TRACE_CPUPROFILER_EVENT_SCOPE(FGnssSatelliteModel::TraceSatellites);
      ParallelFor(Count, [&](int32 Index)
      {
        const FTraceResult Result = Trace(
            *World, Antenna, Antenna + ToDirection(ToSatellites[Index]) * Length, Params);
        switch (Result.Kind)
        {
          case EObstruction::Clear:
            Paths[Index].status = csd::GnssSignalStatus::LineOfSight;
            break;
          case EObstruction::Attenuated:
            Paths[Index].status = csd::GnssSignalStatus::Attenuated;
            break;
          case EObstruction::Blocked:
            Paths[Index].status = csd::GnssSignalStatus::Blocked;
            break;
        }
      });
    }

    std::vector<int32> Blocked;
    for (int32 Index = 0; Index < Count; ++Index)
    {
      if (Paths[Index].status == csd::GnssSignalStatus::Blocked)
      {
        Blocked.push_back(Index);
      }
    }
    if (Settings.bReflections && !Blocked.empty())
    {
      TRACE_CPUPROFILER_EVENT_SCOPE(FGnssSatelliteModel::Reflections);
      const std::vector<cg::ReflectorPlane> Planes = ProbeSurfaces(*World, Antenna, Params);
      ParallelFor(static_cast<int32>(Blocked.size()), [&](int32 Item)
      {
        const int32 Index = Blocked[Item];
        Paths[Index] = FindReflection(*World, Antenna, ToSatellites[Index], Planes, Params);
      });
    }
    LockedPhysics.Release();
  }

  return Receiver.Measure(
      Constellation, Gpst, Dt, AntennaGeodetic, Sky, Paths,
      [&Random]() { return static_cast<double>(Random.GetNormalDistribution(0.0f, 1.0f)); });
}

uint16_t FGnssSatelliteModel::NavSatService(const csd::GnssData &Data)
{
  using Status = carla::ros2::msg::NavSatStatus;
  uint16_t Service = 0u;
  for (const auto &Sat : Data.satellites)
  {
    if (!Sat.used || Sat.id.empty())
    {
      continue;
    }
    switch (Sat.id[0])
    {
      case 'E': Service |= Status::SERVICE_GALILEO; break;
      case 'C': Service |= Status::SERVICE_COMPASS; break;
      case 'R': Service |= Status::SERVICE_GLONASS; break;
      default:  Service |= Status::SERVICE_GPS; break;
    }
  }
  return Service != 0u ? Service : Status::SERVICE_GPS;
}

std::array<double, 9> FGnssSatelliteModel::NoiseCovariance(
    double LatitudeDeg, double LatStdDevDeg, double LonStdDevDeg, double AltStdDevM)
{
  // Metres per degree on WGS-84 from the meridian and prime vertical radii of curvature.
  const double Lat = LatitudeDeg * cg::kDeg;
  const double S = std::sin(Lat);
  const double W = std::sqrt(1.0 - cg::kWgs84E2 * S * S);
  const double M = cg::kWgs84A * (1.0 - cg::kWgs84E2) / (W * W * W);
  const double N = cg::kWgs84A / W;
  const double East = LonStdDevDeg * cg::kDeg * N * std::cos(Lat);
  const double North = LatStdDevDeg * cg::kDeg * M;
  std::array<double, 9> Covariance = {};
  Covariance[0] = East * East;
  Covariance[4] = North * North;
  Covariance[8] = AltStdDevM * AltStdDevM;
  return Covariance;
}

carla::ros2::GnssFixInfo FGnssSatelliteModel::MakeRos2FixInfo(
    const csd::GnssData &Data, bool bSatellites)
{
  using Status = carla::ros2::msg::NavSatStatus;
  constexpr uint8_t CovarianceUnknown = 0u;
  constexpr uint8_t CovarianceDiagonalKnown = 2u;
  constexpr uint8_t CovarianceKnown = 3u;
  carla::ros2::GnssFixInfo Fix;
  Fix.service = NavSatService(Data);
  if (Data.fix_status != csd::GnssFixStatus::Fix)
  {
    Fix.status = Status::STATUS_NO_FIX;
    Fix.covariance_type = CovarianceUnknown;
    return Fix;
  }
  Fix.status = Status::STATUS_FIX;
  Fix.covariance = Data.position_covariance;
  if (bSatellites)
  {
    Fix.covariance_type = CovarianceKnown;
    return Fix;
  }
  // A zero sigma means "not modelled", so the noise model's covariance stays unknown rather than zero.
  bool bAllZero = true;
  for (double Value : Data.position_covariance)
  {
    bAllZero = bAllZero && Value == 0.0;
  }
  Fix.covariance_type = bAllZero ? CovarianceUnknown : CovarianceDiagonalKnown;
  return Fix;
}

std::array<double, 9> FGnssSatelliteModel::MapFrameCovariance(
    const csd::GnssData &Data,
    const carla::geom::GeoProjection &Projection,
    const carla::geom::Location &Location)
{
  // T maps east/north/up to world x/y/z (inverse of the frame's world -> east/north matrix); ROS then flips y.
  const cg::LocalFrame Frame = cg::LocalFrame::At(Projection, Location);
  const double *M = Frame.Matrix();
  const double Det = M[0] * M[3] - M[1] * M[2];
  // inverse(M) = [[M3, -M1], [-M2, M0]] / Det, with the second row negated for ROS y.
  const double T[3][3] = {
      {M[3] / Det, -M[1] / Det, 0.0},
      {M[2] / Det, -M[0] / Det, 0.0},
      {0.0, 0.0, 1.0}};
  const auto &C = Data.position_covariance;
  std::array<double, 9> Out = {};
  for (int R = 0; R < 3; ++R)
  {
    for (int K = 0; K < 3; ++K)
    {
      double Sum = 0.0;
      for (int I = 0; I < 3; ++I)
      {
        for (int J = 0; J < 3; ++J)
        {
          Sum += T[R][I] * C[I * 3 + J] * T[K][J];
        }
      }
      Out[R * 3 + K] = Sum;
    }
  }
  return Out;
}
